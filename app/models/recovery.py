"""Pydantic models for recovery coordination and pickup plans."""

from datetime import UTC, datetime

from pydantic import BaseModel, Field

from app.models.enums import CampusLocation


class PickupPlan(BaseModel):
    """Recovery instructions and one-time pickup code issued after verification."""

    location: CampusLocation
    desk_hours: str
    location_instructions: str
    pickup_code: str = Field(..., min_length=6, max_length=24)
    scheduled_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
