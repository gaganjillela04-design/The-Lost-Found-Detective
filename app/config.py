"""Centralized application configuration, campus map, and matching weights."""

from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.models.enums import CampusLocation, ItemCategory


@dataclass(frozen=True)
class CampusLocationInfo:
    """Coordinate and staffing metadata for a fixed campus location."""

    name: CampusLocation
    latitude: float
    longitude: float
    is_staffed: bool
    desk_hours: str


CAMPUS_LOCATIONS: dict[CampusLocation, CampusLocationInfo] = {
    CampusLocation.MAIN_GATE: CampusLocationInfo(
        name=CampusLocation.MAIN_GATE,
        latitude=12.9710,
        longitude=77.5930,
        is_staffed=True,
        desk_hours="24/7 Gatehouse Guard Desk",
    ),
    CampusLocation.LIBRARY: CampusLocationInfo(
        name=CampusLocation.LIBRARY,
        latitude=12.9722,
        longitude=77.5944,
        is_staffed=True,
        desk_hours="08:00–21:00 Central Library Help Desk",
    ),
    CampusLocation.CANTEEN: CampusLocationInfo(
        name=CampusLocation.CANTEEN,
        latitude=12.9718,
        longitude=77.5952,
        is_staffed=False,
        desk_hours="Unstaffed dining area",
    ),
    CampusLocation.AUDITORIUM: CampusLocationInfo(
        name=CampusLocation.AUDITORIUM,
        latitude=12.9728,
        longitude=77.5938,
        is_staffed=False,
        desk_hours="Event hours only",
    ),
    CampusLocation.ADMIN_BLOCK: CampusLocationInfo(
        name=CampusLocation.ADMIN_BLOCK,
        latitude=12.9715,
        longitude=77.5939,
        is_staffed=True,
        desk_hours="09:00–17:30 Reception Desk",
    ),
    CampusLocation.COMPUTER_LAB: CampusLocationInfo(
        name=CampusLocation.COMPUTER_LAB,
        latitude=12.9726,
        longitude=77.5950,
        is_staffed=True,
        desk_hours="08:30–20:00 Lab Assistant Desk",
    ),
    CampusLocation.SPORTS_GROUND: CampusLocationInfo(
        name=CampusLocation.SPORTS_GROUND,
        latitude=12.9735,
        longitude=77.5962,
        is_staffed=False,
        desk_hours="Open outdoor field",
    ),
    CampusLocation.HOSTEL_BLOCK_A: CampusLocationInfo(
        name=CampusLocation.HOSTEL_BLOCK_A,
        latitude=12.9704,
        longitude=77.5956,
        is_staffed=True,
        desk_hours="07:00–22:00 Warden Desk",
    ),
    CampusLocation.HOSTEL_BLOCK_B: CampusLocationInfo(
        name=CampusLocation.HOSTEL_BLOCK_B,
        latitude=12.9701,
        longitude=77.5965,
        is_staffed=True,
        desk_hours="07:00–22:00 Warden Desk",
    ),
    CampusLocation.PARKING_AREA: CampusLocationInfo(
        name=CampusLocation.PARKING_AREA,
        latitude=12.9708,
        longitude=77.5924,
        is_staffed=False,
        desk_hours="Unstaffed lot",
    ),
    CampusLocation.SECURITY_DESK: CampusLocationInfo(
        name=CampusLocation.SECURITY_DESK,
        latitude=12.9714,
        longitude=77.5935,
        is_staffed=True,
        desk_hours="24/7 Campus Security & Lost-Found Office",
    ),
}


COMPATIBLE_CATEGORIES: dict[ItemCategory, set[ItemCategory]] = {
    ItemCategory.ID_CARD: {ItemCategory.ID_CARD, ItemCategory.WALLET_PURSE},
    ItemCategory.ELECTRONICS: {ItemCategory.ELECTRONICS, ItemCategory.ACCESSORIES},
    ItemCategory.WALLET_PURSE: {ItemCategory.WALLET_PURSE, ItemCategory.ID_CARD, ItemCategory.BAGS},
    ItemCategory.BOOKS_NOTES: {ItemCategory.BOOKS_NOTES, ItemCategory.BAGS},
    ItemCategory.BAGS: {ItemCategory.BAGS, ItemCategory.WALLET_PURSE, ItemCategory.BOOKS_NOTES},
    ItemCategory.KEYS: {ItemCategory.KEYS, ItemCategory.ACCESSORIES},
    ItemCategory.BOTTLES: {ItemCategory.BOTTLES, ItemCategory.OTHER},
    ItemCategory.ACCESSORIES: {
        ItemCategory.ACCESSORIES,
        ItemCategory.ELECTRONICS,
        ItemCategory.KEYS,
    },
    ItemCategory.OTHER: set(ItemCategory),
}


@dataclass(frozen=True)
class MatchingWeights:
    """Weights for the pure candidate match scoring function."""

    embedding_similarity: float = 0.45
    attribute_overlap: float = 0.25
    time_proximity: float = 0.15
    location_proximity: float = 0.15


MATCHING_WEIGHTS = MatchingWeights()


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "The Lost & Found Detective"
    app_env: str = "development"
    deploy_target: Literal["cloudrun", "vercel"] = "cloudrun"
    log_level: str = "INFO"
    port: int = 8080
    cors_origins_raw: str = Field(
        default="http://localhost:8080,http://127.0.0.1:8080",
        alias="CORS_ORIGINS",
    )

    storage_backend: str = "memory"  # "memory", "gcp", or "supabase"
    supabase_url: str = ""
    supabase_service_role_key: str = ""
    supabase_storage_bucket: str = "item-images"
    google_cloud_project: str = ""
    google_cloud_location: str = "global"
    firestore_database: str = "(default)"
    gcs_bucket_name: str = ""
    gcp_wif_audience: str = ""
    gcp_service_account_email: str = ""
    google_service_account_json: str = ""

    use_vertex_ai: bool = False
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash"
    embedding_model: str = "gemini-embedding-001"
    embedding_dimensionality: int = 768
    gemini_timeout_seconds: float = Field(default=20.0, gt=0.0, le=120.0)

    token_pepper: str = "dev-local-pepper-change-in-production"
    rate_limit_reports_per_min: int = 15
    rate_limit_claims_per_min: int = 15

    max_upload_mb: int = Field(default=5, ge=1, le=20)
    match_threshold: float = 0.45
    max_time_window_days: int = 14
    max_distance_meters: float = 1500.0
    verification_confidence_threshold: float = 0.65
    max_claim_attempts: int = 3
    seed_demo_data: bool = True

    @property
    def max_upload_bytes(self) -> int:
        """Maximum allowed upload payload size in bytes."""
        return self.max_upload_mb * 1024 * 1024

    @property
    def cors_origins(self) -> list[str]:
        """Parse comma-separated CORS origins."""
        return [origin.strip() for origin in self.cors_origins_raw.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
