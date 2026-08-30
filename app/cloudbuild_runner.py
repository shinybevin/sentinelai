import os
import time
import requests

import google.auth
from google.auth.transport.requests import AuthorizedSession


class SandboxRunner:

    def __init__(self, config):
        self.config = config

        self.project = os.environ["GOOGLE_CLOUD_PROJECT"]
        self.region = config["project"]["region"]
        self.repo_resource = config["repository"]["connected_repository"]

        credentials, _ = google.auth.default(
            scopes=["https://www.googleapis.com/auth/cloud-platform"]
        )

        self.session = AuthorizedSession(credentials)

    def run(
        self,
        branch,
        incident_id,
        attempt
    ):

        service = (
            f'{self.config["sandbox"]["service_prefix"]}-'
            f'{incident_id.lower().replace("_", "-")[:30]}'
        )

        image = (
            f'{self.region}-docker.pkg.dev/'
            f'{self.project}/sentinelai/'
            f'{service}:{attempt}'
        )

        test_command = self.config["sandbox"]["test_command"]
        smoke_command = self.config["sandbox"]["smoke_command"]

        deploy_script = f"""
set -euo pipefail

SERVICE="{service}"
IMAGE="{image}"
REGION="{self.region}"

PREVIOUS="$$(gcloud run services describe "$$SERVICE" \
  --region="$$REGION" \
  --format='value(status.traffic[0].revisionName)' 2>/dev/null || true)"

gcloud run deploy "$$SERVICE" \
  --image="$$IMAGE" \
  --region="$$REGION" \
  --allow-unauthenticated \
  --quiet

URL="$$(gcloud run services describe "$$SERVICE" \
  --region="$$REGION" \
  --format='value(status.url)')"

export SANDBOX_URL="$$URL"

echo "SANDBOX_URL=$$SANDBOX_URL"

if bash -lc '{smoke_command}'; then
    echo "SANDBOX_VALIDATION=PASS"
else
    echo "SANDBOX_VALIDATION=FAIL"

    if [ -n "$$PREVIOUS" ]; then
        gcloud run services update-traffic "$$SERVICE" \
          --region="$$REGION" \
          --to-revisions="$$PREVIOUS=100" \
          --quiet || true
    fi

    exit 1
fi
"""

        build = {
            "serviceAccount": (
                f"projects/{self.project}/serviceAccounts/"
                f"sentinel-worker@{self.project}.iam.gserviceaccount.com"
            ),
            "source": {
                "connectedRepository": {
                    "repository": self.repo_resource,
                    "revision": branch
                }
            },
            "steps": [
                {
                    "name": "gcr.io/cloud-builders/docker",
                    "args": [
                        "build",
                        "-t",
                        image,
                        "demo-target"
                    ]
                },
                {
                    "name": "gcr.io/cloud-builders/docker",
                    "args": [
                        "push",
                        image
                    ]
                },
                {
                    "name": self.config["sandbox"]["test_image"],
                    "entrypoint": "bash",
                    "args": [
                        "-lc",
                        test_command
                    ]
                },
                {
                    "name": "gcr.io/google.com/cloudsdktool/cloud-sdk",
                    "entrypoint": "bash",
                    "args": [
                        "-lc",
                        deploy_script
                    ]
                }
            ],
            "timeout": "1200s",
            "options": {
                "logging": "CLOUD_LOGGING_ONLY"
            }
        }

        url = (
            f"https://cloudbuild.googleapis.com/v1/"
            f"projects/{self.project}/locations/{self.region}/builds"
        )

        response = self.session.post(
            url,
            json=build,
            timeout=30
        )

        if not response.ok:
            print("CLOUDBUILD_CREATE_STATUS:", response.status_code)
            print("CLOUDBUILD_CREATE_RESPONSE:", response.text)
            response.raise_for_status()

        build_data = response.json()
        build_id = build_data["id"]

        while True:

            status_url = (
                f"https://cloudbuild.googleapis.com/v1/"
                f"projects/{self.project}/locations/{self.region}/"
                f"builds/{build_id}"
            )

            result = self.session.get(
                status_url,
                timeout=30
            )

            result.raise_for_status()

            data = result.json()

            status = data.get("status")

            if status in {
                "SUCCESS",
                "FAILURE",
                "CANCELLED",
                "TIMEOUT",
                "INTERNAL_ERROR"
            }:
                return {
                    "build_id": build_id,
                    "status": status,
                    "log_url": data.get("logUrl"),
                    "service": service
                }

            time.sleep(10)
