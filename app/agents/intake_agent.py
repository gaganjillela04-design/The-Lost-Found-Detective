"""Agent 1: Intake Agent — multimodal attribute extraction, ID blurring, and embedding."""

from datetime import UTC, datetime
from uuid import uuid4

from pydantic import BaseModel, Field

from app.config import Settings
from app.models import (
    AgentLogEntry,
    ExtractedPrivateDetails,
    ItemCreate,
    ItemRecord,
    ItemStatus,
    ReportType,
)
from app.repositories.base import ImageStorage
from app.services.gemini_client import GeminiService
from app.services.image_service import ImageValidationError, process_uploaded_image
from app.services.security import generate_management_token, hash_token


class IntakeInput(BaseModel):
    """Typed input for the Intake Agent."""

    report: ItemCreate
    image_bytes: bytes | None = None
    require_photo: bool = False


class IntakeOutput(BaseModel):
    """Typed output produced by the Intake Agent."""

    item: ItemRecord
    management_token: str
    used_gemini_vision: bool
    used_gemini_embedding: bool
    log_entry: AgentLogEntry = Field(...)


class IntakeAgent:
    """Extracts public/private item attributes, blurs sensitive IDs, and embeds once."""

    NAME = "Intake Agent"

    def __init__(
        self,
        gemini: GeminiService,
        image_storage: ImageStorage,
        settings: Settings,
    ) -> None:
        self._gemini = gemini
        self._storage = image_storage
        self._settings = settings

    def run(self, payload: IntakeInput) -> IntakeOutput:
        """Process a newly submitted lost or found report."""
        report = payload.report
        if payload.require_photo and not payload.image_bytes:
            raise ImageValidationError("A photo is required when submitting a found item report.")

        processed_img = None
        if payload.image_bytes is not None:
            processed_img = process_uploaded_image(
                payload.image_bytes,
                max_bytes=self._settings.max_upload_bytes,
            )

        public_attrs, private_details, used_gemini_vision = self._gemini.extract_item_attributes(
            report_type=report.report_type,
            category=report.category,
            description=report.description,
            private_notes=report.private_notes,
            image_bytes=processed_img.sanitized_bytes if processed_img else None,
            image_mime_type=processed_img.content_type if processed_img else None,
        )

        # Ensure category enum remains consistent with report category when fallback runs
        is_sensitive_id = public_attrs.contains_personal_id or (
            report.category.value == "ID Card"
        )
        if is_sensitive_id and not public_attrs.contains_personal_id:
            public_attrs = public_attrs.model_copy(update={"contains_personal_id": True})

        item_id = f"rep-{uuid4().hex[:12]}"
        image_key: str | None = None
        blurred_key: str | None = None

        if processed_img is not None:
            ext = processed_img.content_type.split("/")[-1]
            image_key = f"items/{item_id}/original.{ext}"
            self._storage.put_bytes(
                image_key,
                processed_img.sanitized_bytes,
                processed_img.content_type,
            )
            if is_sensitive_id:
                blurred_key = f"items/{item_id}/blurred.{ext}"
                self._storage.put_bytes(
                    blurred_key,
                    processed_img.blurred_bytes,
                    processed_img.content_type,
                )

        embed_text = (
            f"{public_attrs.category.value} "
            f"{' '.join(public_attrs.colours)} "
            f"{public_attrs.brand or ''} "
            f"{public_attrs.material or ''} "
            f"{public_attrs.normalised_description}"
        ).strip()
        embedding, used_gemini_embedding = self._gemini.compute_embedding(embed_text)

        token = generate_management_token()
        token_hash = hash_token(token, self._settings.token_pepper)

        colours_text = ", ".join(public_attrs.colours) if public_attrs.colours else "unspecified"
        brand_text = public_attrs.brand or "unbranded"
        blur_note = "; blurred thumbnail generated for ID privacy" if blurred_key else ""
        log_entry = AgentLogEntry(
            timestamp=datetime.now(UTC),
            agent_name=self.NAME,
            action="attributes_extracted",
            summary=(
                f"{self.NAME}: detected category {public_attrs.category.value}, "
                f"colour {colours_text}, brand {brand_text}{blur_note}."
            ),
        )

        # For lost reports, keep private_details empty unless user provided private notes
        if report.report_type == ReportType.LOST and not report.private_notes:
            private_details = ExtractedPrivateDetails()

        now = datetime.now(UTC)
        item = ItemRecord(
            id=item_id,
            report_type=report.report_type,
            category=report.category,
            description=report.description,
            private_notes=report.private_notes,
            event_timestamp=report.event_timestamp,
            location=report.location,
            contact_name=report.contact_name,
            contact_email=str(report.contact_email),
            token_hash=token_hash,
            status=ItemStatus.REPORTED,
            public_attributes=public_attrs,
            private_details=private_details,
            embedding=embedding,
            embedding_model=(
                self._settings.embedding_model if used_gemini_embedding else "fallback"
            ),
            embedding_dim=len(embedding),
            image_key=image_key,
            blurred_image_key=blurred_key,
            is_sensitive_id=is_sensitive_id,
            agent_logs=[log_entry],
            created_at=now,
            updated_at=now,
        )

        return IntakeOutput(
            item=item,
            management_token=token,
            used_gemini_vision=used_gemini_vision,
            used_gemini_embedding=used_gemini_embedding,
            log_entry=log_entry,
        )
