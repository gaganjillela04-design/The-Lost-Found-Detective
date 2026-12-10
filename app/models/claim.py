"""Pydantic models for ownership verification claims and evaluations."""

from datetime import UTC, datetime

from pydantic import BaseModel, Field, field_validator

from app.models.enums import ClaimStatus
from app.models.recovery import PickupPlan


class VerificationQuestion(BaseModel):
    """Single ownership question shown to the claimant (never contains answers)."""

    index: int = Field(..., ge=1, le=3)
    question: str = Field(..., min_length=5, max_length=300)


class ClaimRecord(BaseModel):
    """Stored ownership verification claim between a lost report and a found report."""

    id: str
    match_id: str
    lost_item_id: str
    found_item_id: str
    questions: list[VerificationQuestion]
    attempts_used: int = Field(default=0, ge=0, le=3)
    status: ClaimStatus = ClaimStatus.AWAITING_ANSWERS
    last_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    last_verdicts: list[bool] = Field(default_factory=list)
    last_feedback: str = ""
    pickup_plan: PickupPlan | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ClaimPublicResponse(BaseModel):
    """Claim response returned to the authenticated lost-item owner."""

    id: str
    match_id: str
    lost_item_id: str
    found_item_id: str
    questions: list[VerificationQuestion]
    attempts_used: int
    attempts_remaining: int
    status: ClaimStatus
    last_confidence: float | None = None
    last_verdicts: list[bool] = Field(default_factory=list)
    last_feedback: str = ""
    pickup_plan: PickupPlan | None = None


class ClaimVerifyRequest(BaseModel):
    """Answers submitted by the claimant for the 3 verification questions."""

    answers: list[str] = Field(..., min_length=3, max_length=3)

    @field_validator("answers")
    @classmethod
    def validate_answers_non_empty(cls, answers: list[str]) -> list[str]:
        """Ensure each submitted answer is non-empty and within length bounds."""
        cleaned: list[str] = []
        for ans in answers:
            trimmed = ans.strip()
            if not trimmed:
                raise ValueError("All 3 verification answers must be non-empty")
            if len(trimmed) > 300:
                raise ValueError("Each verification answer must be at most 300 characters")
            cleaned.append(trimmed)
        return cleaned
