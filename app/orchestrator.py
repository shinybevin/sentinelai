import json
import os
import uuid

from app.agent_runtime import build_agents, run_agent
from app.cloudbuild_runner import SandboxRunner
from app.config import load_config
from app.firestore_store import Store
from app.github_client import GitHubClient
from app.monitoring import get_recent_logs
from app.remediation import extract_json, validate_patch
from app.gemini_reporting import GeminiReporter


class Orchestrator:

    def __init__(self):
        self.config = load_config()
        self.store = Store()

        (
            self.investigation_agent,
            self.diagnosis_agent,
            self.remediation_agent
        ) = build_agents()

        self.github = GitHubClient()
        self.sandbox = SandboxRunner(self.config)
        self.reporter = GeminiReporter()

    async def process(self, incident_id):

        incident = self.store.get(incident_id)

        if not incident:
            return

        self.store.update(
            incident_id,
            {"status": "INVESTIGATING"}
        )

        logs = get_recent_logs(
            self.config["monitoring"]["log_filter"],
            minutes=15
        )

        investigation_prompt = f"""
INCIDENT:

{json.dumps(incident, default=str, indent=2)}

RECENT PRODUCTION EVIDENCE:

{json.dumps(logs, indent=2)}

Investigate this incident.

Identify candidate source files from stack traces,
messages, endpoints and service metadata.
"""

        investigation = await run_agent(
            self.investigation_agent,
            investigation_prompt
        )

        self.store.update(
            incident_id,
            {
                "investigation": investigation,
                "logs": logs,
                "status": "DIAGNOSING"
            }
        )

        repo = self.github.repository()
        base_branch = repo["default_branch"]

        candidate_files = [
            "demo-target/app.py",
            "demo-target/test_app.py"
        ]

        files = []

        for path in candidate_files:
            try:
                files.append(
                    self.github.get_file(
                        path,
                        base_branch
                    )
                )
            except Exception:
                pass

        diagnosis_prompt = f"""
INCIDENT:

{json.dumps(incident, default=str, indent=2)}

INVESTIGATION:

{investigation}

SOURCE FILES:

{json.dumps(files, indent=2)}

Determine the root cause.

Be evidence-driven.
"""

        diagnosis = await run_agent(
            self.diagnosis_agent,
            diagnosis_prompt
        )

        self.store.update(
            incident_id,
            {
                "diagnosis": diagnosis,
                "status": "REMEDIATING"
            }
        )

        max_attempts = self.config["repair"]["max_attempts"]

        successful_patch = None
        successful_build = None
        branch = None

        for attempt in range(1, max_attempts + 1):

            self.store.update(
                incident_id,
                {
                    "attempt": attempt,
                    "status": "GENERATING_FIX"
                }
            )

            remediation_prompt = f"""
INCIDENT:

{json.dumps(incident, default=str, indent=2)}

INVESTIGATION:

{investigation}

DIAGNOSIS:

{diagnosis}

SOURCE FILES:

{json.dumps(files, indent=2)}

Generate the smallest safe remediation.

Return ONLY:

{{
  "changes": [
    {{
      "path": "...",
      "content": "complete file content"
    }}
  ],
  "deletions": [],
  "summary": "..."
}}
"""

            remediation_text = await run_agent(
                self.remediation_agent,
                remediation_prompt
            )

            try:
                patch = extract_json(remediation_text)

                for change in patch.get("changes", []):
                    for original in files:
                        if original["path"] == change["path"]:
                            change["old_content"] = original["content"]

                validate_patch(
                    patch,
                    self.config
                )

            except Exception as exc:

                self.store.update(
                    incident_id,
                    {
                        "status": "REMEDIATION_REJECTED",
                        "remediation_error": str(exc)
                    }
                )

                continue

            branch = (
                f"sentinelai/fix/"
                f"{incident_id.lower()}-"
                f"{uuid.uuid4().hex[:8]}"
            )

            try:

                self.github.create_branch_commit(
                    base_branch,
                    branch,
                    patch.get("changes", []),
                    patch.get("deletions", [])
                )

            except Exception as exc:

                self.store.update(
                    incident_id,
                    {
                        "status": "GITHUB_BRANCH_FAILED",
                        "github_error": str(exc)
                    }
                )

                continue

            self.store.update(
                incident_id,
                {
                    "status": "SANDBOX_TESTING",
                    "branch": branch,
                    "patch": patch
                }
            )

            build_result = self.sandbox.run(
                branch,
                incident_id,
                attempt
            )

            self.store.update(
                incident_id,
                {
                    f"attempt_{attempt}": build_result
                }
            )

            if build_result["status"] == "SUCCESS":

                successful_patch = patch
                successful_build = build_result

                break

            # Feed the failure back into diagnosis.

            failure_logs = get_recent_logs(
                f'labels.build_id="{build_result["build_id"]}"',
                minutes=30
            )

            diagnosis_prompt = f"""
The remediation attempt failed.

Original diagnosis:
{diagnosis}

Failed attempt:
{json.dumps(build_result, indent=2)}

Build evidence:
{json.dumps(failure_logs, indent=2)}

Determine what was wrong with the previous fix
and provide a corrected diagnosis.
"""

            diagnosis = await run_agent(
                self.diagnosis_agent,
                diagnosis_prompt
            )

        if not successful_patch:

            self.store.update(
                incident_id,
                {
                    "status": "FAILED_AFTER_MAX_ATTEMPTS",
                    "final_diagnosis": diagnosis
                }
            )

            return

        report_prompt = f"""
        You are SentinelAI's Reporting Agent.

        Create a concise evidence-backed incident remediation report.

        IMPORTANT:
        - Use ONLY the supplied evidence.
        - Do not invent tests, logs, confidence values, or results.
        - Clearly distinguish observed facts from inference.
        - Production was NOT modified.
        - Production deployment requires human approval.

        INCIDENT:
        {json.dumps(incident, default=str, indent=2)}

        INVESTIGATION:
        {investigation}

        FINAL DIAGNOSIS:
        {diagnosis}

        SUCCESSFUL PATCH:
        {json.dumps(successful_patch, indent=2)}

        SANDBOX BUILD:
        {json.dumps(successful_build, indent=2)}

        Previous attempts:
        {json.dumps(
            {
                k: v
                for k, v in incident.items()
                if k.startswith("attempt_")
            },
            default=str,
            indent=2,
        )}

        Produce:

        1. Executive summary
        2. Root cause
        3. Evidence
        4. Remediation performed
        5. Sandbox validation
        6. Failed attempts and rollback
        7. Files changed
        8. Risk assessment
        9. Production safety status
        10. Recommendation

        End with:

        PRODUCTION ACTION:
        Human approval required.
        """

        try:
            report = self.reporter.generate(
                report_prompt
            )
        except Exception as exc:
            report = (
                "Reporting Agent unavailable. "
                "Deterministic evidence follows.\n\n"
                f"Incident: {incident_id}\n"
                f"Root cause: {diagnosis}\n"
                f"Sandbox build: {successful_build}\n"
                f"Reporting error: {exc}"
            )

        self.store.update(
            incident_id,
            {
                "report": report,
                "status": "REPORT_GENERATED",
            },
        )

        pr_body = f"""
# SentinelAI Automated Remediation

## Incident

`{incident_id}`

## Root Cause

{diagnosis}

## Investigation

{investigation}

## Remediation

{successful_patch.get("summary", "")}

## Sandbox Validation

Build: PASS

Cloud Build:
{successful_build.get("log_url", "")}

## SentinelAI Report

{report}

## Safety

- Production modified by SentinelAI: NO
- Production deployed by SentinelAI: NO
- Production merge by SentinelAI: NO
- Human approval required: YES

## Repair limits

Maximum attempts: {max_attempts}

Changed-file limit:
{self.config["repair"]["max_changed_files"]}

This PR is ready for human review.
"""

        pr = self.github.create_pr(
            branch,
            base_branch,
            f"SentinelAI: remediate {incident_id}",
            pr_body
        )

        self.store.update(
            incident_id,
            {
                "status": "READY_FOR_HUMAN_APPROVAL",
                "pull_request": {
                    "number": pr["number"],
                    "url": pr["html_url"],
                    "branch": branch
                },
                "final_diagnosis": diagnosis,
                "successful_build": successful_build
            }
        )
