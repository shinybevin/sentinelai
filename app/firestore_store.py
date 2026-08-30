import hashlib
import re
from datetime import datetime, timedelta, timezone

from google.cloud import firestore


class Store:

    def __init__(self):
        self.db = firestore.Client()

    def incident_ref(self, incident_id):
        return self.db.collection("incidents").document(incident_id)

    def fingerprint_ref(self, fingerprint):
        return self.db.collection("fingerprints").document(fingerprint)

    def normalize(self, value):
        value = value or ""

        value = re.sub(
            r"\b[0-9a-f]{8}-[0-9a-f-]{27,}\b",
            "<UUID>",
            str(value),
            flags=re.I,
        )

        value = re.sub(
            r"\b\d+\b",
            "<ID>",
            str(value),
        )

        return str(value).strip()

    def fingerprint(
        self,
        service,
        environment,
        error_type,
        message,
        endpoint,
    ):
        raw = "|".join(
            [
                service or "unknown",
                environment or "production",
                error_type or "HTTP_5XX",
                self.normalize(message),
                self.normalize(endpoint),
            ]
        )

        return hashlib.sha256(
            raw.encode("utf-8")
        ).hexdigest()

    def create_or_get_incident(
        self,
        incident,
        dedupe_window_minutes=30,
    ):
        """
        Create a new incident or return an existing incident
        when the same error fingerprint was recently observed.

        The transaction is deliberately written so that the
        outer incident payload is never shadowed by a local
        variable inside the transaction callback.
        """

        if not isinstance(incident, dict):
            raise ValueError(
                "incident must be a JSON object"
            )

        # Make a defensive copy before entering the transaction.
        incoming_incident = dict(incident)

        fingerprint = self.fingerprint(
            incoming_incident.get(
                "service",
                "unknown",
            ),
            incoming_incident.get(
                "environment",
                "production",
            ),
            incoming_incident.get(
                "error_type",
                "HTTP_5XX",
            ),
            incoming_incident.get(
                "message",
                "",
            ),
            incoming_incident.get(
                "endpoint",
                "",
            ),
        )

        fp_ref = self.fingerprint_ref(
            fingerprint
        )

        transaction = self.db.transaction()

        @firestore.transactional
        def transaction_fn(transaction):
            now = datetime.now(timezone.utc)

            existing = fp_ref.get(
                transaction=transaction
            )

            if existing.exists:

                data = existing.to_dict() or {}

                last_seen = data.get(
                    "lastSeen"
                )

                if last_seen:

                    # Firestore timestamps normally come back
                    # as timezone-aware datetimes.
                    if last_seen.tzinfo is None:
                        last_seen = last_seen.replace(
                            tzinfo=timezone.utc
                        )

                    age = now - last_seen

                    if age <= timedelta(
                        minutes=dedupe_window_minutes
                    ):

                        existing_incident_id = data.get(
                            "incident_id"
                        )

                        if existing_incident_id:

                            existing_ref = self.incident_ref(
                                existing_incident_id
                            )

                            existing_incident = (
                                existing_ref.get(
                                    transaction=transaction
                                )
                            )

                            if existing_incident.exists:

                                existing_data = (
                                    existing_incident.to_dict()
                                    or {}
                                )

                                duplicate_count = int(
                                    existing_data.get(
                                        "duplicateCount",
                                        1,
                                    )
                                ) + 1

                                transaction.update(
                                    existing_ref,
                                    {
                                        "lastSeen": now,
                                        "duplicateCount": (
                                            duplicate_count
                                        ),
                                        "updatedAt": now,
                                    },
                                )

                                transaction.update(
                                    fp_ref,
                                    {
                                        "lastSeen": now,
                                    },
                                )

                                return (
                                    existing_incident_id,
                                    True,
                                )

            # IMPORTANT:
            # Use incoming_incident here instead of incident.
            # This avoids Python's closure/local-variable
            # shadowing problem.
            incident_id = incoming_incident.get(
                "incident_id"
            )

            if not incident_id:
                incident_id = (
                    "INC-"
                    + now.strftime(
                        "%Y%m%d-%H%M%S"
                    )
                    + "-"
                    + hashlib.sha1(
                        fingerprint.encode(
                            "utf-8"
                        )
                    ).hexdigest()[:6]
                )

            new_incident = dict(
                incoming_incident
            )

            new_incident[
                "incident_id"
            ] = incident_id

            new_incident[
                "fingerprint"
            ] = fingerprint

            new_incident[
                "status"
            ] = "QUEUED"

            new_incident[
                "attempt"
            ] = 0

            new_incident[
                "duplicateCount"
            ] = 1

            new_incident[
                "createdAt"
            ] = now

            new_incident[
                "updatedAt"
            ] = now

            new_incident[
                "lastSeen"
            ] = now

            transaction.set(
                self.incident_ref(
                    incident_id
                ),
                new_incident,
            )

            transaction.set(
                fp_ref,
                {
                    "incident_id": incident_id,
                    "createdAt": now,
                    "lastSeen": now,
                },
            )

            return (
                incident_id,
                False,
            )

        return transaction_fn(
            transaction
        )

    def update(
        self,
        incident_id,
        data,
    ):
        data = dict(data)

        data["updatedAt"] = (
            datetime.now(timezone.utc)
        )

        self.incident_ref(
            incident_id
        ).set(
            data,
            merge=True,
        )

    def get(
        self,
        incident_id,
    ):
        snapshot = self.incident_ref(
            incident_id
        ).get()

        if not snapshot.exists:
            return None

        return snapshot.to_dict()

    def list(self):
        result = []

        query = (
            self.db
            .collection("incidents")
            .order_by(
                "createdAt",
                direction=firestore.Query.DESCENDING,
            )
            .limit(50)
        )

        for snapshot in query.stream():
            result.append(
                snapshot.to_dict()
            )

        return result
