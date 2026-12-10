"""Agent 3: Verification Agent — private-detail ownership questions & evaluation."""

from datetime import UTC, datetime
from uuid import uuid4

from pydantic import BaseModel

from app.config import Settings
from app.models import (
    AgentLogEntry,
    ClaimRecord,
    ClaimStatus,
    ItemRecord,
    VerificationQuestion,
)
from app.services.gemini_client import GeminiService


class VerificationQuestionInput(BaseModel):
    """Typed input for generating ownership verification questions."""

    match_id: str
    lost_item: ItemRecord
    found_item: ItemRecord


class VerificationQuestionOutput(BaseModel):
    """Typed output containing a newly initiated verification claim."""

    claim: ClaimRecord
    log_entry: AgentLogEntry


class VerificationEvalInput(BaseModel):
    """Typed input for evaluating a claimant's 3 answers."""

    claim: ClaimRecord
    found_item: ItemRecord
    answers: list[str]


class VerificationEvalOutput(BaseModel):
    """Typed output after evaluating ownership verification answers."""

    claim: ClaimRecord
    approved: bool
    locked_for_manual_review: bool
    log_entry: AgentLogEntry


class VerificationAgent:
    """Generates 3 non-leaking questions from private details and enforces max 3 attempts."""

    NAME = "Verification Agent"

    def __init__(self, gemini: GeminiService, settings: Settings) -> None:
        self._gemini = gemini
        self._settings = settings

    def generate_questions(self, payload: VerificationQuestionInput) -> VerificationQuestionOutput:
        """Create 3 ownership questions from the found item's private details."""
        questions, _ = self._gemini.generate_verification_questions(
            public_attributes=payload.found_item.public_attributes,
            private_details=payload.found_item.private_details,
            private_notes=payload.found_item.private_notes,
        )
        now = datetime.now(UTC)
        claim = ClaimRecord(
            id=f"claim-{uuid4().hex[:12]}",
            match_id=payload.match_id,
            lost_item_id=payload.lost_item.id,
            found_item_id=payload.found_item.id,
            questions=questions,
            attempts_used=0,
            status=ClaimStatus.AWAITING_ANSWERS,
            created_at=now,
            updated_at=now,
        )
        log_entry = AgentLogEntry(
            timestamp=now,
            agent_name=self.NAME,
            action="questions_generated",
            summary=(
                f"{self.NAME}: generated 3 ownership verification questions for "
                f"match {payload.match_id} without revealing private details."
            ),
        )
        return VerificationQuestionOutput(claim=claim, log_entry=log_entry)

    @staticmethod
    def _deterministic_sanity_check(
        questions: list[VerificationQuestion],
        answers: list[str],
    ) -> bool:
        """Reject trivially invalid answers (too short or echoing the question verbatim)."""
        for q, ans in zip(questions, answers, strict=True):
            cleaned = ans.strip().lower()
            if len(cleaned) < 2:
                return False
            if cleaned == q.question.strip().lower():
                return False
        return True

    def evaluate_answers(self, payload: VerificationEvalInput) -> VerificationEvalOutput:
        """Evaluate answers with Gemini + deterministic checks; lock after 3 failed attempts."""
        claim = payload.claim
        if claim.status == ClaimStatus.LOCKED_MANUAL_REVIEW:
            raise ValueError("Claim is locked for manual review at the Security Desk.")
        if claim.status == ClaimStatus.VERIFIED:
            raise ValueError("Claim has already been verified.")
        if claim.attempts_used >= self._settings.max_claim_attempts:
            raise ValueError("Maximum verification attempts exceeded.")

        sanity_ok = self._deterministic_sanity_check(claim.questions, payload.answers)
        if not sanity_ok:
            verdicts = [False, False, False]
            confidence = 0.0
            rationale = "Answers failed deterministic completeness check."
        else:
            verdicts, confidence, rationale, _ = self._gemini.evaluate_verification_answers(
                questions=claim.questions,
                answers=payload.answers,
                private_details=payload.found_item.private_details,
                private_notes=payload.found_item.private_notes,
            )

        attempts_used = claim.attempts_used + 1
        passed_verdicts = sum(1 for v in verdicts if v)
        approved = (
            sanity_ok
            and confidence >= self._settings.verification_confidence_threshold
            and passed_verdicts >= 2
        )

        locked = False
        if approved:
            new_status = ClaimStatus.VERIFIED
        elif attempts_used >= self._settings.max_claim_attempts:
            new_status = ClaimStatus.LOCKED_MANUAL_REVIEW
            locked = True
        else:
            new_status = ClaimStatus.REJECTED

        now = datetime.now(UTC)
        updated_claim = claim.model_copy(
            update={
                "attempts_used": attempts_used,
                "status": new_status,
                "last_confidence": round(confidence, 3),
                "last_verdicts": verdicts,
                "last_feedback": rationale,
                "updated_at": now,
            }
        )

        if approved:
            summary = (
                f"{self.NAME}: ownership verified (confidence {confidence:.2f}, "
                f"{passed_verdicts}/3 checks passed)."
            )
        elif locked:
            summary = (
                f"{self.NAME}: attempt {attempts_used}/3 failed; claim locked and flagged "
                f"for manual review at the Security Desk."
            )
        else:
            summary = (
                f"{self.NAME}: attempt {attempts_used}/3 rejected "
                f"(confidence {confidence:.2f}); {3 - attempts_used} attempt(s) remaining."
            )

        log_entry = AgentLogEntry(
            timestamp=now,
            agent_name=self.NAME,
            action="answers_evaluated",
            summary=summary,
        )
        return VerificationEvalOutput(
            claim=updated_claim,
            approved=approved,
            locked_for_manual_review=locked,
            log_entry=log_entry,
        )
