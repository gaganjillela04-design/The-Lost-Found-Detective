"""Pydantic models for autonomous candidate matching and score breakdowns."""

from datetime import UTC, datetime

from pydantic import BaseModel, Field

from app.models.enums import CampusLocation, ItemCategory


class MatchScoreBreakdown(BaseModel):
    """Detailed component scores produced by the pure matching scorer."""

    embedding_similarity: float = Field(..., ge=0.0, le=1.0)
    embedding_source: str = "stored_cosine"
    attribute_overlap: float = Field(..., ge=0.0, le=1.0)
    time_proximity: float = Field(..., ge=0.0, le=1.0)
    location_proximity: float = Field(..., ge=0.0, le=1.0)
    total_score: float = Field(..., ge=0.0, le=1.0)
    distance_meters: float = Field(..., ge=0.0)
    time_diff_hours: float = Field(..., ge=0.0)


class MatchRecord(BaseModel):
    """Stored match connecting a lost report and a found report."""

    id: str
    lost_item_id: str
    found_item_id: str
    score: float = Field(..., ge=0.0, le=1.0)
    breakdown: MatchScoreBreakdown
    explanation: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class MatchPublicView(BaseModel):
    """Safe match view presented on report detail pages and APIs."""

    id: str
    lost_item_id: str
    found_item_id: str
    counterpart_id: str
    counterpart_category: ItemCategory
    counterpart_location: CampusLocation
    counterpart_description: str
    counterpart_image_url: str | None = None
    counterpart_is_sensitive_id: bool = False
    score: float
    breakdown: MatchScoreBreakdown
    explanation: str
    created_at: datetime
