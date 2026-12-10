"""Phase 3 unit tests: Recovery Coordinator state machine transitions."""

import pytest

from app.agents.recovery_agent import InvalidStatusTransitionError, validate_status_transition
from app.models import ItemStatus


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (ItemStatus.REPORTED, ItemStatus.MATCHED),
        (ItemStatus.MATCHED, ItemStatus.CLAIMED),
        (ItemStatus.CLAIMED, ItemStatus.VERIFIED),
        (ItemStatus.VERIFIED, ItemStatus.PICKUP_SCHEDULED),
        (ItemStatus.PICKUP_SCHEDULED, ItemStatus.RETURNED),
        (ItemStatus.REPORTED, ItemStatus.CLOSED),
        (ItemStatus.MATCHED, ItemStatus.EXPIRED),
        (ItemStatus.CLAIMED, ItemStatus.MATCHED),
    ],
)
def test_valid_status_transitions_succeed(current: ItemStatus, target: ItemStatus) -> None:
    """Valid lifecycle transitions return the expected target status."""
    assert validate_status_transition(current, target) == target


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (ItemStatus.REPORTED, ItemStatus.VERIFIED),
        (ItemStatus.REPORTED, ItemStatus.RETURNED),
        (ItemStatus.MATCHED, ItemStatus.PICKUP_SCHEDULED),
        (ItemStatus.CLAIMED, ItemStatus.RETURNED),
        (ItemStatus.RETURNED, ItemStatus.REPORTED),
        (ItemStatus.RETURNED, ItemStatus.CLOSED),
        (ItemStatus.CLOSED, ItemStatus.MATCHED),
        (ItemStatus.EXPIRED, ItemStatus.CLAIMED),
    ],
)
def test_invalid_status_transitions_raise(current: ItemStatus, target: ItemStatus) -> None:
    """Illegal state jumps and transitions out of terminal states must be rejected."""
    with pytest.raises(InvalidStatusTransitionError):
        validate_status_transition(current, target)
