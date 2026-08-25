import base64
import json
import os

from fastapi import FastAPI, Request
from google.cloud import tasks_v2

from app.config import load_config
from app.firestore_store import Store
from app.orchestrator import Orchestrator


app = FastAPI(title="SentinelAI Worker")

store = Store()
config = load_config()


@app.get("/health")
def health():
    return {
        "service": "sentinelai-worker",
        "status": "healthy",
    }


def decode_pubsub_payload(envelope: dict) -> dict:
    """
    Decode a Google Pub/Sub push envelope.

    Supports:
      1. Google Cloud Monitoring notification payloads
      2. SentinelAI internal/test payloads
      3. Direct JSON payloads used during debugging
    """

    if not isinstance(envelope, dict):
        raise ValueError("Pub/Sub envelope must be a JSON object")

    message = envelope.get("message")

    # Pub/Sub push messages normally contain:
    # {
    #   "message": {
    #       "data": "<base64>",
    #       ...
    #   },
    #   "subscription": "..."
    # }
    if isinstance(message, dict):
        data = message.get("data")

        if data:
            try:
                decoded = base64.b64decode(data).decode("utf-8")
                payload = json.loads(decoded)
            except Exception as exc:
                raise ValueError(
                    f"Unable to decode Pub/Sub message data: {exc}"
                ) from exc

            if not isinstance(payload, dict):
                raise ValueError(
                    "Decoded Pub/Sub payload must be a JSON object"
                )

            return payload

        # Some test clients may put JSON directly inside message.
        if message:
            return message

    # Also support direct JSON requests for debugging.
    return envelope


def normalize_incident(payload: dict) -> dict:
    """
    Convert supported incoming payload formats into the
    canonical SentinelAI incident structure.
    """

    if not isinstance(payload, dict):
        raise ValueError("Incident payload must be a JSON object")

    # Our internal/test format:
    #
    # {
    #   "incident": {
    #       ...
    #   }
    # }
    nested_incident = payload.get("incident")

    if isinstance(nested_incident, dict):
        incident = dict(nested_incident)

    # Cloud Monitoring notification format:
    #
    # {
    #   "incident": {
    #       "incident_id": "...",
    #       "condition_name": "...",
    #       ...
    #   }
    # }
    #
    # The same branch above handles it.

    else:
        incident = dict(payload)

    # Remove transport/test-only fields that should not become
    # incident fields when possible.
    incident.pop("test", None)
    incident.pop("source", None)

    # Cloud Monitoring commonly provides service/resource
    # information in different fields. Preserve the original
    # payload while providing stable SentinelAI fields.
    resource = incident.get("resource")

    if isinstance(resource, dict):
        labels = resource.get("labels", {})

        if isinstance(labels, dict):
            if not incident.get("service"):
                incident["service"] = (
                    labels.get("service_name")
                    or labels.get("service")
                    or "unknown"
                )

            if not incident.get("environment"):
                incident["environment"] = (
                    labels.get("environment")
                    or "production"
                )

    if not incident.get("service"):
        incident["service"] = "unknown"

    if not incident.get("environment"):
        incident["environment"] = "production"

    if not incident.get("error_type"):
        incident["error_type"] = "HTTP_5XX"

    if not incident.get("message"):
        incident["message"] = (
            incident.get("summary")
            or incident.get("condition_name")
            or "Production HTTP 5xx incident"
        )

    if not incident.get("endpoint"):
        incident["endpoint"] = (
            incident.get("url")
            or incident.get("requestUrl")
            or ""
        )

    # Cloud Monitoring may use incident_id.
    # If it is absent, Firestore Store will generate one.
    if incident.get("incident_id"):
        incident["incident_id"] = str(
            incident["incident_id"]
        )

    return incident


@app.post("/pubsub")
async def pubsub(request: Request):

    try:
        envelope = await request.json()

        payload = decode_pubsub_payload(envelope)

        incident = normalize_incident(payload)

        if not incident:
            raise ValueError(
                "Received an empty incident payload"
            )

        incident_id, duplicate = (
            store.create_or_get_incident(incident)
        )

        if duplicate:
            return {
                "status": "duplicate",
                "incident_id": incident_id,
            }

        # Cloud Tasks gives us reliable asynchronous execution
        # rather than doing a long LLM workflow inside the Pub/Sub
        # acknowledgement request.

        client = tasks_v2.CloudTasksClient()

        project = config["project"]["id"]
        region = config["project"]["region"]

        queue = "sentinelai-workflow"

        worker_url = os.environ["SENTINEL_WORKER_URL"]

        task_service_account = os.environ[
            "TASK_SERVICE_ACCOUNT"
        ]

        task = {
            "http_request": {
                "http_method": tasks_v2.HttpMethod.POST,
                "url": f"{worker_url}/task",
                "headers": {
                    "Content-Type": "application/json"
                },
                "body": json.dumps(
                    {
                        "incident_id": incident_id
                    }
                ).encode(),
                "oidc_token": {
                    "service_account_email": (
                        task_service_account
                    ),
                    "audience": worker_url,
                },
            },
            "dispatch_deadline": "1800s",
        }

        parent = client.queue_path(
            project,
            region,
            queue,
        )

        client.create_task(
            parent=parent,
            task=task,
        )

        return {
            "status": "accepted",
            "incident_id": incident_id,
        }

    except Exception as exc:
        # Log the actual error so Cloud Run logs are useful.
        print(
            json.dumps(
                {
                    "event": "pubsub_processing_error",
                    "error": str(exc),
                    "error_type": type(exc).__name__,
                }
            )
        )

        # Returning 500 is intentional here.
        #
        # Pub/Sub will retry the message instead of silently
        # acknowledging a failed incident.
        raise


@app.post("/task")
async def task(request: Request):

    body = await request.json()

    incident_id = body["incident_id"]

    orchestrator = Orchestrator()

    await orchestrator.process(
        incident_id
    )

    return {
        "status": "completed",
        "incident_id": incident_id,
    }
