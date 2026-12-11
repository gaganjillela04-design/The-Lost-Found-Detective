"""Strict response serializers ensuring private fields are never leaked publicly."""

from app.models import (
    ClaimPublicResponse,
    ClaimRecord,
    ItemOwnerResponse,
    ItemPublicResponse,
    ItemRecord,
    MatchPublicView,
    MatchRecord,
)
from app.repositories.base import DataRepository


def build_image_url(item: ItemRecord) -> str | None:
    """Return the safe backend image route when an item has an uploaded photo."""
    if item.image_key or item.blurred_image_key:
        return f"/api/reports/{item.id}/image"
    return None


def to_public_item(item: ItemRecord) -> ItemPublicResponse:
    """Project an internal ItemRecord into a redacted public response."""
    return ItemPublicResponse(
        id=item.id,
        report_type=item.report_type,
        category=item.category,
        description=item.description,
        event_timestamp=item.event_timestamp,
        location=item.location,
        status=item.status,
        public_attributes=item.public_attributes,
        has_image=bool(item.image_key or item.blurred_image_key),
        is_sensitive_id=item.is_sensitive_id,
        image_url=build_image_url(item),
        agent_logs=item.agent_logs,
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


def to_owner_item(item: ItemRecord) -> ItemOwnerResponse:
    """Project an internal ItemRecord for its authenticated owner."""
    pub = to_public_item(item)
    return ItemOwnerResponse(
        **pub.model_dump(),
        contact_name=item.contact_name,
        private_notes=item.private_notes,
    )


def to_match_public_views(
    item_id: str,
    matches: list[MatchRecord],
    repo: DataRepository,
) -> list[MatchPublicView]:
    """Convert stored MatchRecords into safe public match cards in a single batch lookup."""
    if not matches:
        return []
    counterpart_ids = [
        m.found_item_id if m.lost_item_id == item_id else m.lost_item_id
        for m in matches
    ]
    counterparts = repo.get_public_items_by_ids(counterpart_ids)
    views: list[MatchPublicView] = []
    for m in matches:
        counterpart_id = m.found_item_id if m.lost_item_id == item_id else m.lost_item_id
        counterpart = counterparts.get(counterpart_id)
        if counterpart is None:
            continue
        views.append(
            MatchPublicView(
                id=m.id,
                lost_item_id=m.lost_item_id,
                found_item_id=m.found_item_id,
                counterpart_id=counterpart.id,
                counterpart_category=counterpart.category,
                counterpart_location=counterpart.location,
                counterpart_description=counterpart.public_attributes.normalised_description
                or counterpart.description,
                counterpart_image_url=counterpart.image_url,
                counterpart_is_sensitive_id=counterpart.is_sensitive_id,
                score=m.score,
                breakdown=m.breakdown,
                explanation=m.explanation,
                created_at=m.created_at,
            )
        )
    return views


def to_claim_public(claim: ClaimRecord, max_attempts: int = 3) -> ClaimPublicResponse:
    """Convert internal ClaimRecord to owner-facing verification response."""
    return ClaimPublicResponse(
        id=claim.id,
        match_id=claim.match_id,
        lost_item_id=claim.lost_item_id,
        found_item_id=claim.found_item_id,
        questions=claim.questions,
        attempts_used=claim.attempts_used,
        attempts_remaining=max(0, max_attempts - claim.attempts_used),
        status=claim.status,
        last_confidence=claim.last_confidence,
        last_verdicts=claim.last_verdicts,
        last_feedback=claim.last_feedback,
        pickup_plan=claim.pickup_plan,
    )
