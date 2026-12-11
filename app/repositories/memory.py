"""Thread-safe in-memory implementations of DataRepository and ImageStorage."""

import threading
from datetime import datetime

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
from app.repositories.base import DataRepository, ImageStorage


class InMemoryDataRepository(DataRepository):
    """In-memory store enabling zero-credential local execution and fast unit tests."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._items: dict[str, ItemRecord] = {}
        self._matches: dict[str, MatchRecord] = {}
        self._claims: dict[str, ClaimRecord] = {}
        self._notifications: dict[str, NotificationRecord] = {}

    def create_item(self, item: ItemRecord) -> ItemRecord:
        with self._lock:
            self._items[item.id] = item.model_copy(deep=True)
            return item.model_copy(deep=True)

    def create_item_if_absent(self, item: ItemRecord) -> bool:
        with self._lock:
            if item.id in self._items:
                return False
            self._items[item.id] = item.model_copy(deep=True)
            return True

    def get_item(self, item_id: str) -> ItemRecord | None:
        with self._lock:
            item = self._items.get(item_id)
            return item.model_copy(deep=True) if item else None

    def update_item(self, item: ItemRecord) -> ItemRecord:
        with self._lock:
            self._items[item.id] = item.model_copy(deep=True)
            return item.model_copy(deep=True)

    def delete_item_and_related(self, item_id: str) -> bool:
        with self._lock:
            if item_id not in self._items:
                return False
            del self._items[item_id]
            match_ids = [
                mid
                for mid, m in self._matches.items()
                if m.lost_item_id == item_id or m.found_item_id == item_id
            ]
            for mid in match_ids:
                del self._matches[mid]
            claim_ids = [
                cid
                for cid, c in self._claims.items()
                if c.lost_item_id == item_id or c.found_item_id == item_id
            ]
            for cid in claim_ids:
                del self._claims[cid]
            notif_ids = [
                nid for nid, n in self._notifications.items() if n.item_id == item_id
            ]
            for nid in notif_ids:
                del self._notifications[nid]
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
        with self._lock:
            filtered = list(self._items.values())
            if report_type is not None:
                filtered = [i for i in filtered if i.report_type == report_type]
            if category is not None:
                filtered = [i for i in filtered if i.category == category]
            if location is not None:
                filtered = [i for i in filtered if i.location == location]
            if since is not None:
                filtered = [i for i in filtered if i.event_timestamp >= since]
            if status_exclude:
                filtered = [i for i in filtered if i.status not in status_exclude]

            filtered.sort(key=lambda i: i.created_at, reverse=True)
            total = len(filtered)
            start = max(0, (page - 1) * page_size)
            end = start + page_size
            return [i.model_copy(deep=True) for i in filtered[start:end]], total

    def list_candidate_items(
        self,
        *,
        report_type: ReportType,
        categories: set[ItemCategory],
    ) -> list[ItemRecord]:
        excluded = {ItemStatus.RETURNED, ItemStatus.CLOSED, ItemStatus.EXPIRED}
        with self._lock:
            return [
                i.model_copy(deep=True)
                for i in self._items.values()
                if i.report_type == report_type
                and i.category in categories
                and i.status not in excluded
            ]

    def count_items(self) -> int:
        with self._lock:
            return len(self._items)

    def create_match(self, match: MatchRecord) -> MatchRecord:
        with self._lock:
            for existing in self._matches.values():
                if (
                    existing.lost_item_id == match.lost_item_id
                    and existing.found_item_id == match.found_item_id
                ):
                    updated = match.model_copy(update={"id": existing.id}, deep=True)
                    self._matches[existing.id] = updated
                    return updated.model_copy(deep=True)
            self._matches[match.id] = match.model_copy(deep=True)
            return match.model_copy(deep=True)

    def get_match(self, match_id: str) -> MatchRecord | None:
        with self._lock:
            match = self._matches.get(match_id)
            return match.model_copy(deep=True) if match else None

    def list_matches_for_item(self, item_id: str) -> list[MatchRecord]:
        with self._lock:
            matches = [
                m.model_copy(deep=True)
                for m in self._matches.values()
                if m.lost_item_id == item_id or m.found_item_id == item_id
            ]
            matches.sort(key=lambda m: m.score, reverse=True)
            return matches

    def create_claim(self, claim: ClaimRecord) -> ClaimRecord:
        with self._lock:
            self._claims[claim.id] = claim.model_copy(deep=True)
            return claim.model_copy(deep=True)

    def get_claim(self, claim_id: str) -> ClaimRecord | None:
        with self._lock:
            claim = self._claims.get(claim_id)
            return claim.model_copy(deep=True) if claim else None

    def get_claim_by_match(self, match_id: str) -> ClaimRecord | None:
        with self._lock:
            for claim in self._claims.values():
                if claim.match_id == match_id:
                    return claim.model_copy(deep=True)
            return None

    def update_claim(self, claim: ClaimRecord) -> ClaimRecord:
        with self._lock:
            self._claims[claim.id] = claim.model_copy(deep=True)
            return claim.model_copy(deep=True)

    def create_notification(self, notification: NotificationRecord) -> NotificationRecord:
        with self._lock:
            self._notifications[notification.id] = notification.model_copy(deep=True)
            return notification.model_copy(deep=True)

    def list_notifications_for_item(self, item_id: str) -> list[NotificationRecord]:
        with self._lock:
            notes = [
                n.model_copy(deep=True)
                for n in self._notifications.values()
                if n.item_id == item_id
            ]
            notes.sort(key=lambda n: n.created_at, reverse=True)
            return notes

    def mark_notifications_read(self, item_id: str) -> int:
        with self._lock:
            updated = 0
            for nid, note in list(self._notifications.items()):
                if note.item_id == item_id and not note.read:
                    self._notifications[nid] = note.model_copy(update={"read": True})
                    updated += 1
            return updated

    def get_stats(self) -> dict[str, int]:
        with self._lock:
            closed_states = {ItemStatus.RETURNED, ItemStatus.CLOSED, ItemStatus.EXPIRED}
            open_reports = sum(1 for i in self._items.values() if i.status not in closed_states)
            items_returned = sum(
                1 for i in self._items.values() if i.status == ItemStatus.RETURNED
            )
            return {
                "open_reports": open_reports,
                "matches_made": len(self._matches),
                "items_returned": items_returned,
            }

    def get_existing_item_ids(self, item_ids: list[str]) -> set[str]:
        with self._lock:
            return {item_id for item_id in item_ids if item_id in self._items}

    def create_items_if_absent(self, items: list[ItemRecord]) -> list[ItemRecord]:
        created: list[ItemRecord] = []
        with self._lock:
            for item in items:
                if item.id not in self._items:
                    self._items[item.id] = item.model_copy(deep=True)
                    created.append(item.model_copy(deep=True))
        return created

    def list_matches_for_found_items(self, found_item_ids: list[str]) -> list[MatchRecord]:
        if not found_item_ids:
            return []
        wanted = set(found_item_ids)
        with self._lock:
            matches = [
                m.model_copy(deep=True)
                for m in self._matches.values()
                if m.found_item_id in wanted
            ]
            matches.sort(key=lambda m: m.score, reverse=True)
            return matches


class InMemoryImageStorage(ImageStorage):
    """In-memory binary store for sanitized and blurred thumbnails."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._objects: dict[str, tuple[bytes, str]] = {}

    def put_bytes(self, key: str, data: bytes, content_type: str) -> str:
        with self._lock:
            self._objects[key] = (data, content_type)
            return key

    def get_bytes(self, key: str) -> tuple[bytes, str] | None:
        with self._lock:
            return self._objects.get(key)

    def get_signed_url(self, key: str, expires_seconds: int = 300) -> str | None:
        return None

    def delete_bytes(self, key: str) -> None:
        with self._lock:
            self._objects.pop(key, None)
