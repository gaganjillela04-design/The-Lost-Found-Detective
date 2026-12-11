"""Phase 1 unit tests: Pydantic models, validation rules, config, and logging redaction."""

import json
import logging
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from app.config import (
    CAMPUS_LOCATIONS,
    MATCHING_WEIGHTS,
    Settings,
)
from app.logging_config import JsonFormatter
from app.models import (
    CampusLocation,
    ClaimVerifyRequest,
    ExtractedPublicAttributes,
    ItemCategory,
    ItemCreate,
    ItemPublicResponse,
    ItemRecord,
    ReportType,
)


def test_item_create_valid_and_normalizes_timezone() -> None:
    """Valid report normalizes naive timestamp to UTC and trims strings."""
    past = datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=2)
    item = ItemCreate(
        report_type=ReportType.LOST,
        category=ItemCategory.WALLET_PURSE,
        description="  Brown leather Fossil wallet lost near the Library entrance.  ",
        event_timestamp=past,
        location=CampusLocation.LIBRARY,
        contact_name="  Aarav Sharma  ",
        contact_email="aarav@campus.edu",
    )
    assert item.event_timestamp.tzinfo is not None
    assert item.description.startswith("Brown leather")
    assert item.contact_name == "Aarav Sharma"


def test_item_create_rejects_future_timestamp() -> None:
    """Timestamps in the future must be rejected."""
    future = datetime.now(UTC) + timedelta(hours=1)
    with pytest.raises(ValidationError):
        ItemCreate(
            report_type=ReportType.FOUND,
            category=ItemCategory.KEYS,
            description="Silver keychain with three brass keys and a blue tag.",
            event_timestamp=future,
            location=CampusLocation.MAIN_GATE,
            contact_name="Priya Nair",
            contact_email="priya@campus.edu",
        )


def test_item_create_rejects_invalid_enum_email_and_short_description() -> None:
    """Invalid category, location, email, or too-short description fail validation."""
    past = datetime.now(UTC) - timedelta(minutes=30)
    with pytest.raises(ValidationError):
        ItemCreate(
            report_type="stolen",  # type: ignore[arg-type]
            category=ItemCategory.OTHER,
            description="Too short",
            event_timestamp=past,
            location=CampusLocation.CANTEEN,
            contact_name="X",
            contact_email="not-an-email",
        )


def test_claim_verify_request_requires_three_non_empty_answers() -> None:
    """ClaimVerifyRequest enforces exactly 3 non-empty answers."""
    with pytest.raises(ValidationError):
        ClaimVerifyRequest(answers=["one", "two"])
    with pytest.raises(ValidationError):
        ClaimVerifyRequest(answers=["one", "   ", "three"])
    valid = ClaimVerifyRequest(answers=["  Blue sticker ", "2024", "Library card"])
    assert valid.answers == ["Blue sticker", "2024", "Library card"]


def test_campus_locations_complete_and_matching_weights_sum_to_one() -> None:
    """All 11 CampusLocation values exist in config and matching weights sum to 1.0."""
    assert set(CAMPUS_LOCATIONS.keys()) == set(CampusLocation)
    for info in CAMPUS_LOCATIONS.values():
        assert -90.0 <= info.latitude <= 90.0
        assert -180.0 <= info.longitude <= 180.0
    total_weight = (
        MATCHING_WEIGHTS.embedding_similarity
        + MATCHING_WEIGHTS.attribute_overlap
        + MATCHING_WEIGHTS.time_proximity
        + MATCHING_WEIGHTS.location_proximity
    )
    assert pytest.approx(total_weight, abs=1e-6) == 1.0


def test_public_response_excludes_private_fields() -> None:
    """ItemPublicResponse projection never exposes email, token_hash, or private_details."""
    record = ItemRecord(
        id="item-1",
        report_type=ReportType.FOUND,
        category=ItemCategory.WALLET_PURSE,
        description="Brown leather wallet found outside Canteen.",
        private_notes="Contains metro card ending 4412",
        event_timestamp=datetime.now(UTC) - timedelta(hours=1),
        location=CampusLocation.CANTEEN,
        contact_name="Finder One",
        contact_email="finder@campus.edu",
        token_hash="secret-sha256-hash",
        public_attributes=ExtractedPublicAttributes(
            category=ItemCategory.WALLET_PURSE,
            colours=["brown"],
            normalised_description="Brown leather wallet",
        ),
    )
    dumped = ItemPublicResponse(
        **record.model_dump(),
        has_image=False,
        image_url=None,
    ).model_dump()
    assert "contact_email" not in dumped
    assert "token_hash" not in dumped
    assert "private_details" not in dumped
    assert "private_notes" not in dumped


def test_json_formatter_redacts_tokens_and_query_strings() -> None:
    """Structured logger must redact tokens, emails, and query strings."""
    formatter = JsonFormatter()
    log_record = logging.LogRecord(
        name="app.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Processed request",
        args=(),
        exc_info=None,
    )
    log_record.context = {
        "item_id": "item-123",
        "token": "super-secret-token",
        "query_string": "token=super-secret-token",
        "nested": {"contact_email": "user@campus.edu"},
    }
    parsed = json.loads(formatter.format(log_record))
    assert parsed["item_id"] == "item-123"
    assert parsed["token"] == "[REDACTED]"
    assert parsed["query_string"] == "[REDACTED]"
    assert parsed["nested"]["contact_email"] == "[REDACTED]"


def test_settings_defaults_no_network_required() -> None:
    """Settings default cleanly for local in-memory execution and updated Gemini models."""
    settings = Settings()
    assert settings.storage_backend == "memory"
    assert settings.gemini_model == "gemini-3.5-flash"
    assert settings.embedding_model == "gemini-embedding-001"
    assert settings.embedding_dimensionality == 768
    assert settings.gemini_timeout_seconds == 20.0
    assert settings.google_cloud_location == "global"
