"""Idempotent, zero-Gemini startup seeder using fixed IDs (seed-001 .. seed-010)."""

from datetime import UTC, datetime, timedelta

from app.agents.matching_agent import MatchingInput
from app.agents.orchestrator import AgentOrchestrator
from app.config import COMPATIBLE_CATEGORIES
from app.logging_config import get_logger
from app.models import (
    AgentLogEntry,
    CampusLocation,
    ExtractedPrivateDetails,
    ExtractedPublicAttributes,
    ItemCategory,
    ItemRecord,
    ItemStatus,
    NotificationRecord,
    NotificationType,
    ReportType,
)
from app.repositories.base import DataRepository
from app.services.gemini_client import GeminiService
from app.services.security import generate_management_token, hash_token

logger = get_logger(__name__)


def _build_seed_record(
    *,
    seed_id: str,
    report_type: ReportType,
    category: ItemCategory,
    description: str,
    hours_ago: float,
    location: CampusLocation,
    contact_name: str,
    contact_email: str,
    colours: list[str],
    brand: str | None,
    material: str | None,
    pepper: str,
    private_notes: str = "",
    private_facts: list[str] | None = None,
    marks: list[str] | None = None,
    is_sensitive_id: bool = False,
) -> ItemRecord:
    now = datetime.now(UTC)
    event_ts = now - timedelta(hours=hours_ago)
    normalised = " ".join(description.split())
    pub = ExtractedPublicAttributes(
        category=category,
        sub_type=category.value.lower(),
        colours=colours,
        brand=brand,
        material=material,
        distinguishing_marks=marks or [],
        normalised_description=normalised,
        contains_personal_id=is_sensitive_id,
    )
    priv = ExtractedPrivateDetails(
        hidden_marks=marks or [],
        contents=private_facts or [],
        engraved_or_inner_text=private_notes or None,
        verification_facts=private_facts or [],
    )
    embed_text = f"{category.value} {' '.join(colours)} {brand or ''} {material or ''} {normalised}"
    embedding = GeminiService.fallback_embedding(embed_text.strip())
    log_entry = AgentLogEntry(
        timestamp=now,
        agent_name="Intake Agent",
        action="attributes_extracted",
        summary=(
            f"Intake Agent: detected category {category.value}, "
            f"colour {', '.join(colours) if colours else 'unspecified'}, "
            f"brand {brand or 'unbranded'}."
        ),
    )
    return ItemRecord(
        id=seed_id,
        report_type=report_type,
        category=category,
        description=description,
        private_notes=private_notes,
        event_timestamp=event_ts,
        location=location,
        contact_name=contact_name,
        contact_email=contact_email,
        token_hash=hash_token(generate_management_token(), pepper),
        status=ItemStatus.REPORTED,
        public_attributes=pub,
        private_details=priv,
        embedding=embedding,
        embedding_model="fallback",
        embedding_dim=len(embedding),
        is_sensitive_id=is_sensitive_id,
        agent_logs=[log_entry],
        created_at=now,
        updated_at=now,
    )


SEED_IDS: tuple[str, ...] = tuple(f"seed-{i:03d}" for i in range(1, 11))


def seed_demo_data_if_empty(repo: DataRepository, orchestrator: AgentOrchestrator) -> int:
    """Seed 10 realistic text-only campus items with fixed IDs without calling Gemini."""
    existing_ids = repo.get_existing_item_ids(list(SEED_IDS))
    if len(existing_ids) == len(SEED_IDS):
        return 0

    pepper = orchestrator._settings.token_pepper
    seed_items = [
        _build_seed_record(
            seed_id="seed-001",
            report_type=ReportType.LOST,
            category=ItemCategory.WALLET_PURSE,
            description=(
                "Brown leather Fossil bifold wallet lost near the Library second-floor "
                "reading hall."
            ),
            hours_ago=7,
            location=CampusLocation.LIBRARY,
            contact_name="Aarav Singh",
            contact_email="aarav.singh@campus.edu",
            colours=["brown"],
            brand="Fossil",
            material="leather",
            pepper=pepper,
            private_notes="Red metro pass and initials A.S. inside",
        ),
        _build_seed_record(
            seed_id="seed-002",
            report_type=ReportType.FOUND,
            category=ItemCategory.WALLET_PURSE,
            description="Brown leather Fossil wallet found on an outdoor table at the Canteen.",
            hours_ago=4,
            location=CampusLocation.CANTEEN,
            contact_name="Meera Krishnan",
            contact_email="meera.k@campus.edu",
            colours=["brown"],
            brand="Fossil",
            material="leather",
            pepper=pepper,
            private_notes="Contains red metro pass, gym card, and embossed initials A.S. inside",
            private_facts=["red metro pass", "gym card", "embossed initials A.S."],
        ),
        _build_seed_record(
            seed_id="seed-003",
            report_type=ReportType.LOST,
            category=ItemCategory.BOTTLES,
            description=(
                "Blue stainless steel HydroFlask water bottle with a sticker left near the "
                "Sports Ground bleachers."
            ),
            hours_ago=9,
            location=CampusLocation.SPORTS_GROUND,
            contact_name="Riya Patel",
            contact_email="riya.patel@campus.edu",
            colours=["blue"],
            brand="Hydroflask",
            material="stainless steel",
            marks=["sticker"],
            pepper=pepper,
            private_notes="Small dent on bottom rim and name Riya under cap",
        ),
        _build_seed_record(
            seed_id="seed-004",
            report_type=ReportType.FOUND,
            category=ItemCategory.BOTTLES,
            description=(
                "Blue stainless steel HydroFlask bottle with mountain sticker found outside "
                "Hostel Block A."
            ),
            hours_ago=5,
            location=CampusLocation.HOSTEL_BLOCK_A,
            contact_name="Kabir Verma",
            contact_email="kabir.v@campus.edu",
            colours=["blue"],
            brand="Hydroflask",
            material="stainless steel",
            marks=["sticker"],
            pepper=pepper,
            private_notes="Dent on bottom rim and handwritten label Riya inside lid",
            private_facts=["dent on bottom rim", "handwritten label Riya inside lid"],
        ),
        _build_seed_record(
            seed_id="seed-005",
            report_type=ReportType.FOUND,
            category=ItemCategory.ID_CARD,
            description=(
                "Blue campus student ID card with lanyard found on the steps of Admin Block."
            ),
            hours_ago=12,
            location=CampusLocation.ADMIN_BLOCK,
            contact_name="Security Patrol",
            contact_email="security@campus.edu",
            colours=["blue"],
            brand=None,
            material="plastic",
            pepper=pepper,
            private_notes="Department CSE, Year 2024, blue clip holder",
            private_facts=["Department CSE", "Year 2024", "blue clip holder"],
            is_sensitive_id=True,
        ),
        _build_seed_record(
            seed_id="seed-006",
            report_type=ReportType.FOUND,
            category=ItemCategory.ELECTRONICS,
            description="Black Sony wireless earbuds charging case found at Computer Lab desk 14.",
            hours_ago=10,
            location=CampusLocation.COMPUTER_LAB,
            contact_name="Lab Assistant",
            contact_email="labdesk@campus.edu",
            colours=["black"],
            brand="Sony",
            material="plastic",
            pepper=pepper,
            private_notes="Left earbud has a tiny silver scuff and blue silicone tip",
            private_facts=["tiny silver scuff on left earbud", "blue silicone tip"],
        ),
        _build_seed_record(
            seed_id="seed-007",
            report_type=ReportType.LOST,
            category=ItemCategory.ELECTRONICS,
            description=(
                "Black Dell USB-C laptop charger with velcro strap left in Auditorium row D."
            ),
            hours_ago=18,
            location=CampusLocation.AUDITORIUM,
            contact_name="Devika Rao",
            contact_email="devika.rao@campus.edu",
            colours=["black"],
            brand="Dell",
            material="plastic",
            pepper=pepper,
        ),
        _build_seed_record(
            seed_id="seed-008",
            report_type=ReportType.FOUND,
            category=ItemCategory.KEYS,
            description=(
                "Silver keyring with three brass keys and a blue tag found in Parking Area."
            ),
            hours_ago=6,
            location=CampusLocation.PARKING_AREA,
            contact_name="Suresh Kumar",
            contact_email="suresh.k@campus.edu",
            colours=["silver", "blue"],
            brand=None,
            material="metal",
            marks=["attached tag/keychain"],
            pepper=pepper,
            private_notes="Bike key has number 402 stamped and small green plastic fob",
            private_facts=["number 402 stamped on bike key", "small green plastic fob"],
        ),
        _build_seed_record(
            seed_id="seed-009",
            report_type=ReportType.FOUND,
            category=ItemCategory.BOOKS_NOTES,
            description=(
                "Spiral-bound Linear Algebra notebook with navy blue cover found in Library."
            ),
            hours_ago=15,
            location=CampusLocation.LIBRARY,
            contact_name="Library Desk",
            contact_email="library@campus.edu",
            colours=["blue", "navy"],
            brand=None,
            material="paper",
            pepper=pepper,
            private_notes="Bookmark from Science Fair 2025 inside chapter 4",
            private_facts=["Science Fair 2025 bookmark inside chapter 4"],
        ),
        _build_seed_record(
            seed_id="seed-010",
            report_type=ReportType.LOST,
            category=ItemCategory.ACCESSORIES,
            description="Black Casio digital wristwatch with resin strap lost near Main Gate.",
            hours_ago=20,
            location=CampusLocation.MAIN_GATE,
            contact_name="Nikhil Menon",
            contact_email="nikhil.m@campus.edu",
            colours=["black"],
            brand="Casio",
            material="silicone",
            pepper=pepper,
        ),
    ]

    missing_items = [item for item in seed_items if item.id not in existing_ids]
    created_items = repo.create_items_if_absent(missing_items)
    if not created_items:
        return 0

    items_by_id: dict[str, ItemRecord] = {item.id: item for item in created_items}

    for item in created_items:
        opposite = ReportType.FOUND if item.report_type == ReportType.LOST else ReportType.LOST
        compat = COMPATIBLE_CATEGORIES.get(item.category, {item.category})
        candidates = repo.list_candidate_items(report_type=opposite, categories=compat)
        for cand in candidates:
            items_by_id.setdefault(cand.id, cand)
        match_out = orchestrator.matching.run(
            MatchingInput(
                target_item=item,
                candidates=candidates,
                allow_lazy_upgrade=False,
            )
        )
        for m in match_out.matches:
            det_match_id = f"seed-match-{m.lost_item_id}-{m.found_item_id}"
            saved_match = repo.create_match(m.model_copy(update={"id": det_match_id}))
            for target_id, title in (
                (saved_match.lost_item_id, "Possible match found for your lost item"),
                (saved_match.found_item_id, "Possible owner report matched"),
            ):
                target = items_by_id.get(target_id) or repo.get_item(target_id)
                if not target:
                    continue
                if target.status == ItemStatus.REPORTED:
                    target = repo.update_item(
                        target.model_copy(
                            update={
                                "status": ItemStatus.MATCHED,
                                "agent_logs": [*target.agent_logs, match_out.log_entry],
                            }
                        )
                    )
                    items_by_id[target_id] = target
                repo.create_notification(
                    NotificationRecord(
                        id=f"seed-notif-{target_id}-{saved_match.id}",
                        item_id=target_id,
                        notification_type=NotificationType.MATCH_FOUND,
                        title=title,
                        message=f"Score {saved_match.score:.0%}: {saved_match.explanation}.",
                        related_id=saved_match.id,
                    )
                )

    logger.info(
        "Seeded idempotent campus demo reports (zero Gemini startup calls)",
        extra={"context": {"count": len(created_items)}},
    )
    return len(created_items)
