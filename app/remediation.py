import json
import re


def extract_json(text):
    text = text.strip()

    text = re.sub(
        r"^```json\s*",
        "",
        text,
        flags=re.I
    )

    text = re.sub(
        r"^```\s*",
        "",
        text
    )

    text = re.sub(
        r"\s*```$",
        "",
        text
    )

    start = text.find("{")
    end = text.rfind("}")

    if start < 0 or end < 0:
        raise ValueError("Agent did not return JSON")

    return json.loads(text[start:end + 1])


def validate_patch(patch, config):
    changes = patch.get("changes", [])
    deletions = patch.get("deletions", [])

    max_files = config["repair"]["max_changed_files"]

    if len(changes) + len(deletions) > max_files:
        raise ValueError("Patch exceeds changed-file limit")

    added = 0
    deleted = 0

    for change in changes:
        old_lines = change.get("old_content", "").splitlines()
        new_lines = change.get("content", "").splitlines()

        added += max(0, len(new_lines) - len(old_lines))
        deleted += max(0, len(old_lines) - len(new_lines))

    if added > config["repair"]["max_added_lines"]:
        raise ValueError("Patch exceeds added-line limit")

    if deleted > config["repair"]["max_deleted_lines"]:
        raise ValueError("Patch exceeds deleted-line limit")

    if added + deleted > config["repair"]["max_total_changed_lines"]:
        raise ValueError("Patch exceeds total-line limit")

    return True
