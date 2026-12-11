"""Phase 4 tests: API input/upload validation, headers, token auth, redaction, rate limits."""

from datetime import UTC, datetime, timedelta
from io import BytesIO

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from app.config import Settings
from app.main import create_app


def _make_png(color: tuple[int, int, int] = (20, 90, 160)) -> bytes:
    img = Image.new("RGB", (200, 140), color=color)
    draw = ImageDraw.Draw(img)
    draw.rectangle((30, 30, 150, 90), fill=(255, 255, 255))
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _client(rate_limit: int = 15, seed: bool = True) -> TestClient:
    settings = Settings(
        storage_backend="memory",
        gemini_api_key="",
        use_vertex_ai=False,
        seed_demo_data=seed,
        rate_limit_reports_per_min=rate_limit,
        rate_limit_claims_per_min=rate_limit,
    )
    return TestClient(create_app(settings))


def test_healthz_and_security_headers() -> None:
    """Health endpoint returns 200 with ai_mode and all required security headers."""
    with _client() as client:
        resp = client.get("/healthz")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ok"
        assert body["ai_mode"] == "fallback"
        assert resp.headers["Referrer-Policy"] == "no-referrer"
        assert resp.headers["X-Content-Type-Options"] == "nosniff"
        assert resp.headers["X-Frame-Options"] == "DENY"
        assert "default-src 'self'" in resp.headers["Content-Security-Policy"]
        assert "https://fonts.googleapis.com" in resp.headers["Content-Security-Policy"]
        assert "https://fonts.gstatic.com" in resp.headers["Content-Security-Policy"]
        assert "'unsafe-inline'" not in resp.headers["Content-Security-Policy"]

        # Simulate active Gemini client -> ai_mode reports "gemini" until a call fails
        client.app.state.container.gemini._client = object()  # type: ignore[union-attr]
        client.app.state.container.gemini.last_call_failed = False  # type: ignore[union-attr]
        assert client.get("/healthz").json()["ai_mode"] == "gemini"

        client.app.state.container.gemini.last_call_failed = True  # type: ignore[union-attr]
        assert client.get("/healthz").json()["ai_mode"] == "fallback"


def test_upload_validation_bad_magic_bytes_oversize_and_found_requires_photo() -> None:
    """Found reports require a real JPEG/PNG/WebP under 5 MB checked by magic bytes."""
    past = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    base_data = {
        "report_type": "found",
        "category": "Keys",
        "description": "Silver house keys on a blue lanyard found near Main Gate.",
        "event_timestamp": past,
        "location": "Main Gate",
        "contact_name": "Alex",
        "contact_email": "alex@campus.edu",
    }

    with _client(seed=False) as client:
        # Missing photo for found report
        r1 = client.post("/api/reports", data=base_data)
        assert r1.status_code == 400

        # Fake .jpg extension with text bytes
        r2 = client.post(
            "/api/reports",
            data=base_data,
            files={"photo": ("fake.jpg", b"<html>not-an-image</html>", "image/jpeg")},
        )
        assert r2.status_code == 400

        # Oversize > 5 MB
        big_payload = b"\xff\xd8\xff\xe0" + (b"a" * (5 * 1024 * 1024 + 100))
        r3 = client.post(
            "/api/reports",
            data=base_data,
            files={"photo": ("big.jpg", big_payload, "image/jpeg")},
        )
        assert r3.status_code == 413


def test_api_token_header_required_and_private_fields_redacted() -> None:
    """JSON APIs require X-Report-Token header (query strings rejected) and redact secrets."""
    past = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
    with _client(seed=False) as client:
        create_resp = client.post(
            "/api/reports",
            data={
                "report_type": "found",
                "category": "ID Card",
                "description": "University student ID card found near Library entrance.",
                "event_timestamp": past,
                "location": "Library",
                "contact_name": "Helper",
                "contact_email": "helper-secret@campus.edu",
                "private_notes": "Roll number 24CS099",
            },
            files={"photo": ("id.png", _make_png(), "image/png")},
        )
        assert create_resp.status_code == 201
        created = create_resp.json()
        item_id = created["item"]["id"]
        token = created["management_token"]

        # Public list & detail redact email, token_hash, private_notes, private_details
        pub_detail = client.get(f"/api/reports/{item_id}").json()
        assert "contact_email" not in pub_detail
        assert "token_hash" not in pub_detail
        assert "private_details" not in pub_detail
        assert "private_notes" not in pub_detail
        assert pub_detail["is_sensitive_id"] is True

        # Query-string token must NOT authorize JSON API routes
        qs_attempt = client.get(f"/api/reports/{item_id}/notifications?token={token}")
        assert qs_attempt.status_code == 403

        # Wrong header rejected
        bad_hdr = client.get(
            f"/api/reports/{item_id}/notifications",
            headers={"X-Report-Token": "wrong-token"},
        )
        assert bad_hdr.status_code == 403

        # Valid X-Report-Token header authorized
        ok_hdr = client.get(
            f"/api/reports/{item_id}/notifications",
            headers={"X-Report-Token": token},
        )
        assert ok_hdr.status_code == 200

        # Public image is blurred, owner image is unblurred original
        pub_img = client.get(f"/api/reports/{item_id}/image")
        own_img = client.get(
            f"/api/reports/{item_id}/image",
            headers={"X-Report-Token": token},
        )
        assert pub_img.status_code == 200
        assert own_img.status_code == 200
        assert pub_img.content != own_img.content


def test_rate_limiting_enforced_on_report_creation() -> None:
    """Submitting beyond per-minute rate limit returns HTTP 429."""
    past = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    payload = {
        "report_type": "lost",
        "category": "Keys",
        "description": "Lost brass locker key near Computer Lab.",
        "event_timestamp": past,
        "location": "Computer Lab",
        "contact_name": "Sam",
        "contact_email": "sam@campus.edu",
    }
    with _client(rate_limit=2, seed=False) as client:
        assert client.post("/api/reports", data=payload).status_code == 201
        assert client.post("/api/reports", data=payload).status_code == 201
        r3 = client.post("/api/reports", data=payload)
        assert r3.status_code == 429


def test_future_event_timestamp_returns_422_json() -> None:
    """POST /api/reports with a future event_timestamp returns clean 422 JSON, not 500."""
    future = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
    with _client(seed=False) as client:
        resp = client.post(
            "/api/reports",
            data={
                "report_type": "lost",
                "category": "Keys",
                "description": "Silver keys with a red tag lost near Main Gate.",
                "event_timestamp": future,
                "location": "Main Gate",
                "contact_name": "Alex",
                "contact_email": "alex@campus.edu",
            },
        )
        assert resp.status_code == 422
        body = resp.json()
        assert "detail" in body
        assert any("future" in str(err).lower() for err in body["detail"])
