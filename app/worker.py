import base64
import json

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
        "status": "healthy"
    }


@app.post("/pubsub")
async def pubsub(request: Request):

    envelope = await request.json()

    message = envelope.get("message", {})

    data = message.get("data")

    if data:
        payload = json.loads(
            base64.b64decode(data).decode()
        )
    else:
        payload = {}

    incident = payload.get("incident", payload)

    incident_id, duplicate = (
        store.create_or_get_incident(incident)
    )

    if duplicate:
        return {
            "status": "duplicate",
            "incident_id": incident_id
        }

    # Cloud Tasks gives us reliable asynchronous execution
    # rather than doing a long LLM workflow inside Pub/Sub's
    # acknowledgement request.

    client = tasks_v2.CloudTasksClient()

    project = config["project"]["id"]
    region = config["project"]["region"]

    queue = "sentinelai-workflow"

    worker_url = (
        __import__("os")
        .environ["SENTINEL_WORKER_URL"]
    )

    task = {
        "http_request": {
            "http_method": tasks_v2.HttpMethod.POST,
            "url": f"{worker_url}/task",
            "headers": {
                "Content-Type": "application/json"
            },
            "body": json.dumps({
                "incident_id": incident_id
            }).encode(),
            "oidc_token": {
                "service_account_email": (
                    __import__("os")
                    .environ["TASK_SERVICE_ACCOUNT"]
                ),
                "audience": worker_url
            },
        },
        "dispatch_deadline": "1800s",
    }

    parent = client.queue_path(
        project,
        region,
        queue
    )

    client.create_task(
        parent=parent,
        task=task
    )

    return {
        "status": "accepted",
        "incident_id": incident_id
    }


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
        "incident_id": incident_id
    }
