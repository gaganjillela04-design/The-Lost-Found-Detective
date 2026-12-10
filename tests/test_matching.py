"""Phase 3 unit tests: haversine, cosine similarity, pre-filters, and pure match scoring."""

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

from app.agents.matching_agent import (
    MatchingAgent,
    MatchingInput,
    compute_match_score,
    cosine_similarity,
    haversine_meters,
    passes_prefilter,
)
from app.agents.orchestrator import AgentOrchestrator
from app.config import CAMPUS_LOCATIONS, Settings
from app.models import (
    CampusLocation,
    ExtractedPrivateDetails,
    ExtractedPublicAttributes,
    ItemCategory,
    ItemCreate,
    ItemRecord,
    ItemStatus,
    ReportType,
)
from app.repositories import InMemoryDataRepository, InMemoryImageStorage
from app.services.gemini_client import GeminiService
from app.services.seed_service import seed_demo_data_if_empty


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


def test_mixed_embedding_sources_and_dimensions_use_fallback_path() -> None:
    """Mixed embedding_model or differing dimensions never crash and use fallback scoring."""
    lost_gemini = _make_item(
        item_id="lost-gem",
        report_type=ReportType.LOST,
        location=CampusLocation.LIBRARY,
        hours_ago=6.0,
        embedding=[0.25] * 768,
    ).model_copy(update={"embedding_model": "gemini-embedding-001", "embedding_dim": 768})

    found_fallback = _make_item(
        item_id="found-fb",
        report_type=ReportType.FOUND,
        location=CampusLocation.CANTEEN,
        hours_ago=3.0,
        embedding=[0.125] * 64,
    ).model_copy(update={"embedding_model": "fallback", "embedding_dim": 64})

    breakdown, explanation = compute_match_score(lost_gemini, found_fallback)
    assert breakdown.embedding_source == "fallback_recomputed"
    assert "mixed embedding sources" in explanation.lower()
    assert 0.0 <= breakdown.total_score <= 1.0


def test_same_embedding_source_uses_stored_cosine() -> None:
    """Matching embedding_model and dimension use stored vector cosine similarity."""
    lost_gem = _make_item(
        item_id="lost-g1",
        report_type=ReportType.LOST,
        embedding=[1.0] + [0.0] * 767,
    ).model_copy(update={"embedding_model": "gemini-embedding-001", "embedding_dim": 768})

    found_gem = _make_item(
        item_id="found-g1",
        report_type=ReportType.FOUND,
        location=CampusLocation.CANTEEN,
        hours_ago=2.0,
        embedding=[1.0] + [0.0] * 767,
    ).model_copy(update={"embedding_model": "gemini-embedding-001", "embedding_dim": 768})

    breakdown, explanation = compute_match_score(lost_gem, found_gem)
    assert breakdown.embedding_source == "stored_cosine"
    assert breakdown.embedding_similarity == 1.0
    assert "mixed embedding sources" not in explanation.lower()


def test_lazy_upgrade_upgrades_seed_embedding_once_when_gemini_available() -> None:
    """MatchingAgent lazily upgrades a seed item's fallback embedding once and persists it."""
    settings = Settings()
    repo = InMemoryDataRepository()
    storage = InMemoryImageStorage()

    mock_gemini = MagicMock(spec=GeminiService)
    mock_gemini.is_available = True
    mock_gemini.extract_item_attributes.return_value = (
        ExtractedPublicAttributes(
            category=ItemCategory.WALLET_PURSE,
            colours=["brown"],
            brand="Fossil",
            material="leather",
            normalised_description="Brown leather Fossil wallet",
        ),
        ExtractedPrivateDetails(),
        True,
    )
    vec_768 = [1.0 / (768**0.5)] * 768
    mock_gemini.compute_embedding.return_value = (vec_768, True)

    orchestrator = AgentOrchestrator(
        repo=repo,
        image_storage=storage,
        gemini=mock_gemini,
        settings=settings,
    )

    # Seeding must NOT call Gemini
    seed_demo_data_if_empty(repo, orchestrator)
    assert mock_gemini.compute_embedding.call_count == 0
    assert repo.get_item("seed-001").embedding_model == "fallback"  # type: ignore[union-attr]
    assert repo.get_item("seed-001").embedding_dim == 64  # type: ignore[union-attr]

    # First matching found report triggers lazy upgrade of seed-001 (1 intake + 1 upgrade = 2)
    _, _, matches1 = orchestrator.submit_report(
        ItemCreate(
            report_type=ReportType.FOUND,
            category=ItemCategory.WALLET_PURSE,
            description="Brown leather Fossil wallet found near Canteen.",
            event_timestamp=datetime.now(UTC) - timedelta(hours=2),
            location=CampusLocation.CANTEEN,
            contact_name="Finder One",
            contact_email="finder1@campus.edu",
        )
    )
    assert any(m.lost_item_id == "seed-001" for m in matches1)
    assert all(
        m.breakdown.embedding_source == "stored_cosine"
        for m in matches1
        if m.lost_item_id == "seed-001"
    )
    upgraded_seed = repo.get_item("seed-001")
    assert upgraded_seed is not None
    assert upgraded_seed.embedding_model == settings.embedding_model
    assert upgraded_seed.embedding_dim == 768
    assert mock_gemini.compute_embedding.call_count == 2

    # Second matching found report reuses the stored Gemini embedding (no repeat upgrade)
    orchestrator.submit_report(
        ItemCreate(
            report_type=ReportType.FOUND,
            category=ItemCategory.WALLET_PURSE,
            description="Brown leather Fossil bifold wallet picked up at Library.",
            event_timestamp=datetime.now(UTC) - timedelta(hours=1),
            location=CampusLocation.LIBRARY,
            contact_name="Finder Two",
            contact_email="finder2@campus.edu",
        )
    )
    assert mock_gemini.compute_embedding.call_count == 3
