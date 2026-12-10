"""Phase 3 unit tests: haversine, cosine similarity, pre-filters, and pure match scoring."""

from datetime import UTC, datetime, timedelta

from app.agents.matching_agent import (
    MatchingAgent,
    MatchingInput,
    compute_match_score,
    cosine_similarity,
    haversine_meters,
    passes_prefilter,
)
from app.config import CAMPUS_LOCATIONS, Settings
from app.models import (
    CampusLocation,
    ExtractedPublicAttributes,
    ItemCategory,
    ItemRecord,
    ItemStatus,
    ReportType,
)


def _make_item(
    *,
    item_id: str,
    report_type: ReportType,
    category: ItemCategory = ItemCategory.WALLET_PURSE,
    location: CampusLocation = CampusLocation.LIBRARY,
    hours_ago: float = 5.0,
    colours: list[str] | None = None,
    brand: str | None = "Fossil",
    material: str | None = "leather",
    embedding: list[float] | None = None,
    status: ItemStatus = ItemStatus.REPORTED,
) -> ItemRecord:
    return ItemRecord(
        id=item_id,
        report_type=report_type,
        category=category,
        description="Brown leather Fossil wallet with zipper pocket.",
        event_timestamp=datetime.now(UTC) - timedelta(hours=hours_ago),
        location=location,
        contact_name="Campus User",
        contact_email="user@campus.edu",
        token_hash="hash",
        status=status,
        public_attributes=ExtractedPublicAttributes(
            category=category,
            colours=colours if colours is not None else ["brown"],
            brand=brand,
            material=material,
            normalised_description="Brown leather Fossil wallet",
        ),
        embedding=embedding if embedding is not None else [0.8, 0.6, 0.0],
    )


def test_haversine_distance_sanity() -> None:
    """Haversine returns 0 for identical coords and reasonable campus meters between spots."""
    lib = CAMPUS_LOCATIONS[CampusLocation.LIBRARY]
    canteen = CAMPUS_LOCATIONS[CampusLocation.CANTEEN]
    assert haversine_meters(lib.latitude, lib.longitude, lib.latitude, lib.longitude) == 0.0
    dist = haversine_meters(lib.latitude, lib.longitude, canteen.latitude, canteen.longitude)
    assert 50.0 < dist < 300.0


def test_cosine_similarity_bounds() -> None:
    """Cosine similarity handles identical, orthogonal, and empty vectors safely."""
    assert cosine_similarity([1.0, 0.0], [1.0, 0.0]) == 1.0
    assert cosine_similarity([1.0, 0.0], [0.0, 1.0]) == 0.0
    assert cosine_similarity([], [1.0]) == 0.0


def test_prefilter_rejects_invalid_pairs_and_accepts_valid_pair() -> None:
    """Pre-filter enforces opposite types, category compatibility, 14-day window, and order."""
    lost = _make_item(item_id="l1", report_type=ReportType.LOST, hours_ago=8.0)
    found_valid = _make_item(
        item_id="f1",
        report_type=ReportType.FOUND,
        location=CampusLocation.CANTEEN,
        hours_ago=3.0,
    )
    assert passes_prefilter(lost, found_valid) is True

    # Same report type rejected
    assert passes_prefilter(lost, _make_item(item_id="l2", report_type=ReportType.LOST)) is False

    # Found BEFORE lost rejected
    found_before = _make_item(item_id="f2", report_type=ReportType.FOUND, hours_ago=12.0)
    assert passes_prefilter(lost, found_before) is False

    # Outside 14-day window rejected
    lost_old = _make_item(item_id="l3", report_type=ReportType.LOST, hours_ago=24.0 * 20)
    assert passes_prefilter(lost_old, found_valid, max_window_days=14) is False

    # Incompatible category rejected
    found_bottle = _make_item(
        item_id="f3",
        report_type=ReportType.FOUND,
        category=ItemCategory.BOTTLES,
        hours_ago=2.0,
    )
    assert passes_prefilter(lost, found_bottle) is False

    # Closed item rejected
    found_closed = _make_item(
        item_id="f4",
        report_type=ReportType.FOUND,
        hours_ago=2.0,
        status=ItemStatus.RETURNED,
    )
    assert passes_prefilter(lost, found_closed) is False


def test_pure_scoring_and_explanation_ranks_stronger_match_first() -> None:
    """Pure scoring function favors closer attributes/embedding/time/distance and ranks output."""
    lost = _make_item(
        item_id="lost-1",
        report_type=ReportType.LOST,
        location=CampusLocation.LIBRARY,
        hours_ago=6.0,
        embedding=[1.0, 0.0, 0.0],
    )
    strong_found = _make_item(
        item_id="found-strong",
        report_type=ReportType.FOUND,
        location=CampusLocation.CANTEEN,
        hours_ago=4.0,
        colours=["brown"],
        brand="Fossil",
        embedding=[0.98, 0.2, 0.0],
    )
    weak_found = _make_item(
        item_id="found-weak",
        report_type=ReportType.FOUND,
        location=CampusLocation.HOSTEL_BLOCK_B,
        hours_ago=1.0,
        colours=["black"],
        brand="Nike",
        material="nylon",
        embedding=[0.5, 0.86, 0.0],
    )

    breakdown, explanation = compute_match_score(lost, strong_found)
    assert 0.7 < breakdown.total_score <= 1.0
    assert "Fossil" in explanation
    assert "brown" in explanation
    assert "m away" in explanation

    agent = MatchingAgent(Settings(match_threshold=0.40))
    output = agent.run(MatchingInput(target_item=lost, candidates=[weak_found, strong_found]))
    assert len(output.matches) == 2
    assert output.matches[0].found_item_id == "found-strong"
    assert output.matches[0].score > output.matches[1].score
