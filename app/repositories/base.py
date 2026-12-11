"""Abstract repository and storage interfaces for items, matches, claims, and images."""

from abc import ABC, abstractmethod
from datetime import datetime

from app.models import (
    CampusLocation,
    ClaimRecord,
    ItemCategory,
    ItemPublicResponse,
    ItemRecord,
    ItemStatus,
    MatchRecord,
    NotificationRecord,
    ReportType,
)


def item_record_to_public(item: ItemRecord) -> ItemPublicResponse:
    """Project an ItemRecord into an ItemPublicResponse without circular imports."""
    has_image = bool(item.image_key or item.blurred_image_key)
    return ItemPublicResponse(
        id=item.id,
        report_type=item.report_type,
        category=item.category,
        description=item.description,
        event_timestamp=item.event_timestamp,
        location=item.location,
        status=item.status,
        public_attributes=item.public_attributes,
        has_image=has_image,
        is_sensitive_id=item.is_sensitive_id,
        image_url=f"/api/reports/{item.id}/image" if has_image else None,
        agent_logs=item.agent_logs,
        created_at=item.created_at,
        updated_at=item.updated_at,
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

    def get_existing_item_ids(self, item_ids: list[str]) -> set[str]:
        """Return subset of item_ids currently present in persistence."""
        return {item_id for item_id in item_ids if self.get_item(item_id) is not None}

    def create_items_if_absent(self, items: list[ItemRecord]) -> list[ItemRecord]:
        """Bulk-insert items whose IDs do not already exist; return created items."""
        return [item for item in items if self.create_item_if_absent(item)]

    def list_matches_for_found_items(self, found_item_ids: list[str]) -> list[MatchRecord]:
        """Return matches for a batch of found item IDs, sorted by score descending."""
        by_id: dict[str, MatchRecord] = {}
        for found_id in found_item_ids:
            for match in self.list_matches_for_item(found_id):
                by_id[match.id] = match
        matches = list(by_id.values())
        matches.sort(key=lambda m: m.score, reverse=True)
        return matches

    def list_public_items(
        self,
        *,
        report_type: ReportType | None = None,
        category: ItemCategory | None = None,
        location: CampusLocation | None = None,
        since: datetime | None = None,
        status_exclude: set[ItemStatus] | None = None,
        page: int = 1,
        page_size: int = 20,
        include_logs: bool = True,
    ) -> tuple[list[ItemPublicResponse], int]:
        """Return paginated public item projections without heavy private fields."""
        items, total = self.list_items(
            report_type=report_type,
            category=category,
            location=location,
            since=since,
            status_exclude=status_exclude,
            page=page,
            page_size=page_size,
        )
        return [item_record_to_public(i) for i in items], total

    def get_public_items_by_ids(self, item_ids: list[str]) -> dict[str, ItemPublicResponse]:
        """Fetch public projections for a batch of item IDs in one lookup."""
        result: dict[str, ItemPublicResponse] = {}
        for item_id in dict.fromkeys(item_ids):
            item = self.get_item(item_id)
            if item is not None:
                result[item_id] = item_record_to_public(item)
        return result

    def get_public_item_with_token_hash(
        self, item_id: str
    ) -> tuple[ItemPublicResponse, str] | None:
        """Fetch a single item's public projection and token_hash for detail rendering."""
        item = self.get_item(item_id)
        if item is None:
            return None
        return item_record_to_public(item), item.token_hash

    def get_item_image_meta(
        self, item_id: str
    ) -> tuple[str, bool, str | None, str | None] | None:
        """Fetch (token_hash, is_sensitive_id, image_key, blurred_image_key) for image access."""
        item = self.get_item(item_id)
        if item is None:
            return None
        return (
            item.token_hash,
            item.is_sensitive_id,
            item.image_key,
            item.blurred_image_key,
        )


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
