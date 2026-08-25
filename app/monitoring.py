from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from google.cloud import logging


def get_recent_logs(
    filter_expression,
    minutes=15,
    limit=60,
):

    client = logging.Client()

    since = (
        datetime.now(timezone.utc)
        - timedelta(minutes=minutes)
    ).isoformat()

    query = (
        f"({filter_expression}) "
        f'AND timestamp>="{since}"'
    )

    entries = client.list_entries(
        filter_=query,
        order_by=logging.DESCENDING,
        page_size=limit,
    )

    result = []

    for entry in entries:

        if len(result) >= limit:
            break

        payload = entry.payload

        if isinstance(payload, dict):
            payload_dict = payload
            payload_text = str(payload)
        else:
            payload_dict = {}
            payload_text = str(payload)

        resource_labels = {}

        if entry.resource:
            resource_labels = dict(
                entry.resource.labels or {}
            )

        http_request = (
            dict(entry.http_request)
            if entry.http_request
            else {}
        )

        request_url = (
            http_request.get("requestUrl")
            or ""
        )

        endpoint = request_url

        if request_url:
            parsed = urlsplit(request_url)
            endpoint = parsed.path or request_url

        method = (
            http_request.get("requestMethod")
            or ""
        )

        if method and endpoint:
            endpoint = f"{method} {endpoint}"

        status = http_request.get("status")

        error_type = (
            payload_dict.get("error_type")
            or payload_dict.get("errorType")
            or (
                f"HTTP_{status}"
                if status
                else "HTTP_5XX"
            )
        )

        message = (
            payload_dict.get("message")
            or payload_dict.get("error")
            or payload_text
        )

        result.append(
            {
                "timestamp": (
                    entry.timestamp.isoformat()
                    if entry.timestamp
                    else None
                ),
                "severity": entry.severity,
                "log_name": entry.log_name,
                "service": (
                    resource_labels.get(
                        "service_name"
                    )
                    or resource_labels.get(
                        "revision_name"
                    )
                    or "unknown"
                ),
                "resource_labels": resource_labels,
                "http_status": status,
                "method": method,
                "endpoint": endpoint,
                "error_type": error_type,
                "message": str(message)[:4000],
                "payload": payload_text[:4000],
                "trace": entry.trace,
            }
        )

    return result
