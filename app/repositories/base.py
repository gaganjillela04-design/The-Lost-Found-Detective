"""Abstract repository and storage interfaces for items, matches, claims, and images."""

from abc import ABC, abstractmethod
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


class DataRepository(ABC):
    """Persistence contract implemented by both InMemory and Firestore backends."""

    @abstractmethod
    def create_item(self, item: ItemRecord) -> ItemRecord:
        """Persist a new lost or found item report."""

    @abstractmethod
    def create_item_if_absent(self, item: ItemRecord) -> bool:
        """Persist item only if its ID does not already exist; return True if created."""

    @abstractmethod
    def get_item(self, item_id: str) -> ItemRecord | None:
        """Fetch an item by ID."""

    @abstractmethod
    def update_item(self, item: ItemRecord) -> ItemRecord:
        """Update an existing item record."""

    @abstractmethod
    def delete_item_and_related(self, item_id: str) -> bool:
        """Delete an item and any matches, claims, and notifications referencing it."""

    @abstractmethod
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
        """Return paginated items matching filters and total count."""

    @abstractmethod
    def list_candidate_items(
        self,
        *,
        report_type: ReportType,
        categories: set[ItemCategory],
    ) -> list[ItemRecord]:
        """Fetch active opposite-type candidates for matching pre-filter."""

    @abstractmethod
    def count_items(self) -> int:
        """Return total number of stored reports."""

    @abstractmethod
    def create_match(self, match: MatchRecord) -> MatchRecord:
        """Persist a match between a lost and found report."""

    @abstractmethod
    def get_match(self, match_id: str) -> MatchRecord | None:
        """Fetch a match by ID."""

    @abstractmethod
    def list_matches_for_item(self, item_id: str) -> list[MatchRecord]:
        """Return ranked matches involving the given item ID."""

    @abstractmethod
    def create_claim(self, claim: ClaimRecord) -> ClaimRecord:
        """Persist a verification claim."""

    @abstractmethod
    def get_claim(self, claim_id: str) -> ClaimRecord | None:
        """Fetch a claim by ID."""

    @abstractmethod
    def get_claim_by_match(self, match_id: str) -> ClaimRecord | None:
        """Fetch an existing claim for a match ID, if any."""

    @abstractmethod
    def update_claim(self, claim: ClaimRecord) -> ClaimRecord:
        """Update an existing verification claim."""

    @abstractmethod
    def create_notification(self, notification: NotificationRecord) -> NotificationRecord:
        """Persist an in-app notification."""

    @abstractmethod
    def list_notifications_for_item(self, item_id: str) -> list[NotificationRecord]:
        """Return notifications for a given item report, newest first."""

    @abstractmethod
    def mark_notifications_read(self, item_id: str) -> int:
        """Mark all notifications for an item as read; returns count updated."""

    @abstractmethod
    def get_stats(self) -> dict[str, int]:
        """Return platform stats: open_reports, matches_made, items_returned."""


class ImageStorage(ABC):
    """Binary object storage contract implemented by InMemory and GCS backends."""

    @abstractmethod
    def put_bytes(self, key: str, data: bytes, content_type: str) -> str:
        """Store image bytes under key and return key."""

    @abstractmethod
    def get_bytes(self, key: str) -> tuple[bytes, str] | None:
        """Retrieve (data, content_type) for key, or None if missing."""

    @abstractmethod
    def get_signed_url(self, key: str, expires_seconds: int = 300) -> str | None:
        """Return a short-lived signed URL if supported, else None."""

    @abstractmethod
    def delete_bytes(self, key: str) -> None:
        """Delete stored bytes if present."""
