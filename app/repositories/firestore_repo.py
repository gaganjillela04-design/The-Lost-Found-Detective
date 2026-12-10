"""Google Cloud Firestore implementation of DataRepository."""

from datetime import datetime
from typing import Any

from google.api_core import exceptions as gcp_exceptions
from google.cloud import firestore

from app.models import (
    CampusLocation,
    ClaimRecord,
    ItemCategory,
    ItemRecord,
    ItemStatus,
    MatchRecord,
    NotificationRecord,
    ReportType,
)
from app.repositories.base import DataRepository


class FirestoreDataRepository(DataRepository):
    """Firestore repository reusing a single client instance across requests."""

    ITEMS_COLLECTION = "items"
    MATCHES_COLLECTION = "matches"
    CLAIMS_COLLECTION = "claims"
    NOTIFICATIONS_COLLECTION = "notifications"

    def __init__(
        self,
        project_id: str,
        database: str = "(default)",
        credentials: Any | None = None,
    ) -> None:
        self._client = firestore.Client(
            project=project_id or None,
            database=database,
            credentials=credentials,
        )

    @staticmethod
    def _serialize(model: Any) -> dict[str, Any]:
        return model.model_dump(mode="json")

    def create_item(self, item: ItemRecord) -> ItemRecord:
        self._client.collection(self.ITEMS_COLLECTION).document(item.id).set(self._serialize(item))
        return item

    def create_item_if_absent(self, item: ItemRecord) -> bool:
        doc_ref = self._client.collection(self.ITEMS_COLLECTION).document(item.id)
        try:
            doc_ref.create(self._serialize(item))
            return True
        except gcp_exceptions.AlreadyExists:
            return False

    def get_item(self, item_id: str) -> ItemRecord | None:
        snap = self._client.collection(self.ITEMS_COLLECTION).document(item_id).get()
        if not snap.exists:
            return None
        return ItemRecord.model_validate(snap.to_dict())

    def update_item(self, item: ItemRecord) -> ItemRecord:
        self._client.collection(self.ITEMS_COLLECTION).document(item.id).set(self._serialize(item))
        return item

    def delete_item_and_related(self, item_id: str) -> bool:
        doc_ref = self._client.collection(self.ITEMS_COLLECTION).document(item_id)
        if not doc_ref.get().exists:
            return False
        for field in ("lost_item_id", "found_item_id"):
            for m in (
                self._client.collection(self.MATCHES_COLLECTION)
                .where(field, "==", item_id)
                .stream()
            ):
                m.reference.delete()
            for c in (
                self._client.collection(self.CLAIMS_COLLECTION)
                .where(field, "==", item_id)
                .stream()
            ):
                c.reference.delete()
        for n in (
            self._client.collection(self.NOTIFICATIONS_COLLECTION)
            .where("item_id", "==", item_id)
            .stream()
        ):
            n.reference.delete()
        doc_ref.delete()
        return True

    def list_items(
        self,
        *,
        report_type: ReportType | None = None,
        category: ItemCategory | None = None,
        location: CampusLocation | None = None,
        since: datetime | None = None,
        status_exclude: set[ItemStatus] | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[ItemRecord], int]:
        query: Any = self._client.collection(self.ITEMS_COLLECTION)
        if report_type is not None:
            query = query.where("report_type", "==", report_type.value)
        if category is not None:
            query = query.where("category", "==", category.value)
        if location is not None:
            query = query.where("location", "==", location.value)

        docs = [ItemRecord.model_validate(doc.to_dict()) for doc in query.stream()]
        if since is not None:
            docs = [d for d in docs if d.event_timestamp >= since]
        if status_exclude:
            docs = [d for d in docs if d.status not in status_exclude]

        docs.sort(key=lambda d: d.created_at, reverse=True)
        total = len(docs)
        start = max(0, (page - 1) * page_size)
        return docs[start : start + page_size], total

    def list_candidate_items(
        self,
        *,
        report_type: ReportType,
        categories: set[ItemCategory],
    ) -> list[ItemRecord]:
        excluded = {ItemStatus.RETURNED, ItemStatus.CLOSED, ItemStatus.EXPIRED}
        cat_values = [c.value for c in categories]
        query = (
            self._client.collection(self.ITEMS_COLLECTION)
            .where("report_type", "==", report_type.value)
            .where("category", "in", cat_values[:10])
        )
        items = [ItemRecord.model_validate(doc.to_dict()) for doc in query.stream()]
        return [i for i in items if i.status not in excluded]

    def count_items(self) -> int:
        agg = self._client.collection(self.ITEMS_COLLECTION).count().get()
        return int(agg[0][0].value)

    def create_match(self, match: MatchRecord) -> MatchRecord:
        if match.id.startswith("seed-"):
            self._client.collection(self.MATCHES_COLLECTION).document(match.id).set(
                self._serialize(match)
            )
            return match
        existing_query = (
            self._client.collection(self.MATCHES_COLLECTION)
            .where("lost_item_id", "==", match.lost_item_id)
            .where("found_item_id", "==", match.found_item_id)
            .limit(1)
        )
        existing = list(existing_query.stream())
        if existing:
            existing_id = existing[0].id
            updated = match.model_copy(update={"id": existing_id})
            self._client.collection(self.MATCHES_COLLECTION).document(existing_id).set(
                self._serialize(updated)
            )
            return updated
        self._client.collection(self.MATCHES_COLLECTION).document(match.id).set(
            self._serialize(match)
        )
        return match

    def get_match(self, match_id: str) -> MatchRecord | None:
        snap = self._client.collection(self.MATCHES_COLLECTION).document(match_id).get()
        if not snap.exists:
            return None
        return MatchRecord.model_validate(snap.to_dict())

    def list_matches_for_item(self, item_id: str) -> list[MatchRecord]:
        lost_docs = (
            self._client.collection(self.MATCHES_COLLECTION)
            .where("lost_item_id", "==", item_id)
            .stream()
        )
        found_docs = (
            self._client.collection(self.MATCHES_COLLECTION)
            .where("found_item_id", "==", item_id)
            .stream()
        )
        by_id: dict[str, MatchRecord] = {}
        for doc in list(lost_docs) + list(found_docs):
            m = MatchRecord.model_validate(doc.to_dict())
            by_id[m.id] = m
        matches = list(by_id.values())
        matches.sort(key=lambda m: m.score, reverse=True)
        return matches

    def create_claim(self, claim: ClaimRecord) -> ClaimRecord:
        self._client.collection(self.CLAIMS_COLLECTION).document(claim.id).set(
            self._serialize(claim)
        )
        return claim

    def get_claim(self, claim_id: str) -> ClaimRecord | None:
        snap = self._client.collection(self.CLAIMS_COLLECTION).document(claim_id).get()
        if not snap.exists:
            return None
        return ClaimRecord.model_validate(snap.to_dict())

    def get_claim_by_match(self, match_id: str) -> ClaimRecord | None:
        docs = list(
            self._client.collection(self.CLAIMS_COLLECTION)
            .where("match_id", "==", match_id)
            .limit(1)
            .stream()
        )
        if not docs:
            return None
        return ClaimRecord.model_validate(docs[0].to_dict())

    def update_claim(self, claim: ClaimRecord) -> ClaimRecord:
        self._client.collection(self.CLAIMS_COLLECTION).document(claim.id).set(
            self._serialize(claim)
        )
        return claim

    def create_notification(self, notification: NotificationRecord) -> NotificationRecord:
        self._client.collection(self.NOTIFICATIONS_COLLECTION).document(notification.id).set(
            self._serialize(notification)
        )
        return notification

    def list_notifications_for_item(self, item_id: str) -> list[NotificationRecord]:
        docs = (
            self._client.collection(self.NOTIFICATIONS_COLLECTION)
            .where("item_id", "==", item_id)
            .stream()
        )
        notes = [NotificationRecord.model_validate(doc.to_dict()) for doc in docs]
        notes.sort(key=lambda n: n.created_at, reverse=True)
        return notes

    def mark_notifications_read(self, item_id: str) -> int:
        docs = (
            self._client.collection(self.NOTIFICATIONS_COLLECTION)
            .where("item_id", "==", item_id)
            .where("read", "==", False)
            .stream()
        )
        updated = 0
        for doc in docs:
            doc.reference.update({"read": True})
            updated += 1
        return updated

    def get_stats(self) -> dict[str, int]:
        closed_states = {ItemStatus.RETURNED, ItemStatus.CLOSED, ItemStatus.EXPIRED}
        items = [
            ItemRecord.model_validate(doc.to_dict())
            for doc in self._client.collection(self.ITEMS_COLLECTION).stream()
        ]
        open_reports = sum(1 for i in items if i.status not in closed_states)
        items_returned = sum(1 for i in items if i.status == ItemStatus.RETURNED)
        matches_agg = self._client.collection(self.MATCHES_COLLECTION).count().get()
        return {
            "open_reports": open_reports,
            "matches_made": int(matches_agg[0][0].value),
            "items_returned": items_returned,
        }
