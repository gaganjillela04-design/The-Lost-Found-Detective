"""Agent 2: Matching Agent — cheap pre-filtering, pure weighted scoring, and explanations."""

import math
from datetime import UTC, datetime
from uuid import uuid4

from pydantic import BaseModel, Field

from app.config import (
    CAMPUS_LOCATIONS,
    COMPATIBLE_CATEGORIES,
    MATCHING_WEIGHTS,
    MatchingWeights,
    Settings,
)
from app.models import (
    AgentLogEntry,
    ItemRecord,
    ItemStatus,
    MatchRecord,
    MatchScoreBreakdown,
    ReportType,
)
from app.services.gemini_client import GeminiService

TERMINAL_STATUSES = frozenset({ItemStatus.RETURNED, ItemStatus.CLOSED, ItemStatus.EXPIRED})


def haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute great-circle distance in meters between two WGS84 coordinates."""
    earth_radius_m = 6_371_000.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lam = math.radians(lon2 - lon1)
    a = math.sin(d_phi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lam / 2.0) ** 2
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return earth_radius_m * c


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    """Compute cosine similarity clamped to [0.0, 1.0]."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b, strict=True))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    raw = dot / (norm_a * norm_b)
    return max(0.0, min(1.0, raw))


def _compute_attribute_overlap(
    lost_item: ItemRecord,
    found_item: ItemRecord,
) -> tuple[float, list[str]]:
    """Compare extracted colours, brand, material, and marks between two items."""
    la = lost_item.public_attributes
    fa = found_item.public_attributes
    reasons: list[str] = []
    signals: list[float] = []

    if la.category == fa.category:
        signals.append(1.0)
    elif fa.category in COMPATIBLE_CATEGORIES.get(la.category, set()):
        signals.append(0.5)
    else:
        signals.append(0.0)

    lost_colours = {c.lower() for c in la.colours}
    found_colours = {c.lower() for c in fa.colours}
    if lost_colours and found_colours:
        overlap = lost_colours & found_colours
        union = lost_colours | found_colours
        colour_score = len(overlap) / len(union)
        signals.append(colour_score)
        if overlap:
            reasons.append(f"matching colour ({', '.join(sorted(overlap))})")
    elif not lost_colours and not found_colours:
        signals.append(0.5)
    else:
        signals.append(0.2)

    if la.brand and fa.brand:
        if la.brand.lower() == fa.brand.lower():
            signals.append(1.0)
            reasons.append(f"same brand ({fa.brand})")
        else:
            signals.append(0.0)
    elif la.brand is None and fa.brand is None:
        signals.append(0.5)
    else:
        signals.append(0.25)

    if la.material and fa.material:
        if la.material.lower() == fa.material.lower():
            signals.append(1.0)
            reasons.append(f"same material ({fa.material})")
        else:
            signals.append(0.0)

    lost_marks = {m.lower() for m in la.distinguishing_marks}
    found_marks = {m.lower() for m in fa.distinguishing_marks}
    if lost_marks and found_marks:
        mark_overlap = lost_marks & found_marks
        signals.append(len(mark_overlap) / len(lost_marks | found_marks))
        if mark_overlap:
            reasons.append("shared distinguishing marks")

    score = sum(signals) / len(signals) if signals else 0.0
    return max(0.0, min(1.0, score)), reasons


def passes_prefilter(
    lost_item: ItemRecord,
    found_item: ItemRecord,
    *,
    max_window_days: int = 14,
    max_distance_meters: float = 1500.0,
) -> bool:
    """Cheap deterministic pre-filter before scoring candidates."""
    if lost_item.report_type != ReportType.LOST or found_item.report_type != ReportType.FOUND:
        return False
    if lost_item.status in TERMINAL_STATUSES or found_item.status in TERMINAL_STATUSES:
        return False
    compatible = COMPATIBLE_CATEGORIES.get(lost_item.category, {lost_item.category})
    if found_item.category not in compatible:
        return False

    time_diff_seconds = (found_item.event_timestamp - lost_item.event_timestamp).total_seconds()
    if time_diff_seconds < 0 or time_diff_seconds > max_window_days * 86400:
        return False

    lost_loc = CAMPUS_LOCATIONS[lost_item.location]
    found_loc = CAMPUS_LOCATIONS[found_item.location]
    dist_m = haversine_meters(
        lost_loc.latitude,
        lost_loc.longitude,
        found_loc.latitude,
        found_loc.longitude,
    )
    return dist_m <= max_distance_meters


def _build_embed_text(item: ItemRecord) -> str:
    """Build normalized text representation for embedding comparison or upgrade."""
    attrs = item.public_attributes
    return (
        f"{attrs.category.value} "
        f"{' '.join(attrs.colours)} "
        f"{attrs.brand or ''} "
        f"{attrs.material or ''} "
        f"{attrs.normalised_description or item.description}"
    ).strip()


def _same_embedding_space(lost_item: ItemRecord, found_item: ItemRecord) -> bool:
    """Return True only when both items share the same embedding model and dimension."""
    if not lost_item.embedding or not found_item.embedding:
        return False
    if lost_item.embedding_model != found_item.embedding_model:
        return False
    if len(lost_item.embedding) != len(found_item.embedding):
        return False
    lost_dim = lost_item.embedding_dim or len(lost_item.embedding)
    found_dim = found_item.embedding_dim or len(found_item.embedding)
    return lost_dim == found_dim


def compute_match_score(
    lost_item: ItemRecord,
    found_item: ItemRecord,
    *,
    weights: MatchingWeights = MATCHING_WEIGHTS,
    max_window_days: int = 14,
    max_distance_meters: float = 1500.0,
) -> tuple[MatchScoreBreakdown, str]:
    """Pure scoring function combining embedding, attributes, time, and location proximity."""
    if _same_embedding_space(lost_item, found_item):
        emb_sim = cosine_similarity(lost_item.embedding, found_item.embedding)
        embedding_source = "stored_cosine"
    else:
        lost_desc = lost_item.public_attributes.normalised_description or lost_item.description
        found_desc = found_item.public_attributes.normalised_description or found_item.description
        emb_a = GeminiService._fallback_embedding(lost_desc)
        emb_b = GeminiService._fallback_embedding(found_desc)
        emb_sim = cosine_similarity(emb_a, emb_b)
        embedding_source = "fallback_recomputed"

    attr_score, attr_reasons = _compute_attribute_overlap(lost_item, found_item)

    time_diff_hours = max(
        0.0,
        (found_item.event_timestamp - lost_item.event_timestamp).total_seconds() / 3600.0,
    )
    max_hours = max(1.0, float(max_window_days * 24))
    time_proximity = max(0.0, 1.0 - min(1.0, time_diff_hours / max_hours))

    lost_loc = CAMPUS_LOCATIONS[lost_item.location]
    found_loc = CAMPUS_LOCATIONS[found_item.location]
    distance_meters = haversine_meters(
        lost_loc.latitude,
        lost_loc.longitude,
        found_loc.latitude,
        found_loc.longitude,
    )
    location_proximity = max(0.0, 1.0 - min(1.0, distance_meters / max(1.0, max_distance_meters)))

    total_score = (
        weights.embedding_similarity * emb_sim
        + weights.attribute_overlap * attr_score
        + weights.time_proximity * time_proximity
        + weights.location_proximity * location_proximity
    )
    total_score = round(max(0.0, min(1.0, total_score)), 4)

    breakdown = MatchScoreBreakdown(
        embedding_similarity=round(emb_sim, 4),
        embedding_source=embedding_source,
        attribute_overlap=round(attr_score, 4),
        time_proximity=round(time_proximity, 4),
        location_proximity=round(location_proximity, 4),
        total_score=total_score,
        distance_meters=round(distance_meters, 1),
        time_diff_hours=round(time_diff_hours, 2),
    )

    reason_parts = list(attr_reasons)
    if not reason_parts:
        reason_parts.append(f"compatible {found_item.category.value} description")
    if embedding_source == "fallback_recomputed":
        reason_parts.append("fallback text similarity (mixed embedding sources)")
    reason_parts.append(f"found {int(round(distance_meters))} m away")
    reason_parts.append(f"{time_diff_hours:.1f} hours after it was lost")
    joined = "; ".join(reason_parts)
    explanation = joined[0].upper() + joined[1:] if joined else ""
    return breakdown, explanation


class MatchingInput(BaseModel):
    """Typed input for the Matching Agent."""

    target_item: ItemRecord
    candidates: list[ItemRecord]
    allow_lazy_upgrade: bool = True


class MatchingOutput(BaseModel):
    """Typed output produced by the Matching Agent."""

    matches: list[MatchRecord] = Field(default_factory=list)
    upgraded_items: list[ItemRecord] = Field(default_factory=list)
    candidates_scanned: int
    candidates_after_prefilter: int
    log_entry: AgentLogEntry


class MatchingAgent:
    """Autonomously discovers, scores, and ranks matches when any report arrives."""

    NAME = "Matching Agent"

    def __init__(self, settings: Settings, gemini: GeminiService | None = None) -> None:
        self._settings = settings
        self._gemini = gemini

    def _maybe_lazy_upgrade(self, item: ItemRecord) -> tuple[ItemRecord, bool]:
        """Lazily compute and attach Gemini embedding once for fallback seed items."""
        if (
            self._gemini is None
            or not self._gemini.is_available
            or item.embedding_model != "fallback"
        ):
            return item, False
        new_emb, used_gemini = self._gemini.compute_embedding(_build_embed_text(item))
        if not used_gemini or not new_emb:
            return item, False
        upgraded = item.model_copy(
            update={
                "embedding": new_emb,
                "embedding_model": self._settings.embedding_model,
                "embedding_dim": len(new_emb),
                "updated_at": datetime.now(UTC),
            }
        )
        return upgraded, True

    def run(self, payload: MatchingInput) -> MatchingOutput:
        """Pre-filter candidates, lazily upgrade fallback embeddings, score, and rank."""
        target = payload.target_item
        matches: list[MatchRecord] = []
        upgraded_items: list[ItemRecord] = []
        prefiltered_count = 0

        for candidate in payload.candidates:
            lost_item, found_item = (
                (target, candidate)
                if target.report_type == ReportType.LOST
                else (candidate, target)
            )
            if not passes_prefilter(
                lost_item,
                found_item,
                max_window_days=self._settings.max_time_window_days,
                max_distance_meters=self._settings.max_distance_meters,
            ):
                continue

            prefiltered_count += 1
            if payload.allow_lazy_upgrade:
                upgraded_candidate, did_upgrade = self._maybe_lazy_upgrade(candidate)
                if did_upgrade:
                    upgraded_items.append(upgraded_candidate)
                    lost_item, found_item = (
                        (target, upgraded_candidate)
                        if target.report_type == ReportType.LOST
                        else (upgraded_candidate, target)
                    )

            breakdown, explanation = compute_match_score(
                lost_item,
                found_item,
                weights=MATCHING_WEIGHTS,
                max_window_days=self._settings.max_time_window_days,
                max_distance_meters=self._settings.max_distance_meters,
            )
            if breakdown.total_score >= self._settings.match_threshold:
                matches.append(
                    MatchRecord(
                        id=f"match-{uuid4().hex[:12]}",
                        lost_item_id=lost_item.id,
                        found_item_id=found_item.id,
                        score=breakdown.total_score,
                        breakdown=breakdown,
                        explanation=explanation,
                    )
                )

        matches.sort(key=lambda m: m.score, reverse=True)
        top_note = (
            f"top score {matches[0].score:.2f}" if matches else "no candidates above threshold"
        )
        log_entry = AgentLogEntry(
            timestamp=datetime.now(UTC),
            agent_name=self.NAME,
            action="autonomous_matching_completed",
            summary=(
                f"{self.NAME}: scanned {len(payload.candidates)} candidates, "
                f"{prefiltered_count} passed pre-filter, found {len(matches)} match(es) "
                f"({top_note})."
            ),
        )
        return MatchingOutput(
            matches=matches,
            upgraded_items=upgraded_items,
            candidates_scanned=len(payload.candidates),
            candidates_after_prefilter=prefiltered_count,
            log_entry=log_entry,
        )
