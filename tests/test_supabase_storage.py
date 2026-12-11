"""Unit and integration tests for Supabase storage backend with a mocked Supabase client."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from storage3.exceptions import StorageApiError

from app.agents.orchestrator import AgentOrchestrator
from app.config import Settings
from app.main import create_app
from app.models import (
    CampusLocation,
    ClaimRecord,
    ExtractedPublicAttributes,
    ItemCategory,
    ItemRecord,
    ItemStatus,
    MatchRecord,
    MatchScoreBreakdown,
    NotificationRecord,
    NotificationType,
    ReportType,
    VerificationQuestion,
)
from app.repositories.supabase_repo import SupabaseDataRepository
from app.repositories.supabase_storage import SupabaseImageStorage
from app.services.gemini_client import GeminiService
from app.services.seed_service import seed_demo_data_if_empty


@dataclass
class _FakeResponse:
    data: list[dict[str, Any]] | None
    count: int | None = None


class _FakeTableQuery:
    """In-memory query builder mimicking PostgREST SyncRequestBuilder."""

    def __init__(self, store: dict[str, list[dict[str, Any]]], table_name: str) -> None:
        self._store = store
        self._table_name = table_name
        self._op = "select"
        self._payload: Any = None
        self._on_conflict = "id"
        self._ignore_duplicates = False
        self._count_mode: str | None = None
        self._head = False
        self._filters: list[Any] = []
        self._order_col: str | None = None
        self._order_desc = False
        self._range: tuple[int, int] | None = None
        self._limit: int | None = None

    def select(
        self,
        *columns: str,
        count: str | None = None,
        head: bool | None = None,
    ) -> "_FakeTableQuery":
        self._op = "select"
        self._count_mode = count
        self._head = bool(head)
        return self

    def insert(self, json: dict[str, Any]) -> "_FakeTableQuery":
        self._op = "insert"
        self._payload = dict(json)
        return self

    def upsert(
        self,
        json: dict[str, Any] | list[dict[str, Any]],
        *,
        on_conflict: str = "id",
        ignore_duplicates: bool = False,
    ) -> "_FakeTableQuery":
        self._op = "upsert"
        if isinstance(json, list):
            self._payload = [dict(row) for row in json]
        else:
            self._payload = dict(json)
        self._on_conflict = on_conflict
        self._ignore_duplicates = ignore_duplicates
        return self

    def update(self, json: dict[str, Any]) -> "_FakeTableQuery":
        self._op = "update"
        self._payload = dict(json)
        return self

    def delete(self) -> "_FakeTableQuery":
        self._op = "delete"
        return self

    def eq(self, col: str, val: Any) -> "_FakeTableQuery":
        self._filters.append(lambda row: row.get(col) == val)
        return self

    def neq(self, col: str, val: Any) -> "_FakeTableQuery":
        self._filters.append(lambda row: row.get(col) != val)
        return self

    def gte(self, col: str, val: Any) -> "_FakeTableQuery":
        self._filters.append(lambda row: str(row.get(col, "")) >= str(val))
        return self

    def in_(self, col: str, values: Iterable[Any]) -> "_FakeTableQuery":
        allowed = set(values)
        self._filters.append(lambda row: row.get(col) in allowed)
        return self

    def or_(self, expr: str) -> "_FakeTableQuery":
        parts = [p.strip() for p in expr.split(",") if p.strip()]
        predicates: list[tuple[str, str]] = []
        for part in parts:
            col, _, val = part.partition(".eq.")
            predicates.append((col, val))
        self._filters.append(lambda row: any(str(row.get(c)) == v for c, v in predicates))
        return self

    def order(self, col: str, *, desc: bool = False) -> "_FakeTableQuery":
        self._order_col = col
        self._order_desc = desc
        return self

    def range(self, start: int, end: int) -> "_FakeTableQuery":
        self._range = (start, end)
        return self

    def limit(self, count: int) -> "_FakeTableQuery":
        self._limit = count
        return self

    def _matches(self, row: dict[str, Any]) -> bool:
        return all(fn(row) for fn in self._filters)

    def execute(self) -> _FakeResponse:
        rows = self._store.setdefault(self._table_name, [])

        if self._op == "insert":
            rows.append(dict(self._payload))
            return _FakeResponse(data=[dict(self._payload)])

        if self._op == "upsert":
            conflict_key = self._on_conflict
            payload_list = (
                self._payload if isinstance(self._payload, list) else [self._payload]
            )
            affected: list[dict[str, Any]] = []
            for item_payload in payload_list:
                conflict_val = item_payload.get(conflict_key)
                found_idx: int | None = None
                for idx, existing in enumerate(rows):
                    if existing.get(conflict_key) == conflict_val:
                        found_idx = idx
                        break
                if found_idx is not None:
                    if self._ignore_duplicates:
                        continue
                    rows[found_idx] = dict(item_payload)
                    affected.append(dict(item_payload))
                else:
                    rows.append(dict(item_payload))
                    affected.append(dict(item_payload))
            return _FakeResponse(data=affected)

        if self._op == "update":
            updated: list[dict[str, Any]] = []
            for row in rows:
                if self._matches(row):
                    row.update(self._payload)
                    updated.append(dict(row))
            return _FakeResponse(data=updated)

        if self._op == "delete":
            kept: list[dict[str, Any]] = []
            deleted: list[dict[str, Any]] = []
            for row in rows:
                if self._matches(row):
                    deleted.append(dict(row))
                else:
                    kept.append(row)
            self._store[self._table_name] = kept
            return _FakeResponse(data=deleted)

        # select
        matched = [dict(row) for row in rows if self._matches(row)]
        total = len(matched)
        if self._order_col:
            matched.sort(key=lambda r: r.get(self._order_col) or "", reverse=self._order_desc)
        if self._range is not None:
            start, end = self._range
            matched = matched[start : end + 1]
        if self._limit is not None:
            matched = matched[: self._limit]
        data = [] if self._head else matched
        return _FakeResponse(data=data, count=total if self._count_mode == "exact" else None)


class _FakeStorageBucket:
    """In-memory mock for Supabase Storage bucket."""

    def __init__(self, buckets: dict[str, dict[str, bytes]], name: str) -> None:
        self._buckets = buckets
        self._name = name

    def upload(
        self,
        *,
        path: str,
        file: bytes,
        file_options: dict[str, Any] | None = None,
    ) -> dict[str, str]:
        self._buckets.setdefault(self._name, {})[path] = bytes(file)
        return {"path": path}

    def download(self, path: str) -> bytes:
        bucket = self._buckets.get(self._name, {})
        if path not in bucket:
            raise StorageApiError("Object not found", "NotFound", 404)
        return bucket[path]

    def remove(self, paths: list[str]) -> list[dict[str, str]]:
        bucket = self._buckets.get(self._name, {})
        removed = []
        for p in paths:
            if p in bucket:
                del bucket[p]
                removed.append({"name": p})
        return removed


class _FakeStorageApi:
    def __init__(self, buckets: dict[str, dict[str, bytes]]) -> None:
        self._buckets = buckets

    def from_(self, bucket_name: str) -> _FakeStorageBucket:
        return _FakeStorageBucket(self._buckets, bucket_name)


class FakeSupabaseClient:
    """Mocked Supabase client supporting table queries and private storage buckets."""

    def __init__(self) -> None:
        self.tables: dict[str, list[dict[str, Any]]] = {
            "items": [],
            "matches": [],
            "claims": [],
            "notifications": [],
        }
        self.buckets: dict[str, dict[str, bytes]] = {"item-images": {}}
        self.storage = _FakeStorageApi(self.buckets)

    def table(self, name: str) -> _FakeTableQuery:
        return _FakeTableQuery(self.tables, name)


def _sample_item(
    item_id: str,
    *,
    report_type: ReportType = ReportType.LOST,
    category: ItemCategory = ItemCategory.WALLET_PURSE,
    location: CampusLocation = CampusLocation.LIBRARY,
    status: ItemStatus = ItemStatus.REPORTED,
    hours_ago: float = 1.0,
) -> ItemRecord:
    now = datetime.now(UTC)
    return ItemRecord(
        id=item_id,
        report_type=report_type,
        category=category,
        description=f"Sample {category.value} report {item_id} at {location.value}",
        event_timestamp=now - timedelta(hours=hours_ago),
        location=location,
        contact_name="Test User",
        contact_email="test@campus.edu",
        token_hash="hashed-token",
        status=status,
        public_attributes=ExtractedPublicAttributes(
            category=category,
            colours=["brown"],
            normalised_description="Sample brown wallet",
        ),
        created_at=now - timedelta(minutes=int(hours_ago * 10)),
        updated_at=now,
    )


def _id_card_png_bytes() -> bytes:
    img = Image.new("RGB", (240, 150), color=(220, 230, 245))
    draw = ImageDraw.Draw(img)
    draw.text((20, 60), "CAMPUS ID 12345", fill=(10, 20, 40))
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_supabase_repository_crud_filtering_and_cascade_delete() -> None:
    """SupabaseDataRepository supports full CRUD, filters, stats, and cascade delete."""
    client = FakeSupabaseClient()
    repo = SupabaseDataRepository(client)
    repo.check_connection()

    lost = _sample_item("rep-lost-1", report_type=ReportType.LOST, hours_ago=3)
    found = _sample_item(
        "rep-found-1",
        report_type=ReportType.FOUND,
        location=CampusLocation.CANTEEN,
        hours_ago=1,
    )
    returned = _sample_item(
        "rep-ret-1",
        report_type=ReportType.FOUND,
        category=ItemCategory.KEYS,
        status=ItemStatus.RETURNED,
        hours_ago=2,
    )
    repo.create_item(lost)
    repo.create_item(found)
    repo.create_item(returned)

    assert repo.count_items() == 3
    assert repo.get_item("rep-lost-1") is not None
    assert repo.get_item("missing") is None

    # Update item status
    updated = repo.update_item(lost.model_copy(update={"status": ItemStatus.MATCHED}))
    assert updated.status == ItemStatus.MATCHED
    assert repo.get_item("rep-lost-1").status == ItemStatus.MATCHED  # type: ignore[union-attr]

    # Filtering & pagination
    found_items, found_total = repo.list_items(report_type=ReportType.FOUND, page=1, page_size=1)
    assert found_total == 2
    assert len(found_items) == 1

    cands = repo.list_candidate_items(
        report_type=ReportType.FOUND,
        categories={ItemCategory.WALLET_PURSE, ItemCategory.KEYS},
    )
    assert [c.id for c in cands] == ["rep-found-1"]

    # Match dedup
    breakdown = MatchScoreBreakdown(
        embedding_similarity=0.9,
        attribute_overlap=0.8,
        time_proximity=0.9,
        location_proximity=0.8,
        total_score=0.86,
        distance_meters=120.0,
        time_diff_hours=2.0,
    )
    m1 = repo.create_match(
        MatchRecord(
            id="match-1",
            lost_item_id="rep-lost-1",
            found_item_id="rep-found-1",
            score=0.86,
            breakdown=breakdown,
            explanation="Matching leather wallet",
        )
    )
    m2 = repo.create_match(
        MatchRecord(
            id="match-2",
            lost_item_id="rep-lost-1",
            found_item_id="rep-found-1",
            score=0.91,
            breakdown=breakdown,
            explanation="Updated score",
        )
    )
    assert m2.id == m1.id
    assert len(repo.list_matches_for_item("rep-lost-1")) == 1

    # Claim CRUD
    claim = repo.create_claim(
        ClaimRecord(
            id="claim-1",
            match_id=m1.id,
            lost_item_id="rep-lost-1",
            found_item_id="rep-found-1",
            questions=[
                VerificationQuestion(index=1, question="What colour is the stitching?"),
                VerificationQuestion(index=2, question="What card is inside?"),
                VerificationQuestion(index=3, question="Any monogram?"),
            ],
        )
    )
    assert repo.get_claim("claim-1") is not None
    assert repo.get_claim_by_match(m1.id).id == claim.id  # type: ignore[union-attr]
    repo.update_claim(claim.model_copy(update={"attempts_used": 1}))
    assert repo.get_claim("claim-1").attempts_used == 1  # type: ignore[union-attr]

    # Notifications CRUD
    repo.create_notification(
        NotificationRecord(
            id="notif-1",
            item_id="rep-lost-1",
            notification_type=NotificationType.MATCH_FOUND,
            title="Match found",
            message="Score 91%",
            related_id=m1.id,
        )
    )
    assert len(repo.list_notifications_for_item("rep-lost-1")) == 1
    assert repo.mark_notifications_read("rep-lost-1") == 1
    assert repo.list_notifications_for_item("rep-lost-1")[0].read is True

    # Stats
    stats = repo.get_stats()
    assert stats == {"open_reports": 2, "matches_made": 1, "items_returned": 1}

    # Cascade delete
    assert repo.delete_item_and_related("rep-lost-1") is True
    assert repo.get_item("rep-lost-1") is None
    assert repo.get_match(m1.id) is None
    assert repo.get_claim("claim-1") is None
    assert repo.list_notifications_for_item("rep-lost-1") == []
    assert repo.delete_item_and_related("rep-lost-1") is False


def test_supabase_idempotent_seeding() -> None:
    """Seeding against SupabaseDataRepository inserts seed-001..seed-010 once without duplicates."""
    client = FakeSupabaseClient()
    repo = SupabaseDataRepository(client)
    storage = SupabaseImageStorage(client, bucket_name="item-images")
    settings = Settings(storage_backend="supabase", seed_demo_data=True)
    gemini = GeminiService(settings)
    orchestrator = AgentOrchestrator(
        repo=repo,
        image_storage=storage,
        gemini=gemini,
        settings=settings,
    )

    assert seed_demo_data_if_empty(repo, orchestrator) == 10
    assert repo.count_items() == 10
    assert repo.get_item("seed-001") is not None
    assert repo.get_item("seed-010") is not None

    # Second seeding call inserts 0 items and preserves counts
    matches_before = repo.get_stats()["matches_made"]
    assert seed_demo_data_if_empty(repo, orchestrator) == 0
    assert repo.count_items() == 10
    assert repo.get_stats()["matches_made"] == matches_before


def test_supabase_private_image_storage_and_access_control(monkeypatch: Any) -> None:
    """Private bucket stores blurred/original separately and serves strictly via backend."""
    fake_client = FakeSupabaseClient()
    monkeypatch.setattr(
        "app.repositories.create_supabase_client",
        lambda url, key: fake_client,
    )

    secret_key = "super-secret-supabase-service-role-key-do-not-leak"
    settings = Settings(
        deploy_target="vercel",
        storage_backend="supabase",
        supabase_url="https://example.supabase.co",
        supabase_service_role_key=secret_key,
        supabase_storage_bucket="item-images",
        seed_demo_data=False,
    )

    with TestClient(create_app(settings)) as client:
        health = client.get("/healthz")
        assert health.status_code == 200
        assert health.json()["storage_backend"] == "supabase"

        past = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
        created = client.post(
            "/api/reports",
            data={
                "report_type": "found",
                "category": "ID Card",
                "description": "University student ID card found near Library desk.",
                "event_timestamp": past,
                "location": "Library",
                "contact_name": "Finder",
                "contact_email": "finder@campus.edu",
            },
            files={"photo": ("id.png", _id_card_png_bytes(), "image/png")},
        )
        assert created.status_code == 201
        payload = created.json()
        item_id = payload["item"]["id"]
        token = payload["management_token"]

        # Both original and blurred stored inside private item-images bucket
        stored_keys = list(fake_client.buckets["item-images"].keys())
        assert f"items/{item_id}/original.png" in stored_keys
        assert f"items/{item_id}/blurred.png" in stored_keys

        # Public image request gets blurred bytes (not signed redirect, not original)
        pub_img = client.get(f"/api/reports/{item_id}/image", follow_redirects=False)
        assert pub_img.status_code == 200
        assert pub_img.headers["content-type"] == "image/png"
        assert (
            pub_img.content
            == fake_client.buckets["item-images"][f"items/{item_id}/blurred.png"]
        )
        assert (
            pub_img.content
            != fake_client.buckets["item-images"][f"items/{item_id}/original.png"]
        )

        # Owner-authenticated image request gets original bytes
        owner_img = client.get(
            f"/api/reports/{item_id}/image",
            headers={"X-Report-Token": token},
            follow_redirects=False,
        )
        assert owner_img.status_code == 200
        assert (
            owner_img.content
            == fake_client.buckets["item-images"][f"items/{item_id}/original.png"]
        )

        # Ensure service role key never appears in public pages or API responses
        assert secret_key not in client.get("/").text
        assert secret_key not in client.get(f"/api/reports/{item_id}").text

        # Delete removes DB row + both private bucket objects
        assert (
            client.delete(
                f"/api/reports/{item_id}",
                headers={"X-Report-Token": token},
            ).status_code
            == 200
        )
        assert fake_client.buckets["item-images"] == {}
        assert client.get(f"/api/reports/{item_id}/image").status_code == 404


def test_supabase_image_storage_missing_object_and_no_signed_url() -> None:
    """SupabaseImageStorage returns None for missing objects and never issues signed URLs."""
    fake_client = FakeSupabaseClient()
    storage = SupabaseImageStorage(fake_client, bucket_name="item-images")

    assert storage.get_bytes("items/missing/original.png") is None
    assert storage.get_signed_url("items/missing/original.png") is None
    storage.delete_bytes("items/missing/original.png")  # Should not raise


def test_supabase_unreachable_or_missing_config_falls_back_to_memory_and_logs_error(
    monkeypatch: Any,
    capsys: Any,
) -> None:
    """Missing config or paused/unreachable Supabase falls back to memory without leaking key."""
    secret_key = "sb_secret_never_log_this_value"

    # Case 1: Missing SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY
    missing_settings = Settings(
        deploy_target="vercel",
        storage_backend="supabase",
        supabase_url="",
        supabase_service_role_key="",
        seed_demo_data=True,
    )
    with TestClient(create_app(missing_settings)) as client:
        health = client.get("/healthz").json()
        assert health["status"] == "ok"
        assert health["storage_backend"] == "memory"

    out1 = capsys.readouterr().out
    assert '"severity": "ERROR"' in out1
    assert "SUPABASE_URL" in out1

    # Case 2: Supabase project paused / unreachable at connection check
    class _BrokenQuery:
        def select(self, *args: Any, **kwargs: Any) -> "_BrokenQuery":
            return self

        def limit(self, *args: Any, **kwargs: Any) -> "_BrokenQuery":
            return self

        def execute(self) -> Any:
            raise ConnectionError("Supabase project is paused or unreachable")

    class _BrokenClient:
        def table(self, name: str) -> _BrokenQuery:
            return _BrokenQuery()

    monkeypatch.setattr(
        "app.repositories.create_supabase_client",
        lambda url, key: _BrokenClient(),
    )
    paused_settings = Settings(
        deploy_target="vercel",
        storage_backend="supabase",
        supabase_url="https://paused.supabase.co",
        supabase_service_role_key=secret_key,
        seed_demo_data=True,
    )
    with TestClient(create_app(paused_settings)) as client:
        health = client.get("/healthz").json()
        assert health["status"] == "ok"
        assert health["storage_backend"] == "memory"
        assert client.get("/").status_code == 200

    out2 = capsys.readouterr().out
    assert '"severity": "ERROR"' in out2
    assert "Supabase" in out2
    assert secret_key not in out2


def test_supabase_schema_sql_has_tables_indexes_rls_and_private_bucket() -> None:
    """supabase/schema.sql defines required tables, indexes, strict RLS, and private bucket."""
    schema_path = Path(__file__).resolve().parent.parent / "supabase" / "schema.sql"
    sql = schema_path.read_text(encoding="utf-8")

    for table in ("items", "matches", "claims", "notifications"):
        assert f"CREATE TABLE IF NOT EXISTS {table}" in sql
        assert f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;" in sql

    assert "CREATE POLICY" not in sql.upper()
    for col in ("report_type", "category", "status", "created_at"):
        assert col in sql
    assert "'item-images'" in sql
    assert "FALSE" in sql
