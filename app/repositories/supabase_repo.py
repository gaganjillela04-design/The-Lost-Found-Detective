"""Supabase Postgres implementation of DataRepository using PostgREST."""

from datetime import UTC, datetime
from typing import Any

from supabase.lib.client_options import SyncClientOptions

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
from supabase import Client, create_client


def create_supabase_client(supabase_url: str, service_role_key: str) -> Client:
    """Create a server-side Supabase client without persisting user sessions."""
    url = supabase_url.strip()
    key = service_role_key.strip()
    if not url or not key:
        raise ValueError(
            "SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be set when STORAGE_BACKEND=supabase"
        )
    options = SyncClientOptions(
        auto_refresh_token=False,
        persist_session=False,
        postgrest_client_timeout=15,
        storage_client_timeout=20,
    )
    return create_client(url, key, options=options)


class SupabaseDataRepository(DataRepository):
    """Postgres repository backed by Supabase PostgREST using a server-side client."""

    ITEMS_TABLE = "items"
    MATCHES_TABLE = "matches"
    CLAIMS_TABLE = "claims"
    NOTIFICATIONS_TABLE = "notifications"

    def __init__(self, client: Any) -> None:
        self._client = client

    @staticmethod
    def _serialize(model: Any) -> dict[str, Any]:
        return model.model_dump(mode="json")

    def check_connection(self) -> None:
        """Verify Postgres tables are reachable and responsive."""
        self._client.table(self.ITEMS_TABLE).select("id").limit(1).execute()

    def create_item(self, item: ItemRecord) -> ItemRecord:
        self._client.table(self.ITEMS_TABLE).insert(self._serialize(item)).execute()
        return item.model_copy(deep=True)

    def create_item_if_absent(self, item: ItemRecord) -> bool:
        res = (
            self._client.table(self.ITEMS_TABLE)
            .upsert(self._serialize(item), on_conflict="id", ignore_duplicates=True)
            .execute()
        )
        return bool(res.data)

    def get_item(self, item_id: str) -> ItemRecord | None:
        res = self._client.table(self.ITEMS_TABLE).select("*").eq("id", item_id).limit(1).execute()
        if not res.data:
            return None
        return ItemRecord.model_validate(res.data[0])

    def update_item(self, item: ItemRecord) -> ItemRecord:
        self._client.table(self.ITEMS_TABLE).update(self._serialize(item)).eq(
            "id", item.id
        ).execute()
        return item.model_copy(deep=True)

    def delete_item_and_related(self, item_id: str) -> bool:
        if self.get_item(item_id) is None:
            return False
        self._client.table(self.NOTIFICATIONS_TABLE).delete().eq("item_id", item_id).execute()
        self._client.table(self.CLAIMS_TABLE).delete().or_(
            f"lost_item_id.eq.{item_id},found_item_id.eq.{item_id}"
        ).execute()
        self._client.table(self.MATCHES_TABLE).delete().or_(
            f"lost_item_id.eq.{item_id},found_item_id.eq.{item_id}"
        ).execute()
        self._client.table(self.ITEMS_TABLE).delete().eq("id", item_id).execute()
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
        query = self._client.table(self.ITEMS_TABLE).select("*", count="exact")
        if report_type is not None:
            query = query.eq("report_type", report_type.value)
        if category is not None:
            query = query.eq("category", category.value)
        if location is not None:
            query = query.eq("location", location.value)
        if since is not None:
            since_utc = since.replace(tzinfo=UTC) if since.tzinfo is None else since.astimezone(UTC)
            query = query.gte("event_timestamp", since_utc.isoformat())
        if status_exclude:
            for st in status_exclude:
                query = query.neq("status", st.value)

        start = max(0, (page - 1) * page_size)
        end = start + page_size - 1
        res = query.order("created_at", desc=True).range(start, end).execute()
        items = [ItemRecord.model_validate(row) for row in (res.data or [])]
        total = int(res.count) if res.count is not None else len(items)
        return items, total

    def list_candidate_items(
        self,
        *,
        report_type: ReportType,
        categories: set[ItemCategory],
    ) -> list[ItemRecord]:
        if not categories:
            return []
        excluded = (ItemStatus.RETURNED, ItemStatus.CLOSED, ItemStatus.EXPIRED)
        query = (
            self._client.table(self.ITEMS_TABLE)
            .select("*")
            .eq("report_type", report_type.value)
            .in_("category", [c.value for c in categories])
        )
        for st in excluded:
            query = query.neq("status", st.value)
        res = query.execute()
        return [ItemRecord.model_validate(row) for row in (res.data or [])]

    def count_items(self) -> int:
        res = self._client.table(self.ITEMS_TABLE).select("id", count="exact", head=True).execute()
        return int(res.count or 0)

    def create_match(self, match: MatchRecord) -> MatchRecord:
        if match.id.startswith("seed-"):
            self._client.table(self.MATCHES_TABLE).upsert(
                self._serialize(match), on_conflict="id"
            ).execute()
            return match.model_copy(deep=True)

        existing = (
            self._client.table(self.MATCHES_TABLE)
            .select("id")
            .eq("lost_item_id", match.lost_item_id)
            .eq("found_item_id", match.found_item_id)
            .limit(1)
            .execute()
        )
        if existing.data:
            existing_id = str(existing.data[0]["id"])
            updated = match.model_copy(update={"id": existing_id}, deep=True)
            self._client.table(self.MATCHES_TABLE).update(self._serialize(updated)).eq(
                "id", existing_id
            ).execute()
            return updated

        self._client.table(self.MATCHES_TABLE).insert(self._serialize(match)).execute()
        return match.model_copy(deep=True)

    def get_match(self, match_id: str) -> MatchRecord | None:
        res = (
            self._client.table(self.MATCHES_TABLE).select("*").eq("id", match_id).limit(1).execute()
        )
        if not res.data:
            return None
        return MatchRecord.model_validate(res.data[0])

    def list_matches_for_item(self, item_id: str) -> list[MatchRecord]:
        res = (
            self._client.table(self.MATCHES_TABLE)
            .select("*")
            .or_(f"lost_item_id.eq.{item_id},found_item_id.eq.{item_id}")
            .order("score", desc=True)
            .execute()
        )
        matches = [MatchRecord.model_validate(row) for row in (res.data or [])]
        matches.sort(key=lambda m: m.score, reverse=True)
        return matches

    def create_claim(self, claim: ClaimRecord) -> ClaimRecord:
        self._client.table(self.CLAIMS_TABLE).insert(self._serialize(claim)).execute()
        return claim.model_copy(deep=True)

    def get_claim(self, claim_id: str) -> ClaimRecord | None:
        res = (
            self._client.table(self.CLAIMS_TABLE).select("*").eq("id", claim_id).limit(1).execute()
        )
        if not res.data:
            return None
        return ClaimRecord.model_validate(res.data[0])

    def get_claim_by_match(self, match_id: str) -> ClaimRecord | None:
        res = (
            self._client.table(self.CLAIMS_TABLE)
            .select("*")
            .eq("match_id", match_id)
            .limit(1)
            .execute()
        )
        if not res.data:
            return None
        return ClaimRecord.model_validate(res.data[0])

    def update_claim(self, claim: ClaimRecord) -> ClaimRecord:
        self._client.table(self.CLAIMS_TABLE).update(self._serialize(claim)).eq(
            "id", claim.id
        ).execute()
        return claim.model_copy(deep=True)

    def create_notification(self, notification: NotificationRecord) -> NotificationRecord:
        self._client.table(self.NOTIFICATIONS_TABLE).upsert(
            self._serialize(notification), on_conflict="id"
        ).execute()
        return notification.model_copy(deep=True)

    def list_notifications_for_item(self, item_id: str) -> list[NotificationRecord]:
        res = (
            self._client.table(self.NOTIFICATIONS_TABLE)
            .select("*")
            .eq("item_id", item_id)
            .order("created_at", desc=True)
            .execute()
        )
        notes = [NotificationRecord.model_validate(row) for row in (res.data or [])]
        notes.sort(key=lambda n: n.created_at, reverse=True)
        return notes

    def mark_notifications_read(self, item_id: str) -> int:
        res = (
            self._client.table(self.NOTIFICATIONS_TABLE)
            .update({"read": True})
            .eq("item_id", item_id)
            .eq("read", False)
            .execute()
        )
        return len(res.data or [])

    def get_stats(self) -> dict[str, int]:
        closed_states = {
            ItemStatus.RETURNED.value,
            ItemStatus.CLOSED.value,
            ItemStatus.EXPIRED.value,
        }
        items_res = self._client.table(self.ITEMS_TABLE).select("status").execute()
        statuses = [row["status"] for row in (items_res.data or [])]
        open_reports = sum(1 for st in statuses if st not in closed_states)
        items_returned = sum(1 for st in statuses if st == ItemStatus.RETURNED.value)
        matches_res = (
            self._client.table(self.MATCHES_TABLE).select("id", count="exact", head=True).execute()
        )
        return {
            "open_reports": open_reports,
            "matches_made": int(matches_res.count or 0),
            "items_returned": items_returned,
        }
