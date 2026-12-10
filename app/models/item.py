"""Pydantic models for lost and found item reports and extracted attributes."""

from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.models.enums import CampusLocation, ItemCategory, ItemStatus, ReportType


class ExtractedPublicAttributes(BaseModel):
    """Non-sensitive attributes visible on public item pages and listings."""

    category: ItemCategory
    sub_type: str = Field(default="", max_length=80)
    colours: list[str] = Field(default_factory=list, max_length=10)
    brand: str | None = Field(default=None, max_length=80)
    material: str | None = Field(default=None, max_length=80)
    distinguishing_marks: list[str] = Field(default_factory=list, max_length=10)
    visible_text: str | None = Field(default=None, max_length=200)
    normalised_description: str = Field(default="", max_length=600)
    contains_personal_id: bool = False


class ExtractedPrivateDetails(BaseModel):
    """Sensitive attributes hidden from public views and used only for verification."""

    hidden_marks: list[str] = Field(default_factory=list, max_length=10)
    contents: list[str] = Field(default_factory=list, max_length=10)
    engraved_or_inner_text: str | None = Field(default=None, max_length=200)
    verification_facts: list[str] = Field(default_factory=list, max_length=10)


class AgentLogEntry(BaseModel):
    """Audit timeline entry emitted by an agent during item processing."""

    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    agent_name: str = Field(..., min_length=2, max_length=60)
    action: str = Field(..., min_length=2, max_length=80)
    summary: str = Field(..., min_length=2, max_length=400)


class ItemCreate(BaseModel):
    """Validated input schema for creating a lost or found report."""

    report_type: ReportType
    category: ItemCategory
    description: str = Field(..., min_length=10, max_length=1000)
    event_timestamp: datetime
    location: CampusLocation
    contact_name: str = Field(..., min_length=2, max_length=80)
    contact_email: EmailStr
    private_notes: str = Field(default="", max_length=500)

    @field_validator("description", "contact_name", "private_notes", mode="before")
    @classmethod
    def strip_text(cls, value: str) -> str:
        """Trim surrounding whitespace from text fields."""
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("event_timestamp")
    @classmethod
    def validate_not_in_future(cls, value: datetime) -> datetime:
        """Normalize timestamp to UTC and reject future timestamps."""
        normalized = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
        if normalized > datetime.now(UTC) + timedelta(seconds=10):
            raise ValueError("event_timestamp cannot be in the future")
        return normalized


class ItemRecord(BaseModel):
    """Internal persistence model for an item report (never exposed directly in APIs)."""

    id: str
    report_type: ReportType
    category: ItemCategory
    description: str
    private_notes: str = ""
    event_timestamp: datetime
    location: CampusLocation
    contact_name: str
    contact_email: str
    token_hash: str
    status: ItemStatus = ItemStatus.REPORTED
    public_attributes: ExtractedPublicAttributes
    private_details: ExtractedPrivateDetails = Field(default_factory=ExtractedPrivateDetails)
    embedding: list[float] = Field(default_factory=list)
    embedding_model: str = "fallback"
    embedding_dim: int = 0
    image_key: str | None = None
    blurred_image_key: str | None = None
    is_sensitive_id: bool = False
    agent_logs: list[AgentLogEntry] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ItemPublicResponse(BaseModel):
    """Strict public projection with private details, emails, and tokens stripped."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    report_type: ReportType
    category: ItemCategory
    description: str
    event_timestamp: datetime
    location: CampusLocation
    status: ItemStatus
    public_attributes: ExtractedPublicAttributes
    has_image: bool
    is_sensitive_id: bool
    image_url: str | None = None
    agent_logs: list[AgentLogEntry] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class ItemOwnerResponse(ItemPublicResponse):
    """Owner-authenticated projection (adds owner's own contact name and private notes)."""

    contact_name: str
    private_notes: str = ""


class ItemListResponse(BaseModel):
    """Paginated list of public item projections."""

    items: list[ItemPublicResponse]
    total: int
    page: int
    page_size: int


class ReportCreatedResponse(BaseModel):
    """Response returned upon submitting a new lost or found report."""

    item: ItemPublicResponse
    management_token: str
    management_url: str
    matches_found: int = 0


class StatusUpdateRequest(BaseModel):
    """Owner request to transition an item's status."""

    target_status: Literal["returned", "closed"]
