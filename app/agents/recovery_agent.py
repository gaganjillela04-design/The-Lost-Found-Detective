"""Agent 5: Recovery Coordinator Agent — pickup scheduling and strict state machine."""

import secrets
from datetime import UTC, datetime

from pydantic import BaseModel

from app.agents.matching_agent import haversine_meters
from app.config import CAMPUS_LOCATIONS
from app.models import (
    AgentLogEntry,
    CampusLocation,
    ItemRecord,
    ItemStatus,
    PickupPlan,
)


class InvalidStatusTransitionError(ValueError):
    """Raised when attempting an illegal item lifecycle state transition."""


VALID_TRANSITIONS: dict[ItemStatus, frozenset[ItemStatus]] = {
    ItemStatus.REPORTED: frozenset(
        {ItemStatus.MATCHED, ItemStatus.CLAIMED, ItemStatus.CLOSED, ItemStatus.EXPIRED}
    ),
    ItemStatus.MATCHED: frozenset(
        {ItemStatus.CLAIMED, ItemStatus.CLOSED, ItemStatus.EXPIRED}
    ),
    ItemStatus.CLAIMED: frozenset(
        {ItemStatus.VERIFIED, ItemStatus.MATCHED, ItemStatus.CLOSED, ItemStatus.EXPIRED}
    ),
    ItemStatus.VERIFIED: frozenset({ItemStatus.PICKUP_SCHEDULED, ItemStatus.CLOSED}),
    ItemStatus.PICKUP_SCHEDULED: frozenset({ItemStatus.RETURNED, ItemStatus.CLOSED}),
    ItemStatus.RETURNED: frozenset(),
    ItemStatus.CLOSED: frozenset(),
    ItemStatus.EXPIRED: frozenset(),
}


def validate_status_transition(current: ItemStatus, target: ItemStatus) -> ItemStatus:
    """Enforce valid lifecycle transitions and reject invalid ones."""
    if current == target:
        return target
    allowed = VALID_TRANSITIONS.get(current, frozenset())
    if target not in allowed:
        raise InvalidStatusTransitionError(
            f"Invalid status transition from '{current.value}' to '{target.value}'."
        )
    return target


class RecoveryInput(BaseModel):
    """Typed input for arranging an item recovery pickup."""

    lost_item: ItemRecord
    found_item: ItemRecord


class RecoveryOutput(BaseModel):
    """Typed output containing the pickup plan and agent log."""

    pickup_plan: PickupPlan
    log_entry: AgentLogEntry


class RecoveryCoordinatorAgent:
    """Selects a staffed campus pickup desk, issues a one-time code, and enforces states."""

    NAME = "Recovery Coordinator Agent"

    @staticmethod
    def transition_status(current: ItemStatus, target: ItemStatus) -> ItemStatus:
        """Validate and return the next ItemStatus."""
        return validate_status_transition(current, target)

    @staticmethod
    def _choose_pickup_location(found_item: ItemRecord) -> CampusLocation:
        """Choose Security Desk for IDs, or nearest staffed campus desk to found location."""
        if found_item.is_sensitive_id:
            return CampusLocation.SECURITY_DESK

        found_info = CAMPUS_LOCATIONS[found_item.location]
        if found_info.is_staffed:
            return found_item.location

        staffed_options = [info for info in CAMPUS_LOCATIONS.values() if info.is_staffed]
        nearest = min(
            staffed_options,
            key=lambda info: haversine_meters(
                found_info.latitude,
                found_info.longitude,
                info.latitude,
                info.longitude,
            ),
        )
        return nearest.name

    @staticmethod
    def _generate_pickup_code() -> str:
        alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
        suffix = "".join(secrets.choice(alphabet) for _ in range(6))
        return f"LFD-{suffix}"

    def arrange_pickup(self, payload: RecoveryInput) -> RecoveryOutput:
        """Generate a staffed pickup location and one-time pickup code."""
        desk = self._choose_pickup_location(payload.found_item)
        desk_info = CAMPUS_LOCATIONS[desk]
        code = self._generate_pickup_code()
        now = datetime.now(UTC)

        plan = PickupPlan(
            location=desk,
            desk_hours=desk_info.desk_hours,
            location_instructions=(
                f"Present one-time code {code} and a campus photo ID at {desk.value} "
                f"({desk_info.desk_hours})."
            ),
            pickup_code=code,
            scheduled_at=now,
        )
        log_entry = AgentLogEntry(
            timestamp=now,
            agent_name=self.NAME,
            action="pickup_scheduled",
            summary=(
                f"{self.NAME}: scheduled handoff at {desk.value} with one-time pickup code."
            ),
        )
        return RecoveryOutput(pickup_plan=plan, log_entry=log_entry)
