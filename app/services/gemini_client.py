"""Google Gemini wrapper (google-genai SDK) with structured schemas and offline fallbacks."""

import hashlib
import math
import re
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, TypeVar

from pydantic import BaseModel, Field

from app.config import Settings
from app.logging_config import get_logger
from app.models import (
    ExtractedPrivateDetails,
    ExtractedPublicAttributes,
    ItemCategory,
    ReportType,
    VerificationQuestion,
)
from app.services.security import frame_untrusted_user_data

logger = get_logger(__name__)
_T = TypeVar("_T")
_GENAI_CLIENT_LOCK = threading.Lock()
_GENAI_CLIENT_CACHE: dict[tuple[Any, ...], Any] = {}

COMMON_COLOURS = (
    "black",
    "white",
    "brown",
    "blue",
    "navy",
    "red",
    "green",
    "grey",
    "gray",
    "silver",
    "gold",
    "yellow",
    "pink",
    "purple",
    "orange",
    "beige",
    "tan",
)
COMMON_BRANDS = (
    "fossil",
    "apple",
    "samsung",
    "sony",
    "dell",
    "hp",
    "lenovo",
    "asus",
    "oneplus",
    "xiaomi",
    "hydroflask",
    "milton",
    "cello",
    "wildcraft",
    "nike",
    "adidas",
    "puma",
    "casio",
    "titan",
    "ray-ban",
    "jbl",
    "boat",
    "anker",
    "logitech",
)
COMMON_MATERIALS = (
    "leather",
    "plastic",
    "metal",
    "steel",
    "stainless steel",
    "canvas",
    "nylon",
    "denim",
    "glass",
    "silicone",
    "wood",
    "fabric",
    "paper",
)
ID_KEYWORDS = (
    "id card",
    "student id",
    "identity card",
    "aadhaar",
    "passport",
    "driver",
    "license",
    "licence",
    "roll no",
    "roll number",
    "matric",
    "badge",
)


class IntakeExtractionSchema(BaseModel):
    """Structured JSON schema returned by Gemini during Intake."""

    category: ItemCategory
    sub_type: str = Field(default="", max_length=80)
    colours: list[str] = Field(default_factory=list, max_length=6)
    brand: str | None = Field(default=None, max_length=60)
    material: str | None = Field(default=None, max_length=60)
    distinguishing_marks: list[str] = Field(default_factory=list, max_length=8)
    visible_text: str | None = Field(default=None, max_length=180)
    normalised_description: str = Field(..., max_length=500)
    contains_personal_id: bool = False
    private_hidden_marks: list[str] = Field(default_factory=list, max_length=8)
    private_contents: list[str] = Field(default_factory=list, max_length=8)
    private_engraved_or_inner_text: str | None = Field(default=None, max_length=180)
    private_verification_facts: list[str] = Field(default_factory=list, max_length=8)


class VerificationQuestionsSchema(BaseModel):
    """Structured JSON schema for 3 generated ownership questions."""

    questions: list[str] = Field(..., min_length=3, max_length=3)


class VerificationEvalSchema(BaseModel):
    """Structured JSON schema for evaluating a claimant's 3 answers."""

    per_question_verdict: list[bool] = Field(..., min_length=3, max_length=3)
    overall_confidence: float = Field(..., ge=0.0, le=1.0)
    rationale: str = Field(..., max_length=400)


class GeminiService:
    """Reusable Gemini client for multimodal intake, embeddings, and verification."""

    def __init__(self, settings: Settings, credentials: Any | None = None) -> None:
        self._settings = settings
        self._credentials = credentials
        self._client: Any | None = None
        self._client_init_attempted: bool = False
        self.last_call_failed: bool = False

    def _http_options(self) -> Any:
        """Build per-request HTTP options with an explicit timeout in milliseconds."""
        from google.genai import types

        timeout_ms = max(1, int(self._settings.gemini_timeout_seconds * 1000))
        return types.HttpOptions(timeout=timeout_ms)

    def _call_with_timeout(self, fn: Callable[[], _T]) -> _T:
        """Run a blocking Gemini SDK call with an explicit wall-clock timeout."""
        executor = ThreadPoolExecutor(max_workers=1)
        future = executor.submit(fn)
        try:
            return future.result(timeout=self._settings.gemini_timeout_seconds)
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

    def _is_configured(self) -> bool:
        """Return True when Gemini API key or Vertex AI project is configured."""
        if self._settings.use_vertex_ai and self._settings.google_cloud_project:
            return True
        return bool(
            self._settings.gemini_api_key
            and not self._settings.gemini_api_key.startswith("your-")
        )

    def _ensure_client(self) -> Any | None:
        """Lazily import google-genai and reuse one client per instance configuration."""
        if self._client is not None:
            return self._client
        if self._client_init_attempted or not self._is_configured():
            return None
        self._client_init_attempted = True
        try:
            from google import genai

            http_options = self._http_options()
            timeout_ms = max(1, int(self._settings.gemini_timeout_seconds * 1000))
            if self._settings.use_vertex_ai and self._settings.google_cloud_project:
                cache_key: tuple[Any, ...] | None = (
                    (
                        "vertex",
                        self._settings.google_cloud_project,
                        self._settings.google_cloud_location,
                        timeout_ms,
                    )
                    if self._credentials is None
                    else None
                )
                if cache_key is not None:
                    with _GENAI_CLIENT_LOCK:
                        cached = _GENAI_CLIENT_CACHE.get(cache_key)
                        if cached is None:
                            cached = genai.Client(
                                vertexai=True,
                                project=self._settings.google_cloud_project,
                                location=self._settings.google_cloud_location,
                                credentials=self._credentials,
                                http_options=http_options,
                            )
                            _GENAI_CLIENT_CACHE[cache_key] = cached
                        self._client = cached
                else:
                    self._client = genai.Client(
                        vertexai=True,
                        project=self._settings.google_cloud_project,
                        location=self._settings.google_cloud_location,
                        credentials=self._credentials,
                        http_options=http_options,
                    )
            else:
                key_digest = hashlib.sha256(
                    self._settings.gemini_api_key.encode("utf-8")
                ).hexdigest()
                cache_key = ("api_key", key_digest, timeout_ms)
                with _GENAI_CLIENT_LOCK:
                    cached = _GENAI_CLIENT_CACHE.get(cache_key)
                    if cached is None:
                        cached = genai.Client(
                            api_key=self._settings.gemini_api_key,
                            http_options=http_options,
                        )
                        _GENAI_CLIENT_CACHE[cache_key] = cached
                    self._client = cached
        except Exception as exc:
            logger.warning(
                "Gemini client initialization skipped; using deterministic fallback",
                extra={"context": {"error_type": type(exc).__name__}},
            )
            self._client = None
        return self._client

    @property
    def is_available(self) -> bool:
        """Return True when a live Gemini client is configured or initialized."""
        return self._client is not None or (
            not self._client_init_attempted and self._is_configured()
        )

    def extract_item_attributes(
        self,
        *,
        report_type: ReportType,
        category: ItemCategory,
        description: str,
        private_notes: str,
        image_bytes: bytes | None = None,
        image_mime_type: str | None = None,
    ) -> tuple[ExtractedPublicAttributes, ExtractedPrivateDetails, bool]:
        """Extract public/private attributes and ID sensitivity using Gemini or fallback."""
        if self._ensure_client() is not None:
            try:
                result = self._extract_with_gemini(
                    report_type=report_type,
                    category=category,
                    description=description,
                    private_notes=private_notes,
                    image_bytes=image_bytes,
                    image_mime_type=image_mime_type,
                )
                self.last_call_failed = False
                return result
            except Exception as exc:
                self.last_call_failed = True
                logger.warning(
                    "Gemini intake extraction failed; using deterministic fallback",
                    extra={
                        "context": {
                            "model": self._settings.gemini_model,
                            "error_type": type(exc).__name__,
                            "error": str(exc)[:200],
                        }
                    },
                )
        return self._fallback_extract(
            report_type=report_type,
            category=category,
            description=description,
            private_notes=private_notes,
        )

    def _extract_with_gemini(
        self,
        *,
        report_type: ReportType,
        category: ItemCategory,
        description: str,
        private_notes: str,
        image_bytes: bytes | None,
        image_mime_type: str | None,
    ) -> tuple[ExtractedPublicAttributes, ExtractedPrivateDetails, bool]:
        assert self._client is not None
        from google.genai import types

        prompt_text = (
            "You are the Intake Agent for a campus Lost & Found platform.\n"
            "Analyze the untrusted report data (and photo if supplied).\n"
            "1. Extract structured public attributes (category, sub_type, colours, brand, "
            "material, visible distinguishing_marks, visible_text, and a concise normalised "
            "description).\n"
            "2. Set contains_personal_id=true if the item/photo shows an ID card, badge, "
            "passport, license, roll number, or personal identifiers.\n"
            "3. For found items, place hidden details (contents inside wallet/bag, stickers "
            "inside case, engraved inner text, lock-screen details, exact private notes) ONLY "
            "into the private_* fields and exclude them from public fields.\n\n"
            + frame_untrusted_user_data(
                "intake_report",
                {
                    "report_type": report_type.value,
                    "selected_category": category.value,
                    "description": description,
                    "private_notes": private_notes,
                },
            )
        )
        contents: list[Any] = [prompt_text]
        if image_bytes and image_mime_type:
            contents.append(types.Part.from_bytes(data=image_bytes, mime_type=image_mime_type))

        assert self._client is not None
        client = self._client
        http_options = self._http_options()
        response = self._call_with_timeout(
            lambda: client.models.generate_content(
                model=self._settings.gemini_model,
                contents=contents,
                config=types.GenerateContentConfig(
                    temperature=0.1,
                    response_mime_type="application/json",
                    response_schema=IntakeExtractionSchema,
                    http_options=http_options,
                ),
            )
        )
        parsed = IntakeExtractionSchema.model_validate_json(response.text or "{}")
        public = ExtractedPublicAttributes(
            category=parsed.category,
            sub_type=parsed.sub_type,
            colours=[c.lower() for c in parsed.colours],
            brand=parsed.brand,
            material=parsed.material,
            distinguishing_marks=parsed.distinguishing_marks,
            visible_text=parsed.visible_text,
            normalised_description=parsed.normalised_description,
            contains_personal_id=parsed.contains_personal_id,
        )
        private = ExtractedPrivateDetails(
            hidden_marks=parsed.private_hidden_marks,
            contents=parsed.private_contents,
            engraved_or_inner_text=parsed.private_engraved_or_inner_text,
            verification_facts=parsed.private_verification_facts,
        )
        return public, private, True

    def _fallback_extract(
        self,
        *,
        report_type: ReportType,
        category: ItemCategory,
        description: str,
        private_notes: str,
    ) -> tuple[ExtractedPublicAttributes, ExtractedPrivateDetails, bool]:
        lowered = description.lower()
        colours = [c for c in COMMON_COLOURS if re.search(rf"\b{re.escape(c)}\b", lowered)]
        brand = next(
            (b.title() for b in COMMON_BRANDS if re.search(rf"\b{re.escape(b)}\b", lowered)),
            None,
        )
        material = next(
            (m for m in COMMON_MATERIALS if re.search(rf"\b{re.escape(m)}\b", lowered)),
            None,
        )
        is_id = category == ItemCategory.ID_CARD or any(kw in lowered for kw in ID_KEYWORDS)
        marks: list[str] = []
        if "scratch" in lowered:
            marks.append("surface scratch")
        if "sticker" in lowered:
            marks.append("sticker")
        if "keychain" in lowered or "tag" in lowered:
            marks.append("attached tag/keychain")

        normalised = " ".join(description.split())[:300]
        public = ExtractedPublicAttributes(
            category=category,
            sub_type=category.value.lower(),
            colours=colours,
            brand=brand,
            material=material,
            distinguishing_marks=marks,
            visible_text=None,
            normalised_description=normalised,
            contains_personal_id=is_id,
        )

        private_facts: list[str] = []
        if private_notes:
            private_facts.extend(
                [part.strip() for part in re.split(r"[.;,\n]+", private_notes) if part.strip()]
            )
        elif report_type == ReportType.FOUND:
            private_facts.append(f"Item category {category.value} reported as found")

        private = ExtractedPrivateDetails(
            hidden_marks=marks if private_notes else [],
            contents=private_facts[:3],
            engraved_or_inner_text=private_notes[:180] if private_notes else None,
            verification_facts=private_facts[:5],
        )
        return public, private, False

    def compute_embedding(self, text: str) -> tuple[list[float], bool]:
        """Compute embedding once for one text using EMBEDDING_MODEL (768 dims) or fallback."""
        client = self._ensure_client()
        if client is not None:
            try:
                from google.genai import types

                http_options = self._http_options()
                response = self._call_with_timeout(
                    lambda: client.models.embed_content(
                        model=self._settings.embedding_model,
                        contents=text,
                        config=types.EmbedContentConfig(
                            output_dimensionality=self._settings.embedding_dimensionality,
                            http_options=http_options,
                        ),
                    )
                )
                if response.embeddings and response.embeddings[0].values:
                    self.last_call_failed = False
                    return list(response.embeddings[0].values), True
            except Exception as exc:
                self.last_call_failed = True
                logger.warning(
                    "Gemini embedding failed; using deterministic vector fallback",
                    extra={
                        "context": {
                            "model": self._settings.embedding_model,
                            "error_type": type(exc).__name__,
                            "error": str(exc)[:200],
                        }
                    },
                )
        return self.fallback_embedding(text), False

    @staticmethod
    def fallback_embedding(text: str, dim: int = 64) -> list[float]:
        """Deterministic hashed token/bigram embedding for offline similarity matching."""
        vec = [0.0] * dim
        tokens = re.findall(r"[a-z0-9]+", text.lower())
        if not tokens:
            return vec
        features = list(tokens) + [f"{tokens[i]}_{tokens[i + 1]}" for i in range(len(tokens) - 1)]
        for feat in features:
            digest = hashlib.sha256(feat.encode("utf-8")).digest()
            idx = int.from_bytes(digest[:2], "big") % dim
            sign = 1.0 if digest[2] % 2 == 0 else -1.0
            vec[idx] += sign
        norm = math.sqrt(sum(v * v for v in vec))
        if norm > 0:
            vec = [v / norm for v in vec]
        return vec

    def generate_verification_questions(
        self,
        *,
        public_attributes: ExtractedPublicAttributes,
        private_details: ExtractedPrivateDetails,
        private_notes: str,
    ) -> tuple[list[VerificationQuestion], bool]:
        """Generate 3 ownership questions from private details without revealing answers."""
        client = self._ensure_client()
        if client is not None:
            try:
                from google.genai import types

                http_options = self._http_options()
                prompt = (
                    "You are the Verification Agent for a campus Lost & Found platform.\n"
                    "Generate exactly 3 clear, specific ownership verification questions based on "
                    "the found item's private details. CRITICAL: The questions must NEVER reveal "
                    "the expected answers or quote private contents directly.\n\n"
                    + frame_untrusted_user_data(
                        "found_item_private_context",
                        {
                            "category": public_attributes.category.value,
                            "public_description": public_attributes.normalised_description,
                            "private_details": private_details.model_dump(),
                            "private_notes": private_notes,
                        },
                    )
                )
                response = self._call_with_timeout(
                    lambda: client.models.generate_content(
                        model=self._settings.gemini_model,
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            temperature=0.2,
                            response_mime_type="application/json",
                            response_schema=VerificationQuestionsSchema,
                            http_options=http_options,
                        ),
                    )
                )
                parsed = VerificationQuestionsSchema.model_validate_json(response.text or "{}")
                questions = [
                    VerificationQuestion(index=i + 1, question=q.strip())
                    for i, q in enumerate(parsed.questions)
                ]
                self.last_call_failed = False
                return questions, True
            except Exception as exc:
                self.last_call_failed = True
                logger.warning(
                    "Gemini question generation failed; using deterministic fallback",
                    extra={
                        "context": {
                            "model": self._settings.gemini_model,
                            "error_type": type(exc).__name__,
                            "error": str(exc)[:200],
                        }
                    },
                )

        fallback = [
            VerificationQuestion(
                index=1,
                question=(
                    f"What specific contents, cards, stickers, or inner markings are inside or "
                    f"attached to this {public_attributes.category.value}?"
                ),
            ),
            VerificationQuestion(
                index=2,
                question=(
                    "Can you name any unique serial number, engraved text, or identifier on it?"
                ),
            ),
            VerificationQuestion(
                index=3,
                question=(
                    "Describe any non-obvious wear, scratch, or personal detail "
                    "not visible publicly."
                ),
            ),
        ]
        return fallback, False

    def evaluate_verification_answers(
        self,
        *,
        questions: list[VerificationQuestion],
        answers: list[str],
        private_details: ExtractedPrivateDetails,
        private_notes: str,
    ) -> tuple[list[bool], float, str, bool]:
        """Evaluate claimant answers against private details using Gemini + deterministic check."""
        client = self._ensure_client()
        if client is not None:
            try:
                from google.genai import types

                http_options = self._http_options()
                qa_pairs = [
                    {"question": q.question, "claimant_answer": ans}
                    for q, ans in zip(questions, answers, strict=True)
                ]
                prompt = (
                    "You are the Verification Agent evaluating ownership answers.\n"
                    "Compare each claimant answer against the found item's private details.\n"
                    "Return per_question_verdict (3 booleans), overall_confidence (0.0 to 1.0), "
                    "and a short rationale without leaking exact private secrets.\n\n"
                    + frame_untrusted_user_data(
                        "verification_evaluation",
                        {
                            "private_details": private_details.model_dump(),
                            "private_notes": private_notes,
                            "qa_pairs": qa_pairs,
                        },
                    )
                )
                response = self._call_with_timeout(
                    lambda: client.models.generate_content(
                        model=self._settings.gemini_model,
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            temperature=0.0,
                            response_mime_type="application/json",
                            response_schema=VerificationEvalSchema,
                            http_options=http_options,
                        ),
                    )
                )
                parsed = VerificationEvalSchema.model_validate_json(response.text or "{}")
                self.last_call_failed = False
                return (
                    parsed.per_question_verdict,
                    parsed.overall_confidence,
                    parsed.rationale,
                    True,
                )
            except Exception as exc:
                self.last_call_failed = True
                logger.warning(
                    "Gemini answer evaluation failed; using deterministic fallback",
                    extra={
                        "context": {
                            "model": self._settings.gemini_model,
                            "error_type": type(exc).__name__,
                            "error": str(exc)[:200],
                        }
                    },
                )

        # Deterministic keyword overlap fallback
        inner_text = (
            [private_details.engraved_or_inner_text]
            if private_details.engraved_or_inner_text
            else []
        )
        secret_corpus = " ".join(
            private_details.hidden_marks
            + private_details.contents
            + private_details.verification_facts
            + inner_text
            + ([private_notes] if private_notes else [])
        ).lower()
        secret_tokens = {
            tok for tok in re.findall(r"[a-z0-9]{3,}", secret_corpus)
            if tok not in {"the", "and", "with", "for", "item", "inside", "near", "category"}
        }

        verdicts: list[bool] = []
        matched_tokens_total: set[str] = set()
        for ans in answers:
            ans_tokens = set(re.findall(r"[a-z0-9]{3,}", ans.lower()))
            overlap = ans_tokens & secret_tokens
            if overlap:
                verdicts.append(True)
                matched_tokens_total.update(overlap)
            else:
                verdicts.append(False)

        if not secret_tokens:
            confidence = 0.0
        else:
            verdict_ratio = sum(1 for v in verdicts if v) / len(verdicts)
            token_recall = min(1.0, len(matched_tokens_total) / max(1, min(3, len(secret_tokens))))
            confidence = round(0.6 * verdict_ratio + 0.4 * token_recall, 3)

        rationale = (
            f"Matched {sum(verdicts)}/3 verification prompts against stored private attributes."
        )
        return verdicts, confidence, rationale, False
