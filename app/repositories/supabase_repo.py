"""Supabase Postgres implementation of DataRepository using PostgREST."""

import threading
from datetime import UTC, datetime
from typing import Any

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
from app.repositories.base import DataRepository

_SUPABASE_CLIENT_LOCK = threading.Lock()
_SUPABASE_CLIENT_CACHE: dict[tuple[str, str], Any] = {}

PUBLIC_SUMMARY_COLUMNS = (
    "id,report_type,category,description,event_timestamp,location,status,"
    "public_attributes,image_key,blurred_image_key,is_sensitive_id,created_at,updated_at"
)
PUBLIC_WITH_LOGS_COLUMNS = f"{PUBLIC_SUMMARY_COLUMNS},agent_logs"
PUBLIC_DETAIL_COLUMNS = f"{PUBLIC_WITH_LOGS_COLUMNS},token_hash"
IMAGE_META_COLUMNS = "id,token_hash,is_sensitive_id,image_key,blurred_image_key"


def create_supabase_client(supabase_url: str, service_role_key: str) -> Any:
    """Create or reuse a server-side Supabase client without persisting user sessions."""
    url = supabase_url.strip()
    key = service_role_key.strip()
    if not url or not key:
        raise ValueError(
            "SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be set when STORAGE_BACKEND=supabase"
        )
    cache_key = (url, key)
    with _SUPABASE_CLIENT_LOCK:
        cached = _SUPABASE_CLIENT_CACHE.get(cache_key)
        if cached is not None:
            return cached

        from supabase.lib.client_options import SyncClientOptions

        from supabase import create_client

        options = SyncClientOptions(
            auto_refresh_token=False,
            persist_session=False,
            postgrest_client_timeout=15,
            storage_client_timeout=20,
        )
        client = create_client(url, key, options=options)
        _SUPABASE_CLIENT_CACHE[cache_key] = client
        return client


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

    @staticmethod
    def _row_to_public_item(row: dict[str, Any]) -> ItemPublicResponse:
        has_image = bool(row.get("image_key") or row.get("blurred_image_key"))
        item_id = str(row["id"])
        return ItemPublicResponse.model_validate(
            {
                **row,
                "has_image": has_image,
                "image_url": f"/api/reports/{item_id}/image" if has_image else None,
                "agent_logs": row.get("agent_logs") or [],
            }
        )

    def check_connection(self) -> None:
        """Verify Postgres tables are reachable and responsive."""
        self._client.table(self.ITEMS_TABLE).select("id").limit(1).execute()

    def get_existing_item_ids(self, item_ids: list[str]) -> set[str]:
        if not item_ids:
            return set()
        res = (
            self._client.table(self.ITEMS_TABLE)
            .select("id")
            .in_("id", item_ids)
            .execute()
        )
        return {str(row["id"]) for row in (res.data or []) if "id" in row}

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

    def create_items_if_absent(self, items: list[ItemRecord]) -> list[ItemRecord]:
        if not items:
            return []
        payload = [self._serialize(item) for item in items]
        res = (
            self._client.table(self.ITEMS_TABLE)
            .upsert(payload, on_conflict="id", ignore_duplicates=True)
            .execute()
        )
        created_ids = {str(row["id"]) for row in (res.data or []) if "id" in row}
        return [item.model_copy(deep=True) for item in items if item.id in created_ids]

    def get_item(self, item_id: str) -> ItemRecord | None:
        res = self._client.table(self.ITEMS_TABLE).select("*").eq("id", item_id).limit(1).execute()
        if not res.data:
            return None
        return ItemRecord.model_validate(res.data[0])

    def get_public_item_with_token_hash(
        self, item_id: str
    ) -> tuple[ItemPublicResponse, str] | None:
        res = (
            self._client.table(self.ITEMS_TABLE)
            .select(PUBLIC_DETAIL_COLUMNS)
            .eq("id", item_id)
            .limit(1)
            .execute()
        )
        if not res.data:
            return None
        row = res.data[0]
        return self._row_to_public_item(row), str(row.get("token_hash", ""))

    def get_public_items_by_ids(self, item_ids: list[str]) -> dict[str, ItemPublicResponse]:
        unique_ids = list(dict.fromkeys(item_ids))
        if not unique_ids:
            return {}
        res = (
            self._client.table(self.ITEMS_TABLE)
            .select(PUBLIC_SUMMARY_COLUMNS)
            .in_("id", unique_ids)
            .execute()
        )
        out: dict[str, ItemPublicResponse] = {}
        for row in res.data or []:
            pub = self._row_to_public_item(row)
            out[pub.id] = pub
        return out

    def get_item_image_meta(
        self, item_id: str
    ) -> tuple[str, bool, str | None, str | None] | None:
        res = (
            self._client.table(self.ITEMS_TABLE)
            .select(IMAGE_META_COLUMNS)
            .eq("id", item_id)
            .limit(1)
            .execute()
        )
        if not res.data:
            return None
        row = res.data[0]
        return (
            str(row.get("token_hash", "")),
            bool(row.get("is_sensitive_id", False)),
            row.get("image_key"),
            row.get("blurred_image_key"),
        )

    def update_item(self, item: ItemRecord) -> ItemRecord:
        self._client.table(self.ITEMS_TABLE).update(self._serialize(item)).eq(
            "id", item.id
        ).execute()
        return item.model_copy(deep=True)

    def delete_item_and_related(self, item_id: str) -> bool:
        exists_res = (
            self._client.table(self.ITEMS_TABLE).select("id").eq("id", item_id).limit(1).execute()
        )
        if not exists_res.data:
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

    def _build_list_query(
        self,
        *,
        columns: str,
        report_type: ReportType | None,
        category: ItemCategory | None,
        location: CampusLocation | None,
        since: datetime | None,
        status_exclude: set[ItemStatus] | None,
        page: int,
        page_size: int,
    ) -> Any:
        query = self._client.table(self.ITEMS_TABLE).select(columns, count="exact")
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
        return query.order("created_at", desc=True).range(start, end)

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
        res = self._build_list_query(
            columns="*",
            report_type=report_type,
            category=category,
            location=location,
            since=since,
            status_exclude=status_exclude,
            page=page,
            page_size=page_size,
        ).execute()
        items = [ItemRecord.model_validate(row) for row in (res.data or [])]
        total = int(res.count) if res.count is not None else len(items)
        return items, total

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
        cols = PUBLIC_WITH_LOGS_COLUMNS if include_logs else PUBLIC_SUMMARY_COLUMNS
        res = self._build_list_query(
            columns=cols,
            report_type=report_type,
            category=category,
            location=location,
            since=since,
            status_exclude=status_exclude,
            page=page,
            page_size=page_size,
        ).execute()
        items = [self._row_to_public_item(row) for row in (res.data or [])]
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

    def list_matches_for_found_items(self, found_item_ids: list[str]) -> list[MatchRecord]:
        unique_ids = list(dict.fromkeys(found_item_ids))
        if not unique_ids:
            return []
        res = (
            self._client.table(self.MATCHES_TABLE)
            .select("id,lost_item_id,found_item_id,score,breakdown,explanation,created_at")
            .in_("found_item_id", unique_ids)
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
        open_query = self._client.table(self.ITEMS_TABLE).select("id", count="exact", head=True)
        for closed_status in (ItemStatus.RETURNED, ItemStatus.CLOSED, ItemStatus.EXPIRED):
            open_query = open_query.neq("status", closed_status.value)
        open_res = open_query.execute()
        returned_res = (
            self._client.table(self.ITEMS_TABLE)
            .select("id", count="exact", head=True)
            .eq("status", ItemStatus.RETURNED.value)
            .execute()
        )
        matches_res = (
            self._client.table(self.MATCHES_TABLE).select("id", count="exact", head=True).execute()
        )
        return {
            "open_reports": int(open_res.count or 0),
            "matches_made": int(matches_res.count or 0),
            "items_returned": int(returned_res.count or 0),
        }
