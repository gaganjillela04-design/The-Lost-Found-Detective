"""Pydantic models for in-app notifications."""

from datetime import UTC, datetime

from pydantic import BaseModel, Field

from app.models.enums import NotificationType


class NotificationRecord(BaseModel):
    """Stored notification tied to a specific item report."""

    id: str
    item_id: str
    notification_type: NotificationType
    title: str = Field(..., min_length=2, max_length=120)
    message: str = Field(..., min_length=2, max_length=500)
    related_id: str | None = None
    read: bool = False
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class NotificationListResponse(BaseModel):
    """Owner-scoped list of notifications."""

    item_id: str
    notifications: list[NotificationRecord]
    unread_count: int
