import os

from google.adk.agents import LlmAgent
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types


MODEL = os.getenv(
    "GEMINI_MODEL",
    "gemini-3.6-flash"
)


def build_agents():

    investigation = LlmAgent(
        name="InvestigationAgent",
        model=MODEL,
        instruction="""
You are SentinelAI's Investigation Agent.

You investigate production incidents.

You must:
1. identify the affected service
2. identify the likely error
3. correlate logs and recent changes
4. identify candidate source files
5. distinguish evidence from speculation
6. never recommend modifying production directly

Return a concise investigation with:
- summary
- evidence
- candidate_files
- recent_change
- confidence
"""
    )

    diagnosis = LlmAgent(
        name="DiagnosisAgent",
        model=MODEL,
        instruction="""
You are SentinelAI's Diagnosis Agent.

Given an incident investigation, source files,
tests and build failures, determine the most likely
root cause.

Do not invent evidence.

Return:
- root_cause
- evidence
- affected_files
- recommended_fix
- confidence
- risk
"""
    )

    remediation = LlmAgent(
        name="RemediationAgent",
        model=MODEL,
        instruction="""
You are SentinelAI's Remediation Agent.

Generate the smallest safe code change that fixes
the diagnosed production problem.

Rules:
- production must never be modified
- never modify CI/CD security
- never modify IAM
- never modify secrets
- never modify the SentinelAI infrastructure
- prefer minimal changes
- preserve existing APIs
- preserve existing behavior
- add or update tests when appropriate

Return ONLY JSON:

{
  "changes": [
    {
      "path": "relative/path",
      "content": "complete new file content"
    }
  ],
  "deletions": [],
  "summary": "what changed"
}

Do not return markdown.
"""
    )

    return investigation, diagnosis, remediation


async def run_agent(agent, prompt):

    sessions = InMemorySessionService()

    session = await sessions.create_session(
        app_name="sentinelai",
        user_id="sentinel",
    )

    runner = Runner(
        agent=agent,
        app_name="sentinelai",
        session_service=sessions
    )

    message = types.Content(
        role="user",
        parts=[
            types.Part.from_text(text=prompt)
        ]
    )

    final_text = ""

    async for event in runner.run_async(
        user_id=session.user_id,
        session_id=session.id,
        new_message=message
    ):
        if event.is_final_response():
            if event.content and event.content.parts:
                final_text = event.content.parts[0].text

    return final_text
