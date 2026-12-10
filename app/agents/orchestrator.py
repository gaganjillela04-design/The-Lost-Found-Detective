"""Shared multi-agent orchestrator coordinating all five agents."""

from datetime import UTC, datetime

from app.agents.intake_agent import IntakeAgent, IntakeInput
from app.agents.matching_agent import MatchingAgent, MatchingInput
from app.agents.notification_agent import (
    InAppNotificationChannel,
    NotificationAgent,
    NotificationInput,
)
from app.agents.recovery_agent import RecoveryCoordinatorAgent, RecoveryInput
from app.agents.verification_agent import (
    VerificationAgent,
    VerificationEvalInput,
    VerificationQuestionInput,
)
from app.config import COMPATIBLE_CATEGORIES, Settings
from app.models import (
    AgentLogEntry,
    ClaimRecord,
    ItemCreate,
    ItemRecord,
    ItemStatus,
    MatchRecord,
    NotificationType,
    ReportType,
)
from app.repositories.base import DataRepository, ImageStorage
from app.services.gemini_client import GeminiService


class AgentOrchestrator:
    """Coordinates Intake, Matching, Verification, Notification, and Recovery agents."""

    def __init__(
        self,
        repo: DataRepository,
        image_storage: ImageStorage,
        gemini: GeminiService,
        settings: Settings,
    ) -> None:
        self._repo = repo
        self._settings = settings
        self.intake = IntakeAgent(gemini=gemini, image_storage=image_storage, settings=settings)
        self.matching = MatchingAgent(settings=settings, gemini=gemini)
        self.verification = VerificationAgent(gemini=gemini, settings=settings)
        self.notification = NotificationAgent(channel=InAppNotificationChannel(repo))
        self.recovery = RecoveryCoordinatorAgent()

    def _append_log(self, item: ItemRecord, entry: AgentLogEntry) -> ItemRecord:
        updated = item.model_copy(
            update={
                "agent_logs": [*item.agent_logs, entry],
                "updated_at": datetime.now(UTC),
            }
        )
        return self._repo.update_item(updated)

    def submit_report(
        self,
        report: ItemCreate,
        *,
        image_bytes: bytes | None = None,
        require_photo: bool = False,
    ) -> tuple[ItemRecord, str, list[MatchRecord]]:
        """Run Intake Agent, persist item, and run Matching + Notification synchronously."""
        intake_out = self.intake.run(
            IntakeInput(
                report=report,
                image_bytes=image_bytes,
                require_photo=require_photo,
            )
        )
        saved_item = self._repo.create_item(intake_out.item)

        opposite_type = (
            ReportType.FOUND if saved_item.report_type == ReportType.LOST else ReportType.LOST
        )
        compatible_cats = COMPATIBLE_CATEGORIES.get(saved_item.category, {saved_item.category})
        candidates = self._repo.list_candidate_items(
            report_type=opposite_type,
            categories=compatible_cats,
        )

        match_out = self.matching.run(
            MatchingInput(target_item=saved_item, candidates=candidates)
        )
        for upgraded in match_out.upgraded_items:
            self._repo.update_item(upgraded)
        saved_item = self._append_log(saved_item, match_out.log_entry)

        persisted_matches: list[MatchRecord] = []
        for match in match_out.matches:
            saved_match = self._repo.create_match(match)
            persisted_matches.append(saved_match)

            lost_item = self._repo.get_item(saved_match.lost_item_id)
            found_item = self._repo.get_item(saved_match.found_item_id)
            if not lost_item or not found_item:
                continue

            if lost_item.status == ItemStatus.REPORTED:
                next_status = self.recovery.transition_status(lost_item.status, ItemStatus.MATCHED)
                lost_item = self._repo.update_item(
                    lost_item.model_copy(update={"status": next_status})
                )
            if found_item.status == ItemStatus.REPORTED:
                next_status = self.recovery.transition_status(found_item.status, ItemStatus.MATCHED)
                found_item = self._repo.update_item(
                    found_item.model_copy(update={"status": next_status})
                )

            lost_notif = self.notification.notify(
                NotificationInput(
                    item_id=lost_item.id,
                    notification_type=NotificationType.MATCH_FOUND,
                    title="Possible match found for your lost item",
                    message=(
                        f"Score {saved_match.score:.0%}: {saved_match.explanation}. "
                        "Review the match and answer verification questions to claim."
                    ),
                    related_id=saved_match.id,
                )
            )
            found_notif = self.notification.notify(
                NotificationInput(
                    item_id=found_item.id,
                    notification_type=NotificationType.MATCH_FOUND,
                    title="Possible owner report matched",
                    message=(
                        f"A lost report matched your found item ({saved_match.score:.0%}): "
                        f"{saved_match.explanation}."
                    ),
                    related_id=saved_match.id,
                )
            )
            self._append_log(lost_item, lost_notif.log_entry)
            self._append_log(found_item, found_notif.log_entry)

        refreshed = self._repo.get_item(saved_item.id) or saved_item
        return refreshed, intake_out.management_token, persisted_matches

    def initiate_claim(self, match_id: str) -> ClaimRecord:
        """Start or resume ownership verification for a match."""
        existing = self._repo.get_claim_by_match(match_id)
        if existing is not None:
            return existing

        match = self._repo.get_match(match_id)
        if not match:
            raise ValueError("Match not found.")

        lost_item = self._repo.get_item(match.lost_item_id)
        found_item = self._repo.get_item(match.found_item_id)
        if not lost_item or not found_item:
            raise ValueError("Matched items no longer exist.")

        q_out = self.verification.generate_questions(
            VerificationQuestionInput(
                match_id=match.id,
                lost_item=lost_item,
                found_item=found_item,
            )
        )
        saved_claim = self._repo.create_claim(q_out.claim)

        if lost_item.status in {ItemStatus.REPORTED, ItemStatus.MATCHED}:
            lost_item = self._repo.update_item(
                lost_item.model_copy(
                    update={
                        "status": self.recovery.transition_status(
                            lost_item.status, ItemStatus.CLAIMED
                        )
                    }
                )
            )
        if found_item.status in {ItemStatus.REPORTED, ItemStatus.MATCHED}:
            found_item = self._repo.update_item(
                found_item.model_copy(
                    update={
                        "status": self.recovery.transition_status(
                            found_item.status, ItemStatus.CLAIMED
                        )
                    }
                )
            )

        lost_notif = self.notification.notify(
            NotificationInput(
                item_id=lost_item.id,
                notification_type=NotificationType.VERIFICATION_WAITING,
                title="Ownership verification questions ready",
                message="Answer the 3 verification questions to confirm this item is yours.",
                related_id=saved_claim.id,
            )
        )
        self._append_log(lost_item, q_out.log_entry)
        self._append_log(lost_item, lost_notif.log_entry)
        self._append_log(found_item, q_out.log_entry)
        return saved_claim

    def submit_verification_answers(self, claim_id: str, answers: list[str]) -> ClaimRecord:
        """Evaluate claimant answers and trigger pickup arrangement upon verification."""
        claim = self._repo.get_claim(claim_id)
        if not claim:
            raise ValueError("Claim not found.")

        lost_item = self._repo.get_item(claim.lost_item_id)
        found_item = self._repo.get_item(claim.found_item_id)
        if not lost_item or not found_item:
            raise ValueError("Associated items not found.")

        eval_out = self.verification.evaluate_answers(
            VerificationEvalInput(claim=claim, found_item=found_item, answers=answers)
        )
        updated_claim = eval_out.claim

        if eval_out.approved:
            if lost_item.status == ItemStatus.CLAIMED:
                lost_item = self._repo.update_item(
                    lost_item.model_copy(
                        update={
                            "status": self.recovery.transition_status(
                                lost_item.status, ItemStatus.VERIFIED
                            )
                        }
                    )
                )
            if found_item.status == ItemStatus.CLAIMED:
                found_item = self._repo.update_item(
                    found_item.model_copy(
                        update={
                            "status": self.recovery.transition_status(
                                found_item.status, ItemStatus.VERIFIED
                            )
                        }
                    )
                )

            rec_out = self.recovery.arrange_pickup(
                RecoveryInput(lost_item=lost_item, found_item=found_item)
            )
            updated_claim = updated_claim.model_copy(
                update={"pickup_plan": rec_out.pickup_plan}
            )
            self._repo.update_claim(updated_claim)

            lost_item = self._repo.update_item(
                lost_item.model_copy(
                    update={
                        "status": self.recovery.transition_status(
                            lost_item.status, ItemStatus.PICKUP_SCHEDULED
                        )
                    }
                )
            )
            found_item = self._repo.update_item(
                found_item.model_copy(
                    update={
                        "status": self.recovery.transition_status(
                            found_item.status, ItemStatus.PICKUP_SCHEDULED
                        )
                    }
                )
            )

            self._append_log(lost_item, eval_out.log_entry)
            self._append_log(found_item, eval_out.log_entry)
            lost_item = self._repo.get_item(lost_item.id) or lost_item
            found_item = self._repo.get_item(found_item.id) or found_item
            self._append_log(lost_item, rec_out.log_entry)
            self._append_log(found_item, rec_out.log_entry)

            for item_target in (lost_item, found_item):
                self.notification.notify(
                    NotificationInput(
                        item_id=item_target.id,
                        notification_type=NotificationType.VERIFIED,
                        title="Ownership verified",
                        message="Ownership verification succeeded.",
                        related_id=updated_claim.id,
                    )
                )
                self.notification.notify(
                    NotificationInput(
                        item_id=item_target.id,
                        notification_type=NotificationType.PICKUP_ARRANGED,
                        title="Pickup arranged",
                        message=(
                            f"Meet/collect at {rec_out.pickup_plan.location.value} "
                            f"using one-time code {rec_out.pickup_plan.pickup_code}."
                        ),
                        related_id=updated_claim.id,
                    )
                )
        else:
            self._repo.update_claim(updated_claim)
            self._append_log(lost_item, eval_out.log_entry)
            self._append_log(found_item, eval_out.log_entry)
            if eval_out.locked_for_manual_review:
                for item_target in (lost_item, found_item):
                    self.notification.notify(
                        NotificationInput(
                            item_id=item_target.id,
                            notification_type=NotificationType.MANUAL_REVIEW,
                            title="Claim locked for Security Desk review",
                            message=(
                                "Maximum 3 verification attempts reached. "
                                "Please visit the Campus Security Desk with ID."
                            ),
                            related_id=updated_claim.id,
                        )
                    )

        return updated_claim

    def transition_item_status(self, item_id: str, target_status: ItemStatus) -> ItemRecord:
        """Transition item status via RecoveryCoordinatorAgent and emit return alerts."""
        item = self._repo.get_item(item_id)
        if not item:
            raise ValueError("Item not found.")

        next_status = self.recovery.transition_status(item.status, target_status)
        log_entry = AgentLogEntry(
            timestamp=datetime.now(UTC),
            agent_name=self.recovery.NAME,
            action=f"status_{next_status.value}",
            summary=f"{self.recovery.NAME}: item status updated to '{next_status.value}'.",
        )
        updated = self._repo.update_item(
            item.model_copy(
                update={
                    "status": next_status,
                    "agent_logs": [*item.agent_logs, log_entry],
                    "updated_at": datetime.now(UTC),
                }
            )
        )

        if next_status == ItemStatus.RETURNED:
            self.notification.notify(
                NotificationInput(
                    item_id=updated.id,
                    notification_type=NotificationType.RETURNED,
                    title="Item marked as returned",
                    message="Recovery completed! Thank you for using The Lost & Found Detective.",
                    related_id=updated.id,
                )
            )
            for match in self._repo.list_matches_for_item(updated.id):
                counterpart_id = (
                    match.found_item_id
                    if match.lost_item_id == updated.id
                    else match.lost_item_id
                )
                counterpart = self._repo.get_item(counterpart_id)
                if counterpart and counterpart.status == ItemStatus.PICKUP_SCHEDULED:
                    self._repo.update_item(
                        counterpart.model_copy(
                            update={
                                "status": ItemStatus.RETURNED,
                                "agent_logs": [*counterpart.agent_logs, log_entry],
                                "updated_at": datetime.now(UTC),
                            }
                        )
                    )
                    self.notification.notify(
                        NotificationInput(
                            item_id=counterpart.id,
                            notification_type=NotificationType.RETURNED,
                            title="Item marked as returned",
                            message="The matched item has been confirmed returned to its owner.",
                            related_id=counterpart.id,
                        )
                    )
        return updated
