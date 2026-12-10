"""Agent 4: Notification Agent — pluggable channel interface for user alerts."""

from abc import ABC, abstractmethod
from datetime import UTC, datetime
from uuid import uuid4

from pydantic import BaseModel

from app.models import AgentLogEntry, NotificationRecord, NotificationType
from app.repositories.base import DataRepository


class NotificationChannel(ABC):
    """Pluggable delivery channel interface (in-app now, extensible to email/SMS)."""

    @abstractmethod
    def send(self, notification: NotificationRecord) -> NotificationRecord:
        """Deliver and/or persist a notification."""


class InAppNotificationChannel(NotificationChannel):
    """Stores notifications in DataRepository for retrieval via private report link."""

    def __init__(self, repo: DataRepository) -> None:
        self._repo = repo

    def send(self, notification: NotificationRecord) -> NotificationRecord:
        return self._repo.create_notification(notification)


class NotificationInput(BaseModel):
    """Typed input for creating a notification."""

    item_id: str
    notification_type: NotificationType
    title: str
    message: str
    related_id: str | None = None


class NotificationOutput(BaseModel):
    """Typed output after dispatching a notification."""

    notification: NotificationRecord
    log_entry: AgentLogEntry


class NotificationAgent:
    """Dispatches match, verification, pickup, and return alerts behind a channel interface."""

    NAME = "Notification Agent"

    def __init__(self, channel: NotificationChannel) -> None:
        self._channel = channel

    def notify(self, payload: NotificationInput) -> NotificationOutput:
        """Create and deliver a notification through the configured channel."""
        now = datetime.now(UTC)
        record = NotificationRecord(
            id=f"notif-{uuid4().hex[:12]}",
            item_id=payload.item_id,
            notification_type=payload.notification_type,
            title=payload.title,
            message=payload.message,
            related_id=payload.related_id,
            read=False,
            created_at=now,
        )
        saved = self._channel.send(record)
        log_entry = AgentLogEntry(
            timestamp=now,
            agent_name=self.NAME,
            action=f"notified_{payload.notification_type.value}",
            summary=f"{self.NAME}: sent '{payload.title}' notification.",
        )
        return NotificationOutput(notification=saved, log_entry=log_entry)
