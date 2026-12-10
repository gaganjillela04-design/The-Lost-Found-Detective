"""Phase 3 unit tests: all 5 agents, orchestrator workflow, 3-attempt lock, and seeding."""

from datetime import UTC, datetime, timedelta
from io import BytesIO
from unittest.mock import MagicMock

import pytest
from PIL import Image, ImageDraw

from app.agents.intake_agent import IntakeAgent, IntakeInput
from app.agents.orchestrator import AgentOrchestrator
from app.config import Settings
from app.models import (
    CampusLocation,
    ClaimStatus,
    ExtractedPrivateDetails,
    ExtractedPublicAttributes,
    ItemCategory,
    ItemCreate,
    ItemStatus,
    ReportType,
)
from app.repositories import InMemoryDataRepository, InMemoryImageStorage
from app.services.gemini_client import GeminiService
from app.services.image_service import ImageValidationError
from app.services.seed_service import seed_demo_data_if_empty


def _sample_png_bytes() -> bytes:
    img = Image.new("RGB", (240, 160), color=(30, 80, 150))
    draw = ImageDraw.Draw(img)
    draw.rectangle((20, 20, 120, 80), fill=(240, 240, 240))
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_intake_agent_requires_photo_for_found_when_enforced_and_blurs_id() -> None:
    """IntakeAgent requires photo when flag set and creates blurred copy for ID cards."""
    settings = Settings()
    storage = InMemoryImageStorage()
    gemini = GeminiService(settings)
    agent = IntakeAgent(gemini=gemini, image_storage=storage, settings=settings)

    found_id_report = ItemCreate(
        report_type=ReportType.FOUND,
        category=ItemCategory.ID_CARD,
        description="Student ID card found near Main Gate security cabin.",
        event_timestamp=datetime.now(UTC) - timedelta(hours=1),
        location=CampusLocation.MAIN_GATE,
        contact_name="Guard",
        contact_email="guard@campus.edu",
        private_notes="Roll number CS24B109",
    )

    with pytest.raises(ImageValidationError, match="photo is required"):
        agent.run(IntakeInput(report=found_id_report, image_bytes=None, require_photo=True))

    out = agent.run(
        IntakeInput(
            report=found_id_report,
            image_bytes=_sample_png_bytes(),
            require_photo=True,
        )
    )
    assert out.item.is_sensitive_id is True
    assert out.item.image_key is not None
    assert out.item.blurred_image_key is not None
    assert storage.get_bytes(out.item.blurred_image_key) is not None
    assert len(out.item.embedding) > 0
    assert out.log_entry.agent_name == "Intake Agent"


def test_orchestrator_end_to_end_with_mocked_gemini_and_3_attempt_lock() -> None:
    """Orchestrator executes Intake->Match->Notify->Verify (with 3-attempt lock)->Pickup->Return."""
    settings = Settings()
    repo = InMemoryDataRepository()
    storage = InMemoryImageStorage()

    mock_gemini = MagicMock(spec=GeminiService)
    mock_gemini.extract_item_attributes.side_effect = [
        (
            ExtractedPublicAttributes(
                category=ItemCategory.WALLET_PURSE,
                colours=["brown"],
                brand="Fossil",
                material="leather",
                normalised_description="Brown leather Fossil wallet",
            ),
            ExtractedPrivateDetails(),
            True,
        ),
        (
            ExtractedPublicAttributes(
                category=ItemCategory.WALLET_PURSE,
                colours=["brown"],
                brand="Fossil",
                material="leather",
                normalised_description="Brown leather Fossil wallet",
            ),
            ExtractedPrivateDetails(
                contents=["red metro pass", "library card"],
                engraved_or_inner_text="A.S.",
                verification_facts=["red metro pass", "initials A.S."],
            ),
            True,
        ),
    ]
    mock_gemini.compute_embedding.return_value = ([1.0, 0.0, 0.0, 0.0], True)
    mock_gemini.generate_verification_questions.return_value = (
        [
            {"index": 1, "question": "What transit card is inside the wallet?"},
            {"index": 2, "question": "What initials are embossed inside?"},
            {"index": 3, "question": "Name another card kept inside the side slot."},
        ],
        True,
    )

    from app.models import VerificationQuestion

    mock_gemini.generate_verification_questions.return_value = (
        [
            VerificationQuestion(index=1, question="What transit card is inside the wallet?"),
            VerificationQuestion(index=2, question="What initials are embossed inside?"),
            VerificationQuestion(index=3, question="Name another card kept inside the side slot."),
        ],
        True,
    )

    orchestrator = AgentOrchestrator(
        repo=repo,
        image_storage=storage,
        gemini=mock_gemini,
        settings=settings,
    )

    lost_item, _, lost_matches = orchestrator.submit_report(
        ItemCreate(
            report_type=ReportType.LOST,
            category=ItemCategory.WALLET_PURSE,
            description="Lost my brown leather Fossil wallet in Library.",
            event_timestamp=datetime.now(UTC) - timedelta(hours=5),
            location=CampusLocation.LIBRARY,
            contact_name="Aarav",
            contact_email="aarav@campus.edu",
        )
    )
    assert lost_matches == []

    found_item, _, found_matches = orchestrator.submit_report(
        ItemCreate(
            report_type=ReportType.FOUND,
            category=ItemCategory.WALLET_PURSE,
            description="Found brown leather Fossil wallet outside Canteen.",
            event_timestamp=datetime.now(UTC) - timedelta(hours=2),
            location=CampusLocation.CANTEEN,
            contact_name="Meera",
            contact_email="meera@campus.edu",
            private_notes="Red metro pass and initials A.S.",
        )
    )
    assert len(found_matches) == 1
    match = found_matches[0]
    assert repo.get_item(lost_item.id).status == ItemStatus.MATCHED  # type: ignore[union-attr]
    assert len(repo.list_notifications_for_item(lost_item.id)) == 1
    assert len(repo.list_notifications_for_item(found_item.id)) == 1

    # Initiate claim
    claim = orchestrator.initiate_claim(match.id)
    assert len(claim.questions) == 3

    # Test 3 failed attempts -> locked for manual review
    mock_gemini.evaluate_verification_answers.return_value = (
        [False, False, False],
        0.1,
        "Answers did not match private wallet contents.",
        True,
    )
    c1 = orchestrator.submit_verification_answers(claim.id, ["blue bus pass", "X.Y.", "none"])
    assert c1.attempts_used == 1
    assert c1.status == ClaimStatus.REJECTED

    c2 = orchestrator.submit_verification_answers(claim.id, ["green card", "Z.Z.", "none"])
    assert c2.attempts_used == 2
    assert c2.status == ClaimStatus.REJECTED

    c3 = orchestrator.submit_verification_answers(claim.id, ["orange card", "Q.Q.", "none"])
    assert c3.attempts_used == 3
    assert c3.status == ClaimStatus.LOCKED_MANUAL_REVIEW

    with pytest.raises(ValueError, match="locked"):
        orchestrator.submit_verification_answers(claim.id, ["red metro pass", "A.S.", "library"])


def test_orchestrator_successful_verification_pickup_and_return() -> None:
    """Verified claim schedules pickup at nearest staffed desk and transitions to returned."""
    settings = Settings()
    repo = InMemoryDataRepository()
    storage = InMemoryImageStorage()
    gemini = GeminiService(settings)  # offline fallback
    orchestrator = AgentOrchestrator(
        repo=repo,
        image_storage=storage,
        gemini=gemini,
        settings=settings,
    )

    lost_item, _, _ = orchestrator.submit_report(
        ItemCreate(
            report_type=ReportType.LOST,
            category=ItemCategory.BOTTLES,
            description="Blue stainless steel HydroFlask bottle lost at Sports Ground.",
            event_timestamp=datetime.now(UTC) - timedelta(hours=6),
            location=CampusLocation.SPORTS_GROUND,
            contact_name="Riya",
            contact_email="riya@campus.edu",
        )
    )
    _, _, matches = orchestrator.submit_report(
        ItemCreate(
            report_type=ReportType.FOUND,
            category=ItemCategory.BOTTLES,
            description="Blue stainless steel HydroFlask bottle found near Sports Ground.",
            event_timestamp=datetime.now(UTC) - timedelta(hours=3),
            location=CampusLocation.SPORTS_GROUND,
            contact_name="Kabir",
            contact_email="kabir@campus.edu",
            private_notes="Small dent on bottom rim and name Riya under cap",
        )
    )
    assert len(matches) == 1

    claim = orchestrator.initiate_claim(matches[0].id)
    verified = orchestrator.submit_verification_answers(
        claim.id,
        ["Name Riya under cap and small dent on bottom rim", "Riya", "Dent on bottom"],
    )
    assert verified.status == ClaimStatus.VERIFIED
    assert verified.pickup_plan is not None
    assert verified.pickup_plan.pickup_code.startswith("LFD-")

    # Sports Ground is unstaffed, so nearest staffed desk (Hostel Block A) or Security Desk chosen
    assert verified.pickup_plan.location != CampusLocation.SPORTS_GROUND

    returned = orchestrator.transition_item_status(lost_item.id, ItemStatus.RETURNED)
    assert returned.status == ItemStatus.RETURNED


def test_seed_demo_data_populates_items_and_matches_once() -> None:
    """Seeder populates 10 realistic demo items and at least 2 matches when DB is empty."""
    settings = Settings()
    repo = InMemoryDataRepository()
    storage = InMemoryImageStorage()
    gemini = GeminiService(settings)
    orchestrator = AgentOrchestrator(
        repo=repo,
        image_storage=storage,
        gemini=gemini,
        settings=settings,
    )

    seeded = seed_demo_data_if_empty(repo, orchestrator)
    assert seeded == 10
    assert repo.count_items() == 10
    stats = repo.get_stats()
    assert stats["matches_made"] >= 2

    # Idempotent on non-empty DB
    assert seed_demo_data_if_empty(repo, orchestrator) == 0
