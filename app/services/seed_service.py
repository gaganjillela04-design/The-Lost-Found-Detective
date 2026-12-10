"""Startup demo data seeder (text-only realistic campus reports with matching pairs)."""

from datetime import UTC, datetime, timedelta

from app.agents.orchestrator import AgentOrchestrator
from app.logging_config import get_logger
from app.models import CampusLocation, ItemCategory, ItemCreate, ReportType
from app.repositories.base import DataRepository

logger = get_logger(__name__)


def seed_demo_data_if_empty(repo: DataRepository, orchestrator: AgentOrchestrator) -> int:
    """Seed 10 realistic text-only campus items when the repository is empty."""
    if repo.count_items() > 0:
        return 0

    now = datetime.now(UTC)
    demo_reports = [
        # Matching Pair 1: Brown Fossil Wallet (Library -> Canteen)
        ItemCreate(
            report_type=ReportType.LOST,
            category=ItemCategory.WALLET_PURSE,
            description=(
                "Brown leather Fossil bifold wallet lost near the Library second-floor "
                "reading hall."
            ),
            event_timestamp=now - timedelta(hours=7),
            location=CampusLocation.LIBRARY,
            contact_name="Aarav Singh",
            contact_email="aarav.singh@campus.edu",
            private_notes="Red metro pass and initials A.S. inside",
        ),
        ItemCreate(
            report_type=ReportType.FOUND,
            category=ItemCategory.WALLET_PURSE,
            description=(
                "Brown leather Fossil wallet found on an outdoor table at the Canteen."
            ),
            event_timestamp=now - timedelta(hours=4),
            location=CampusLocation.CANTEEN,
            contact_name="Meera Krishnan",
            contact_email="meera.k@campus.edu",
            private_notes="Contains red metro pass, gym card, and embossed initials A.S. inside",
        ),
        # Matching Pair 2: Blue HydroFlask Bottle (Sports Ground -> Hostel Block A)
        ItemCreate(
            report_type=ReportType.LOST,
            category=ItemCategory.BOTTLES,
            description=(
                "Blue stainless steel HydroFlask water bottle with a sticker left near the "
                "Sports Ground bleachers."
            ),
            event_timestamp=now - timedelta(hours=9),
            location=CampusLocation.SPORTS_GROUND,
            contact_name="Riya Patel",
            contact_email="riya.patel@campus.edu",
            private_notes="Small dent on bottom rim and name Riya under cap",
        ),
        ItemCreate(
            report_type=ReportType.FOUND,
            category=ItemCategory.BOTTLES,
            description=(
                "Blue stainless steel HydroFlask bottle with mountain sticker found outside "
                "Hostel Block A."
            ),
            event_timestamp=now - timedelta(hours=5),
            location=CampusLocation.HOSTEL_BLOCK_A,
            contact_name="Kabir Verma",
            contact_email="kabir.v@campus.edu",
            private_notes="Dent on bottom rim and handwritten label Riya inside lid",
        ),
        # Additional realistic campus reports (total 10)
        ItemCreate(
            report_type=ReportType.FOUND,
            category=ItemCategory.ID_CARD,
            description=(
                "Blue campus student ID card with lanyard found on the steps of Admin Block."
            ),
            event_timestamp=now - timedelta(hours=12),
            location=CampusLocation.ADMIN_BLOCK,
            contact_name="Security Patrol",
            contact_email="security@campus.edu",
            private_notes="Department CSE, Year 2024, blue clip holder",
        ),
        ItemCreate(
            report_type=ReportType.FOUND,
            category=ItemCategory.ELECTRONICS,
            description=(
                "Black Sony wireless earbuds charging case found at Computer Lab desk 14."
            ),
            event_timestamp=now - timedelta(hours=10),
            location=CampusLocation.COMPUTER_LAB,
            contact_name="Lab Assistant",
            contact_email="labdesk@campus.edu",
            private_notes="Left earbud has a tiny silver scuff and blue silicone tip",
        ),
        ItemCreate(
            report_type=ReportType.LOST,
            category=ItemCategory.ELECTRONICS,
            description=(
                "Black Dell USB-C laptop charger with velcro strap left in Auditorium row D."
            ),
            event_timestamp=now - timedelta(hours=18),
            location=CampusLocation.AUDITORIUM,
            contact_name="Devika Rao",
            contact_email="devika.rao@campus.edu",
        ),
        ItemCreate(
            report_type=ReportType.FOUND,
            category=ItemCategory.KEYS,
            description=(
                "Silver keyring with three brass keys and a blue tag found in Parking Area."
            ),
            event_timestamp=now - timedelta(hours=6),
            location=CampusLocation.PARKING_AREA,
            contact_name="Suresh Kumar",
            contact_email="suresh.k@campus.edu",
            private_notes="Bike key has number 402 stamped and small green plastic fob",
        ),
        ItemCreate(
            report_type=ReportType.FOUND,
            category=ItemCategory.BOOKS_NOTES,
            description=(
                "Spiral-bound Linear Algebra notebook with navy blue cover found in Library."
            ),
            event_timestamp=now - timedelta(hours=15),
            location=CampusLocation.LIBRARY,
            contact_name="Library Desk",
            contact_email="library@campus.edu",
            private_notes="Bookmark from Science Fair 2025 inside chapter 4",
        ),
        ItemCreate(
            report_type=ReportType.LOST,
            category=ItemCategory.ACCESSORIES,
            description=(
                "Black Casio digital wristwatch with resin strap lost near Main Gate."
            ),
            event_timestamp=now - timedelta(hours=20),
            location=CampusLocation.MAIN_GATE,
            contact_name="Nikhil Menon",
            contact_email="nikhil.m@campus.edu",
        ),
    ]

    created_count = 0
    for report in demo_reports:
        orchestrator.submit_report(report, image_bytes=None, require_photo=False)
        created_count += 1

    logger.info(
        "Seeded initial campus demo reports",
        extra={"context": {"count": created_count}},
    )
    return created_count
