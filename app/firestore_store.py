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
            value,
            flags=re.I,
        )

        value = re.sub(
            r"\b\d+\b",
            "<ID>",
            value,
        )

        return value.strip()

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

        return hashlib.sha256(raw.encode()).hexdigest()

    def create_or_get_incident(self, incident, dedupe_window_minutes=30):

        fingerprint = self.fingerprint(
            incident.get("service", "unknown"),
            incident.get("environment", "production"),
            incident.get("error_type", "HTTP_5XX"),
            incident.get("message", ""),
            incident.get("endpoint", ""),
        )

        fp_ref = self.fingerprint_ref(fingerprint)
        transaction = self.db.transaction()

        @firestore.transactional
        def transaction_fn(transaction):

            now = datetime.now(timezone.utc)

            existing = fp_ref.get(transaction=transaction)

            if existing.exists:

                data = existing.to_dict() or {}

                last_seen = data.get("lastSeen")

                if last_seen:
                    age = now - last_seen

                    if age <= timedelta(
                        minutes=dedupe_window_minutes
                    ):

                        incident_id = data["incident_id"]

                        incident_ref = self.incident_ref(
                            incident_id
                        )

                        existing_incident = incident_ref.get(
                            transaction=transaction
                        )

                        if existing_incident.exists:

                            existing_data = (
                                existing_incident.to_dict() or {}
                            )

                            duplicate_count = int(
                                existing_data.get(
                                    "duplicateCount",
                                    1,
                                )
                            ) + 1

                            transaction.update(
                                incident_ref,
                                {
                                    "lastSeen": now,
                                    "duplicateCount": duplicate_count,
                                    "updatedAt": now,
                                },
                            )

                            transaction.update(
                                fp_ref,
                                {
                                    "lastSeen": now,
                                },
                            )

                            return incident_id, True

            incident_id = incident.get("incident_id")

            if not incident_id:
                incident_id = (
                    "INC-"
                    + now.strftime("%Y%m%d-%H%M%S")
                    + "-"
                    + hashlib.sha1(
                        fingerprint.encode()
                    ).hexdigest()[:6]
                )

            incident = dict(incident)

            incident["incident_id"] = incident_id
            incident["fingerprint"] = fingerprint
            incident["status"] = "QUEUED"
            incident["attempt"] = 0
            incident["duplicateCount"] = 1
            incident["createdAt"] = now
            incident["updatedAt"] = now

            transaction.set(
                self.incident_ref(incident_id),
                incident,
            )

            transaction.set(
                fp_ref,
                {
                    "incident_id": incident_id,
                    "createdAt": now,
                    "lastSeen": now,
                },
            )

            return incident_id, False

        return transaction_fn(transaction)

    def update(self, incident_id, data):
        data["updatedAt"] = datetime.now(timezone.utc)

        self.incident_ref(incident_id).set(
            data,
            merge=True,
        )

    def get(self, incident_id):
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
            result.append(snapshot.to_dict())

        return result
