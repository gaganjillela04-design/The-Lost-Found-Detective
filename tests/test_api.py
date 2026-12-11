"""Phase 6 tests: full API end-to-end flows, HTML claim flow, and mocked Gemini SDK calls."""

import logging
import time
from datetime import UTC, datetime, timedelta
from io import BytesIO
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from app.config import Settings
from app.main import create_app
from app.models import (
    CampusLocation,
    ExtractedPrivateDetails,
    ExtractedPublicAttributes,
    ItemCategory,
    ReportType,
    VerificationQuestion,
)
from app.services.gemini_client import GeminiService


def _make_webp_bytes() -> bytes:
    img = Image.new("RGB", (220, 160), color=(40, 100, 180))
    draw = ImageDraw.Draw(img)
    draw.rectangle((30, 30, 170, 110), fill=(250, 220, 120))
    buf = BytesIO()
    img.save(buf, format="WEBP")
    return buf.getvalue()


def test_full_api_e2e_report_match_claim_verify_pickup_return() -> None:
    """E2E API test: submit lost -> submit found -> auto match -> claim -> verify -> return."""
    settings = Settings(
        storage_backend="memory",
        gemini_api_key="",
        use_vertex_ai=False,
        seed_demo_data=False,
    )
    app = create_app(settings)
    t_lost = (datetime.now(UTC) - timedelta(hours=4)).isoformat()
    t_found = (datetime.now(UTC) - timedelta(hours=1)).isoformat()

    with TestClient(app) as client:
        # 1. Submit lost report
        r_lost = client.post(
            "/api/reports",
            data={
                "report_type": "lost",
                "category": "Bottles",
                "description": "Blue stainless steel HydroFlask bottle lost near Sports Ground.",
                "event_timestamp": t_lost,
                "location": "Sports Ground",
                "contact_name": "Riya",
                "contact_email": "riya@campus.edu",
            },
        )
        assert r_lost.status_code == 201
        lost_data = r_lost.json()
        lost_id = lost_data["item"]["id"]
        lost_token = lost_data["management_token"]

        # 2. Submit found report with WebP photo -> autonomous matching runs synchronously
        r_found = client.post(
            "/api/reports",
            data={
                "report_type": "found",
                "category": "Bottles",
                "description": "Blue stainless steel HydroFlask bottle found by Sports Ground.",
                "event_timestamp": t_found,
                "location": "Sports Ground",
                "contact_name": "Kabir",
                "contact_email": "kabir@campus.edu",
                "private_notes": "Name Riya under lid and sticker of mountain peak",
            },
            files={"photo": ("bottle.webp", _make_webp_bytes(), "image/webp")},
        )
        assert r_found.status_code == 201
        found_data = r_found.json()
        found_id = found_data["item"]["id"]
        found_token = found_data["management_token"]
        assert found_data["matches_found"] == 1

        # 3. Inspect matches and notifications for both parties
        matches = client.get(f"/api/reports/{lost_id}/matches").json()
        assert len(matches) == 1
        match_id = matches[0]["id"]
        assert matches[0]["found_item_id"] == found_id

        lost_notes = client.get(
            f"/api/reports/{lost_id}/notifications",
            headers={"X-Report-Token": lost_token},
        ).json()
        assert lost_notes["unread_count"] == 1

        # 4. Found-item owner cannot claim on behalf of lost-item owner
        r_forbidden = client.post(
            f"/api/matches/{match_id}/claim",
            headers={"X-Report-Token": found_token},
        )
        assert r_forbidden.status_code == 403

        # 5. Lost-item owner initiates claim & gets 3 non-leaking questions
        r_claim = client.post(
            f"/api/matches/{match_id}/claim",
            headers={"X-Report-Token": lost_token},
        )
        assert r_claim.status_code == 200
        claim = r_claim.json()
        claim_id = claim["id"]
        assert len(claim["questions"]) == 3
        for q in claim["questions"]:
            assert "riya" not in q["question"].lower()

        # 6. Lost-item owner submits answers -> verified + pickup plan arranged
        r_verify = client.post(
            f"/api/claims/{claim_id}/verify",
            headers={"X-Report-Token": lost_token},
            json={
                "answers": [
                    "Mountain peak sticker and name Riya under lid",
                    "Riya written inside cap",
                    "Small dent near base",
                ]
            },
        )
        assert r_verify.status_code == 200
        verified = r_verify.json()
        assert verified["status"] == "verified"
        assert verified["pickup_plan"] is not None
        assert verified["pickup_plan"]["pickup_code"].startswith("LFD-")

        # Found-item owner can also read the scheduled pickup plan
        r_found_claim = client.get(
            f"/api/claims/{claim_id}",
            headers={"X-Report-Token": found_token},
        )
        assert r_found_claim.status_code == 200
        assert r_found_claim.json()["pickup_plan"]["pickup_code"] == (
            verified["pickup_plan"]["pickup_code"]
        )

        # 7. Owner marks item returned -> both items returned; further transitions rejected (409)
        r_ret = client.post(
            f"/api/reports/{lost_id}/status",
            headers={"X-Report-Token": lost_token},
            json={"target_status": "returned"},
        )
        assert r_ret.status_code == 200
        assert r_ret.json()["status"] == "returned"

        r_found_detail = client.get(f"/api/reports/{found_id}").json()
        assert r_found_detail["status"] == "returned"

        r_invalid = client.post(
            f"/api/reports/{lost_id}/status",
            headers={"X-Report-Token": lost_token},
            json={"target_status": "closed"},
        )
        assert r_invalid.status_code == 409


def test_api_pagination_filters_and_verification_attempt_limit() -> None:
    """API list pagination/filtering and 3-attempt verification lock behave properly."""
    settings = Settings(
        storage_backend="memory",
        gemini_api_key="",
        use_vertex_ai=False,
        seed_demo_data=True,
    )
    app = create_app(settings)

    with TestClient(app) as client:
        page1 = client.get("/api/reports?report_type=found&page=1&page_size=3").json()
        assert len(page1["items"]) == 3
        assert page1["total"] >= 6

        filtered = client.get(
            "/api/reports?report_type=found&category=Wallet+%2F+Purse&location=Canteen"
        ).json()
        assert filtered["total"] == 1

        # Create a matching pair to test 3-attempt lock via API
        t_lost = (datetime.now(UTC) - timedelta(hours=3)).isoformat()
        t_found = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
        lost_res = client.post(
            "/api/reports",
            data={
                "report_type": "lost",
                "category": "Keys",
                "description": "Silver bike keys with black leather fob lost at Main Gate.",
                "event_timestamp": t_lost,
                "location": "Main Gate",
                "contact_name": "Kiran",
                "contact_email": "kiran@campus.edu",
            },
        ).json()
        lost_id = lost_res["item"]["id"]
        lost_token = lost_res["management_token"]

        client.post(
            "/api/reports",
            data={
                "report_type": "found",
                "category": "Keys",
                "description": "Silver bike keys with black leather fob found at Main Gate.",
                "event_timestamp": t_found,
                "location": "Main Gate",
                "contact_name": "Guard",
                "contact_email": "guard@campus.edu",
                "private_notes": "Stamped serial XZ884 and tiny brass whistle",
            },
            files={"photo": ("keys.webp", _make_webp_bytes(), "image/webp")},
        )

        matches = client.get(f"/api/reports/{lost_id}/matches").json()
        match_id = matches[0]["id"]
        claim_id = client.post(
            f"/api/matches/{match_id}/claim",
            headers={"X-Report-Token": lost_token},
        ).json()["id"]

        for idx in range(3):
            res = client.post(
                f"/api/claims/{claim_id}/verify",
                headers={"X-Report-Token": lost_token},
                json={"answers": [f"wrong {idx}", "nope", "unknown"]},
            )
            assert res.status_code == 200

        locked_claim = client.get(
            f"/api/claims/{claim_id}",
            headers={"X-Report-Token": lost_token},
        ).json()
        assert locked_claim["status"] == "locked_manual_review"
        assert locked_claim["attempts_remaining"] == 0

        fourth = client.post(
            f"/api/claims/{claim_id}/verify",
            headers={"X-Report-Token": lost_token},
            json={"answers": ["XZ884", "brass whistle", "black fob"]},
        )
        assert fourth.status_code == 409


def test_html_claim_and_pickup_pages_end_to_end() -> None:
    """HTML claim page renders 3 questions, accepts POST verify, and renders pickup page."""
    settings = Settings(
        storage_backend="memory",
        gemini_api_key="",
        use_vertex_ai=False,
        seed_demo_data=False,
    )
    app = create_app(settings)
    t_lost = (datetime.now(UTC) - timedelta(hours=3)).isoformat()
    t_found = (datetime.now(UTC) - timedelta(hours=1)).isoformat()

    with TestClient(app) as client:
        lost_res = client.post(
            "/api/reports",
            data={
                "report_type": "lost",
                "category": "Accessories",
                "description": "Black Casio digital watch lost near Library.",
                "event_timestamp": t_lost,
                "location": "Library",
                "contact_name": "Tara",
                "contact_email": "tara@campus.edu",
            },
        ).json()
        lost_id = lost_res["item"]["id"]
        lost_token = lost_res["management_token"]

        client.post(
            "/api/reports",
            data={
                "report_type": "found",
                "category": "Accessories",
                "description": "Black Casio digital watch found near Library.",
                "event_timestamp": t_found,
                "location": "Library",
                "contact_name": "Librarian",
                "contact_email": "lib@campus.edu",
                "private_notes": "Engraved initials T.M. on backplate",
            },
            files={"photo": ("watch.webp", _make_webp_bytes(), "image/webp")},
        )

        matches = client.get(f"/api/reports/{lost_id}/matches").json()
        match_id = matches[0]["id"]

        claim_page = client.get(f"/claims/{match_id}?token={lost_token}")
        assert claim_page.status_code == 200
        assert "Question 1:" in claim_page.text

        claim_id = client.post(
            f"/api/matches/{match_id}/claim",
            headers={"X-Report-Token": lost_token},
        ).json()["id"]

        verify_page = client.post(
            f"/claims/{claim_id}/verify",
            data={
                "token": lost_token,
                "answer_1": "Initials T.M. engraved",
                "answer_2": "T.M. on backplate",
                "answer_3": "Resin strap",
            },
        )
        assert verify_page.status_code == 200
        assert "Ownership Verified!" in verify_page.text

        pickup_page = client.get(f"/reports/{lost_id}/pickup?token={lost_token}")
        assert pickup_page.status_code == 200
        assert "LFD-" in pickup_page.text
        assert CampusLocation.LIBRARY.value in pickup_page.text


def test_gemini_service_uses_structured_schema_and_handles_transient_failure(
    caplog: object,
) -> None:
    """Mocked google-genai client verifies 768-dim embedding, structured schema, and WARNING log."""
    service = GeminiService(Settings(gemini_api_key="", use_vertex_ai=False))
    mock_client = MagicMock()

    # Simulate structured JSON response for extraction
    mock_resp = MagicMock()
    mock_resp.text = (
        '{"category":"Wallet / Purse","sub_type":"bifold","colours":["brown"],'
        '"brand":"Fossil","material":"leather","distinguishing_marks":["crease"],'
        '"visible_text":null,"normalised_description":"Brown leather Fossil bifold wallet",'
        '"contains_personal_id":false,"private_hidden_marks":[],"private_contents":["metro card"],'
        '"private_engraved_or_inner_text":"A.S.","private_verification_facts":["metro card"]}'
    )
    mock_client.models.generate_content.return_value = mock_resp

    emb_item = MagicMock()
    emb_item.values = [0.5, 0.5, 0.5, 0.5]
    mock_client.models.embed_content.return_value = MagicMock(embeddings=[emb_item])

    service._client = mock_client
    pub, priv, used_ai = service.extract_item_attributes(
        report_type=ReportType.FOUND,
        category=ItemCategory.WALLET_PURSE,
        description="Brown Fossil wallet",
        private_notes="metro card and A.S.",
    )
    assert used_ai is True
    assert pub.brand == "Fossil"
    assert priv.contents == ["metro card"]
    assert mock_client.models.generate_content.call_count == 1
    assert service.last_call_failed is False

    emb, used_emb = service.compute_embedding("Brown Fossil wallet")
    assert used_emb is True
    assert emb == [0.5, 0.5, 0.5, 0.5]
    embed_kwargs = mock_client.models.embed_content.call_args.kwargs
    assert embed_kwargs["model"] == "gemini-embedding-001"
    assert isinstance(embed_kwargs["contents"], str)
    assert embed_kwargs["config"].output_dimensionality == 768

    # Simulate transient Gemini outage -> graceful fallback with WARNING log
    mock_client.models.generate_content.side_effect = RuntimeError("503 Service Unavailable")
    caplog.set_level(logging.WARNING)  # type: ignore[attr-defined]
    questions, used_q_ai = service.generate_verification_questions(
        public_attributes=ExtractedPublicAttributes(
            category=ItemCategory.WALLET_PURSE,
            normalised_description="Brown Fossil wallet",
        ),
        private_details=ExtractedPrivateDetails(),
        private_notes="metro card",
    )
    assert used_q_ai is False
    assert service.last_call_failed is True
    assert len(questions) == 3
    assert isinstance(questions[0], VerificationQuestion)
    assert any(
        rec.levelno == logging.WARNING and "fallback" in rec.message.lower()
        for rec in caplog.records  # type: ignore[attr-defined]
    )


def test_gemini_service_times_out_slow_call_and_falls_back_with_warning(
    caplog: object,
) -> None:
    """Slow Gemini SDK calls time out cleanly, fall back deterministically, and log WARNING."""
    service = GeminiService(
        Settings(gemini_api_key="", use_vertex_ai=False, gemini_timeout_seconds=0.05)
    )
    mock_client = MagicMock()

    def slow_generate(**_kwargs: object) -> object:
        time.sleep(0.3)
        return MagicMock(text="{}")

    mock_client.models.generate_content.side_effect = slow_generate
    service._client = mock_client

    caplog.set_level(logging.WARNING)  # type: ignore[attr-defined]
    pub, priv, used_ai = service.extract_item_attributes(
        report_type=ReportType.FOUND,
        category=ItemCategory.WALLET_PURSE,
        description="Brown leather Fossil wallet found near Canteen.",
        private_notes="Metro pass inside",
    )
    assert used_ai is False
    assert service.last_call_failed is True
    assert pub.brand == "Fossil"
    assert priv.contents == ["Metro pass inside"]
    assert any(
        rec.levelno == logging.WARNING and "fallback" in rec.message.lower()
        for rec in caplog.records  # type: ignore[attr-defined]
    )
