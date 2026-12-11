"""Tests for region config, lazy imports, bulk seeding, DB query optimization, caching, and gzip."""

import json
import subprocess
import sys
import tomllib
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from app.agents.orchestrator import AgentOrchestrator
from app.config import Settings
from app.main import create_app
from app.repositories.supabase_repo import SupabaseDataRepository
from app.repositories.supabase_storage import SupabaseImageStorage
from app.services.gemini_client import GeminiService
from app.services.seed_service import seed_demo_data_if_empty
from tests.test_supabase_storage import FakeSupabaseClient, _FakeTableQuery

ROOT_DIR = Path(__file__).resolve().parent.parent


def _png_bytes() -> bytes:
    img = Image.new("RGB", (120, 90), color=(30, 80, 140))
    draw = ImageDraw.Draw(img)
    draw.rectangle((20, 20, 90, 65), fill=(255, 255, 255))
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_vercel_json_and_pyproject_static_cdn_config() -> None:
    """vercel.json pins hnd1 and static CDN headers; pyproject enables static CDN promotion."""
    vercel_cfg = json.loads((ROOT_DIR / "vercel.json").read_text(encoding="utf-8"))
    assert vercel_cfg["regions"] == ["hnd1"]

    static_headers = [
        h for h in vercel_cfg.get("headers", []) if h.get("source") == "/static/(.*)"
    ]
    assert len(static_headers) == 1
    kv = {entry["key"]: entry["value"] for entry in static_headers[0]["headers"]}
    assert kv["Cache-Control"] == "public, max-age=31536000, immutable"

    pyproject = tomllib.loads((ROOT_DIR / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["tool"]["vercel"]["fastapi"]["static"]["cdn"] is True


def test_lazy_imports_defer_heavy_libraries() -> None:
    """Importing app.main must not eagerly import google-genai, Pillow, supabase, or GCP SDKs."""
    code = (
        "import sys, app.main; "
        "loaded = [m for m in ('google.genai', 'PIL', 'supabase', "
        "'google.cloud.firestore', 'google.cloud.storage') if m in sys.modules]; "
        "print(','.join(loaded))"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(ROOT_DIR),
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout.strip() == ""


def test_public_vs_private_cache_headers_and_page_optimizations() -> None:
    """Public pages/static/blurred images cache properly; token/owner/healthz/POST never cache."""
    settings = Settings(storage_backend="memory", seed_demo_data=True)
    with TestClient(create_app(settings)) as client:
        # Public HTML pages
        for path in ("/", "/browse", "/reports/seed-002"):
            resp = client.get(path)
            assert resp.status_code == 200
            assert (
                resp.headers["Cache-Control"]
                == "public, s-maxage=15, stale-while-revalidate=120"
            )

        # Font preconnect + weights + versioned static assets + deferred script
        home_html = client.get("/").text
        assert '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>' in home_html
        assert "display=swap" in home_html
        assert "/static/styles.css?v=" in home_html
        assert "/static/app.js?v=" in home_html
        assert " defer></script>" in home_html

        # Static assets
        for static_path in ("/static/styles.css", "/static/app.js"):
            resp = client.get(static_path)
            assert resp.status_code == 200
            assert resp.headers["Cache-Control"] == "public, max-age=31536000, immutable"

        # /healthz must never be cached
        health = client.get("/healthz")
        assert health.status_code == 200
        assert health.headers["Cache-Control"] == "private, no-store"

        # Tokenized report detail (even with bogus token) must never be cached
        bogus_tok_page = client.get("/reports/seed-002?token=not-valid")
        assert bogus_tok_page.status_code == 200
        assert bogus_tok_page.headers["Cache-Control"] == "private, no-store"

        # Public report list & matches API are cacheable
        assert (
            client.get("/api/reports").headers["Cache-Control"]
            == "public, s-maxage=15, stale-while-revalidate=120"
        )
        assert (
            client.get("/api/reports/seed-002/matches").headers["Cache-Control"]
            == "public, s-maxage=15, stale-while-revalidate=120"
        )

        # Create an ID Card report with photo (so blurred & original differ)
        past = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
        created = client.post(
            "/api/reports",
            data={
                "report_type": "found",
                "category": "ID Card",
                "description": "University student ID card found near Library entrance.",
                "event_timestamp": past,
                "location": "Library",
                "contact_name": "Finder",
                "contact_email": "finder@campus.edu",
                "private_notes": "Department CSE, Year 2024",
            },
            files={"photo": ("id.png", _png_bytes(), "image/png")},
        )
        assert created.status_code == 201
        assert created.headers["Cache-Control"] == "private, no-store"
        item_id = created.json()["item"]["id"]
        token = created.json()["management_token"]

        # Owner HTML pages (detail with token, notifications, pickup) are never cached
        assert (
            client.get(f"/reports/{item_id}?token={token}").headers["Cache-Control"]
            == "private, no-store"
        )
        assert (
            client.get(f"/reports/{item_id}/notifications?token={token}").headers["Cache-Control"]
            == "private, no-store"
        )
        assert (
            client.get(f"/reports/{item_id}/pickup?token={token}").headers["Cache-Control"]
            == "private, no-store"
        )

        # Owner API responses are never cached
        api_pub = client.get(f"/api/reports/{item_id}")
        assert api_pub.status_code == 200
        assert api_pub.headers["Cache-Control"] == "private, no-store"

        api_owner = client.get(
            f"/api/reports/{item_id}",
            headers={"X-Report-Token": token},
        )
        assert api_owner.status_code == 200
        assert api_owner.headers["Cache-Control"] == "private, no-store"

        api_notes = client.get(
            f"/api/reports/{item_id}/notifications",
            headers={"X-Report-Token": token},
        )
        assert api_notes.status_code == 200
        assert api_notes.headers["Cache-Control"] == "private, no-store"

        # Public blurred thumbnail is cacheable; owner original is private, no-store
        pub_img = client.get(f"/api/reports/{item_id}/image")
        assert pub_img.status_code == 200
        assert pub_img.headers["Cache-Control"] == "public, max-age=3600"
        assert "X-Report-Token" in pub_img.headers.get("Vary", "")

        owner_img = client.get(
            f"/api/reports/{item_id}/image",
            headers={"X-Report-Token": token},
        )
        assert owner_img.status_code == 200
        assert owner_img.headers["Cache-Control"] == "private, no-store"
        assert pub_img.content != owner_img.content

        # Create a matching lost report to test claim & verification pages/APIs cache headers
        lost_created = client.post(
            "/api/reports",
            data={
                "report_type": "lost",
                "category": "ID Card",
                "description": "University student ID card lost near Library entrance.",
                "event_timestamp": (datetime.now(UTC) - timedelta(hours=2)).isoformat(),
                "location": "Library",
                "contact_name": "Owner",
                "contact_email": "owner@campus.edu",
            },
        )
        assert lost_created.status_code == 201
        lost_id = lost_created.json()["item"]["id"]
        lost_token = lost_created.json()["management_token"]
        matches = client.get(f"/api/reports/{lost_id}/matches").json()
        assert len(matches) >= 1
        match_id = matches[0]["id"]

        claim_html = client.get(f"/claims/{match_id}?token={lost_token}")
        assert claim_html.status_code == 200
        assert claim_html.headers["Cache-Control"] == "private, no-store"

        claim_api = client.post(
            f"/api/matches/{match_id}/claim",
            headers={"X-Report-Token": lost_token},
        )
        assert claim_api.status_code == 200
        assert claim_api.headers["Cache-Control"] == "private, no-store"
        claim_id = claim_api.json()["id"]

        get_claim_api = client.get(
            f"/api/claims/{claim_id}",
            headers={"X-Report-Token": lost_token},
        )
        assert get_claim_api.status_code == 200
        assert get_claim_api.headers["Cache-Control"] == "private, no-store"

        verify_html = client.post(
            f"/claims/{claim_id}/verify",
            data={
                "token": lost_token,
                "answer_1": "CSE",
                "answer_2": "2024",
                "answer_3": "student card",
            },
        )
        assert verify_html.status_code == 200
        assert verify_html.headers["Cache-Control"] == "private, no-store"

        # Status update & delete never cache
        status_resp = client.post(
            f"/api/reports/{item_id}/status",
            json={"target_status": "closed"},
            headers={"X-Report-Token": token},
        )
        assert status_resp.status_code == 200
        assert status_resp.headers["Cache-Control"] == "private, no-store"

        del_resp = client.delete(
            f"/api/reports/{item_id}",
            headers={"X-Report-Token": token},
        )
        assert del_resp.status_code == 200
        assert del_resp.headers["Cache-Control"] == "private, no-store"


def test_gzip_compression_for_html_css_js_json() -> None:
    """GZipMiddleware compresses HTML, CSS, JS, and JSON responses >= 500 bytes."""
    settings = Settings(storage_backend="memory", seed_demo_data=True)
    with TestClient(create_app(settings)) as client:
        for path in ("/", "/browse", "/static/styles.css", "/static/app.js", "/api/reports"):
            resp = client.get(path, headers={"Accept-Encoding": "gzip"})
            assert resp.status_code == 200
            assert resp.headers.get("content-encoding") == "gzip"


def test_in_process_ttl_cache_and_invalidation_on_write(monkeypatch: Any) -> None:
    """Home and browse cache hits skip repo calls and clear on create/update/delete."""
    settings = Settings(storage_backend="memory", seed_demo_data=True)
    with TestClient(create_app(settings)) as client:
        repo = client.app.state.container.repo  # type: ignore[union-attr]
        stats_calls = 0
        list_calls = 0
        orig_stats = repo.get_stats
        orig_list = repo.list_public_items

        def counted_stats() -> dict[str, int]:
            nonlocal stats_calls
            stats_calls += 1
            return orig_stats()

        def counted_list(*args: Any, **kwargs: Any) -> Any:
            nonlocal list_calls
            list_calls += 1
            return orig_list(*args, **kwargs)

        monkeypatch.setattr(repo, "get_stats", counted_stats)
        monkeypatch.setattr(repo, "list_public_items", counted_list)

        # First call populates cache; second hits cache without repo queries
        assert client.get("/").status_code == 200
        assert client.get("/").status_code == 200
        assert stats_calls == 1
        assert list_calls == 1

        assert client.get("/browse").status_code == 200
        assert client.get("/browse").status_code == 200
        assert list_calls == 2

        # Creating a report invalidates the cache
        past = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
        created = client.post(
            "/api/reports",
            data={
                "report_type": "found",
                "category": "Keys",
                "description": "Silver keyring with green fob found near Library steps.",
                "event_timestamp": past,
                "location": "Library",
                "contact_name": "Tester",
                "contact_email": "tester@campus.edu",
            },
            files={"photo": ("keys.png", _png_bytes(), "image/png")},
        )
        assert created.status_code == 201
        item_id = created.json()["item"]["id"]
        token = created.json()["management_token"]

        browse_after_create = client.get("/browse")
        assert item_id in browse_after_create.text
        assert list_calls == 3

        # Deleting the report invalidates the cache again
        assert (
            client.delete(
                f"/api/reports/{item_id}",
                headers={"X-Report-Token": token},
            ).status_code
            == 200
        )
        browse_after_delete = client.get("/browse")
        assert item_id not in browse_after_delete.text
        assert list_calls == 4


class _SpySupabaseClient(FakeSupabaseClient):
    """FakeSupabaseClient recording executed operations and selected columns."""

    def __init__(self) -> None:
        super().__init__()
        self.queries: list[dict[str, Any]] = []

    def table(self, name: str) -> _FakeTableQuery:
        outer = self

        class _SpyQuery(_FakeTableQuery):
            def __init__(self) -> None:
                super().__init__(outer.tables, name)
                self._columns: tuple[str, ...] = ()

            def select(
                self,
                *columns: str,
                count: str | None = None,
                head: bool | None = None,
            ) -> "_FakeTableQuery":
                self._columns = columns
                return super().select(*columns, count=count, head=head)

            def execute(self) -> Any:
                outer.queries.append(
                    {
                        "table": self._table_name,
                        "op": self._op,
                        "columns": self._columns,
                        "head": self._head,
                        "count": self._count_mode,
                        "payload_is_list": isinstance(self._payload, list),
                        "payload_len": len(self._payload) if isinstance(self._payload, list) else 1,
                    }
                )
                return super().execute()

        return _SpyQuery()


def test_supabase_bulk_seeding_single_check_and_single_upsert(monkeypatch: Any) -> None:
    """Seeding uses 1 ID check query + 1 bulk upsert on empty DB, and 1 query when seeded."""
    spy_client = _SpySupabaseClient()
    repo = SupabaseDataRepository(spy_client)
    storage = SupabaseImageStorage(spy_client, bucket_name="item-images")
    settings = Settings(storage_backend="supabase", seed_demo_data=True)
    orchestrator = AgentOrchestrator(
        repo=repo,
        image_storage=storage,
        gemini=GeminiService(settings),
        settings=settings,
    )

    seeded = seed_demo_data_if_empty(repo, orchestrator)
    assert seeded == 10

    # Verify bulk upsert was used once for all 10 items (no per-item seed checks)
    item_upserts = [
        q for q in spy_client.queries if q["table"] == "items" and q["op"] == "upsert"
    ]
    assert len(item_upserts) == 1
    assert item_upserts[0]["payload_is_list"] is True
    assert item_upserts[0]["payload_len"] == 10

    # Second seeding (or startup on warm DB) performs exactly 1 lightweight ID-check query
    spy_client.queries.clear()
    assert seed_demo_data_if_empty(repo, orchestrator) == 0
    assert len(spy_client.queries) == 1
    assert spy_client.queries[0]["table"] == "items"
    assert spy_client.queries[0]["op"] == "select"
    assert spy_client.queries[0]["columns"] == ("id",)

    # App startup with seed_demo_data=True skips redundant check_connection()
    monkeypatch.setattr(
        "app.repositories.create_supabase_client",
        lambda url, key: spy_client,
    )
    spy_client.queries.clear()
    startup_settings = Settings(
        deploy_target="vercel",
        storage_backend="supabase",
        supabase_url="https://example.supabase.co",
        supabase_service_role_key="dummy-key",
        seed_demo_data=True,
    )
    with TestClient(create_app(startup_settings)) as client:
        assert client.get("/healthz").status_code == 200
        assert len(spy_client.queries) == 1


def test_supabase_no_n_plus_one_and_column_projection(monkeypatch: Any) -> None:
    """Home, browse, and report pages project only needed columns and avoid N+1 queries."""
    spy_client = _SpySupabaseClient()
    monkeypatch.setattr(
        "app.repositories.create_supabase_client",
        lambda url, key: spy_client,
    )
    settings = Settings(
        deploy_target="vercel",
        storage_backend="supabase",
        supabase_url="https://example.supabase.co",
        supabase_service_role_key="dummy-key",
        seed_demo_data=True,
    )
    with TestClient(create_app(settings)) as client:
        # Home page: 3 count head queries + 1 public list + 1 batch match query = 5 queries
        spy_client.queries.clear()
        assert client.get("/").status_code == 200
        assert len(spy_client.queries) == 5
        head_queries = [q for q in spy_client.queries if q["head"]]
        assert len(head_queries) == 3
        for q in spy_client.queries:
            cols = ",".join(q["columns"])
            assert "embedding" not in cols
            assert "private_details" not in cols
            assert "contact_email" not in cols

        # Browse page: 1 query, no embedding/agent_logs/private fields
        spy_client.queries.clear()
        assert client.get("/browse").status_code == 200
        assert len(spy_client.queries) == 1
        browse_cols = ",".join(spy_client.queries[0]["columns"])
        assert "embedding" not in browse_cols
        assert "agent_logs" not in browse_cols
        assert "token_hash" not in browse_cols

        # Report detail page with match: 1 item + 1 matches + 1 batch counterparts = 3 queries
        spy_client.queries.clear()
        assert client.get("/reports/seed-002").status_code == 200
        assert len(spy_client.queries) == 3
        for q in spy_client.queries:
            cols = ",".join(q["columns"])
            assert "embedding" not in cols
            assert "private_details" not in cols
