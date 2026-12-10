"""Tests for Vercel readiness: DEPLOY_TARGET, MAX_UPLOAD_MB, WIF/JSON auth, and DELETE."""

import base64
import json
from datetime import UTC, datetime, timedelta
from io import BytesIO
from unittest.mock import MagicMock

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from PIL import Image

from app.agents.orchestrator import AgentOrchestrator
from app.config import Settings
from app.main import create_app
from app.repositories import InMemoryDataRepository, InMemoryImageStorage
from app.services.gcp_auth import (
    VercelOIDCTokenSupplier,
    build_gcp_credentials,
    reset_request_oidc_token,
    set_request_oidc_token,
)
from app.services.gemini_client import GeminiService
from app.services.seed_service import seed_demo_data_if_empty


def _generate_dummy_sa_b64() -> str:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    payload = {
        "type": "service_account",
        "project_id": "test-project",
        "private_key_id": "test-key-id",
        "private_key": pem,
        "client_email": "lost-found-vercel@test-project.iam.gserviceaccount.com",
        "client_id": "123456789",
        "token_uri": "https://oauth2.googleapis.com/token",
    }
    return base64.b64encode(json.dumps(payload).encode("utf-8")).decode("utf-8")


def _png_bytes() -> bytes:
    img = Image.new("RGB", (80, 80), color=(10, 120, 200))
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_vercel_settings_and_healthz_deploy_target() -> None:
    """DEPLOY_TARGET and MAX_UPLOAD_MB configure /healthz and upload limit."""
    settings = Settings(
        deploy_target="vercel",
        max_upload_mb=4,
        storage_backend="memory",
        seed_demo_data=False,
    )
    assert settings.max_upload_bytes == 4 * 1024 * 1024

    with TestClient(create_app(settings)) as client:
        health = client.get("/healthz").json()
        assert health["deploy_target"] == "vercel"
        assert health["ai_mode"] == "fallback"

        # 4.2 MB exceeds MAX_UPLOAD_MB=4
        past = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
        oversize = b"\xff\xd8\xff\xe0" + (b"x" * (4 * 1024 * 1024 + 200000))
        res = client.post(
            "/api/reports",
            data={
                "report_type": "found",
                "category": "Keys",
                "description": "Silver keys found outside Library desk.",
                "event_timestamp": past,
                "location": "Library",
                "contact_name": "Tester",
                "contact_email": "tester@campus.edu",
            },
            files={"photo": ("keys.jpg", oversize, "image/jpeg")},
        )
        assert res.status_code == 413
        assert "4 MB" in res.json()["detail"]


def test_gcp_auth_supports_vercel_oidc_wif_and_in_memory_json() -> None:
    """build_gcp_credentials resolves WIF OIDC and base64 service account JSON in memory."""
    wif_settings = Settings(
        gcp_wif_audience=(
            "//iam.googleapis.com/projects/123/locations/global/"
            "workloadIdentityPools/vercel-pool/providers/vercel-provider"
        ),
        gcp_service_account_email="lost-found-vercel@test-project.iam.gserviceaccount.com",
    )
    creds, source = build_gcp_credentials(wif_settings)
    assert source == "vercel_oidc_wif"
    assert creds is not None

    supplier = VercelOIDCTokenSupplier()
    ctx = set_request_oidc_token("header.jwt.token")
    try:
        assert supplier.get_subject_token(None, None) == "header.jwt.token"
    finally:
        reset_request_oidc_token(ctx)

    sa_settings = Settings(google_service_account_json=_generate_dummy_sa_b64())
    sa_creds, sa_source = build_gcp_credentials(sa_settings)
    assert sa_source == "service_account_json_env"
    assert sa_creds is not None

    default_creds, default_source = build_gcp_credentials(Settings())
    assert default_source == "default_adc"
    assert default_creds is None


def test_delete_report_requires_owner_token_and_cleans_up() -> None:
    """DELETE /api/reports/{item_id} requires X-Report-Token and deletes item + image."""
    settings = Settings(storage_backend="memory", seed_demo_data=False)
    past = (datetime.now(UTC) - timedelta(hours=1)).isoformat()

    with TestClient(create_app(settings)) as client:
        created = client.post(
            "/api/reports",
            data={
                "report_type": "found",
                "category": "Bottles",
                "description": "Green insulated bottle found near Admin Block.",
                "event_timestamp": past,
                "location": "Admin Block",
                "contact_name": "Smoke",
                "contact_email": "smoke@campus.edu",
            },
            files={"photo": ("bottle.png", _png_bytes(), "image/png")},
        ).json()
        item_id = created["item"]["id"]
        token = created["management_token"]

        assert client.delete(f"/api/reports/{item_id}").status_code == 403
        assert (
            client.delete(
                f"/api/reports/{item_id}",
                headers={"X-Report-Token": token},
            ).status_code
            == 200
        )
        assert client.get(f"/api/reports/{item_id}").status_code == 404
        assert client.get(f"/api/reports/{item_id}/image").status_code == 404


def test_client_js_includes_resize_and_form_exposes_max_mb() -> None:
    """Client JS implements 1600px/0.85 resizing and form exposes data-max-upload-mb."""
    settings = Settings(deploy_target="vercel", max_upload_mb=4, seed_demo_data=False)
    with TestClient(create_app(settings)) as client:
        form_html = client.get("/report/found").text
        assert 'data-max-upload-mb="4"' in form_html
        assert "up to 4 MB" in form_html

        js = client.get("/static/app.js").text
        assert "resizeImageForUpload(file, 1600, 0.85)" in js


def test_seed_uses_fixed_ids_zero_gemini_calls_and_is_idempotent() -> None:
    """Seeding creates seed-001..seed-010 without calling Gemini and skips duplicates."""
    settings = Settings()
    repo = InMemoryDataRepository()
    storage = InMemoryImageStorage()
    mock_gemini = MagicMock(spec=GeminiService)
    mock_gemini.extract_item_attributes.side_effect = AssertionError(
        "Gemini must not be called at startup"
    )
    mock_gemini.compute_embedding.side_effect = AssertionError(
        "Gemini embedding must not be called at startup"
    )
    orchestrator = AgentOrchestrator(
        repo=repo,
        image_storage=storage,
        gemini=mock_gemini,
        settings=settings,
    )

    seeded = seed_demo_data_if_empty(repo, orchestrator)
    assert seeded == 10
    assert repo.get_item("seed-001") is not None
    assert repo.get_item("seed-010") is not None
    assert repo.get_stats()["matches_made"] >= 2
    assert mock_gemini.extract_item_attributes.call_count == 0
    assert mock_gemini.compute_embedding.call_count == 0

    # Concurrent / repeat call creates 0 duplicates
    assert seed_demo_data_if_empty(repo, orchestrator) == 0
    assert repo.count_items() == 10


def test_invalid_or_missing_service_account_json_logs_clear_error_without_crashing(
    capsys: object,
) -> None:
    """Invalid or missing GOOGLE_SERVICE_ACCOUNT_JSON logs ERROR and keeps app alive."""
    bad_settings = Settings(
        deploy_target="vercel",
        storage_backend="gcp",
        google_cloud_project="test-proj",
        gcs_bucket_name="test-bucket",
        google_service_account_json="!!!not-valid-base64-or-json!!!",
        use_vertex_ai=True,
    )
    with TestClient(create_app(bad_settings)) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/healthz").json()["ai_mode"] == "fallback"
        assert client.get("/").status_code == 200

    out1 = capsys.readouterr().out  # type: ignore[attr-defined]
    assert '"severity": "ERROR"' in out1
    assert "GOOGLE_SERVICE_ACCOUNT_JSON" in out1

    missing_settings = Settings(
        deploy_target="vercel",
        storage_backend="gcp",
        google_cloud_project="test-proj",
        gcs_bucket_name="test-bucket",
        google_service_account_json="",
        use_vertex_ai=True,
    )
    with TestClient(create_app(missing_settings)) as client:
        assert client.get("/healthz").status_code == 200

    out2 = capsys.readouterr().out  # type: ignore[attr-defined]
    assert '"severity": "ERROR"' in out2
    assert "GOOGLE_SERVICE_ACCOUNT_JSON" in out2
