"""JSON API endpoints for ownership claim initiation and verification."""

from fastapi import APIRouter, Header, HTTPException, Request, status

from app.api.dependencies import enforce_rate_limit, get_container
from app.api.serializers import to_claim_public
from app.models import ClaimPublicResponse, ClaimVerifyRequest
from app.services.security import verify_token

router = APIRouter(prefix="/api", tags=["claims"])


def _verify_claim_owner(
    *,
    lost_item_id: str,
    found_item_id: str | None,
    x_report_token: str | None,
    request: Request,
    allow_found_owner: bool = False,
) -> None:
    container = get_container(request)
    lost_item = container.repo.get_item(lost_item_id)
    if lost_item and verify_token(
        x_report_token, lost_item.token_hash, container.settings.token_pepper
    ):
        return
    if allow_found_owner and found_item_id:
        found_item = container.repo.get_item(found_item_id)
        if found_item and verify_token(
            x_report_token, found_item.token_hash, container.settings.token_pepper
        ):
            return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Valid X-Report-Token header for the lost item is required.",
    )


@router.post("/matches/{match_id}/claim", response_model=ClaimPublicResponse)
def initiate_claim(
    match_id: str,
    request: Request,
    x_report_token: str | None = Header(default=None, alias="X-Report-Token"),
) -> ClaimPublicResponse:
    """Initiate ownership verification for a match (lost-item owner only)."""
    container = get_container(request)
    enforce_rate_limit(
        request,
        bucket="claim",
        limit=container.settings.rate_limit_claims_per_min,
    )
    match = container.repo.get_match(match_id)
    if match is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found.")

    _verify_claim_owner(
        lost_item_id=match.lost_item_id,
        found_item_id=match.found_item_id,
        x_report_token=x_report_token,
        request=request,
        allow_found_owner=False,
    )
    claim = container.orchestrator.initiate_claim(match_id)
    container.cache.clear()
    return to_claim_public(claim, max_attempts=container.settings.max_claim_attempts)


@router.get("/claims/{claim_id}", response_model=ClaimPublicResponse)
def get_claim(
    claim_id: str,
    request: Request,
    x_report_token: str | None = Header(default=None, alias="X-Report-Token"),
) -> ClaimPublicResponse:
    """Get claim status, questions, and pickup plan (authenticated owner)."""
    container = get_container(request)
    claim = container.repo.get_claim(claim_id)
    if claim is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Claim not found.")

    _verify_claim_owner(
        lost_item_id=claim.lost_item_id,
        found_item_id=claim.found_item_id,
        x_report_token=x_report_token,
        request=request,
        allow_found_owner=True,
    )
    return to_claim_public(claim, max_attempts=container.settings.max_claim_attempts)


@router.post("/claims/{claim_id}/verify", response_model=ClaimPublicResponse)
def verify_claim(
    claim_id: str,
    body: ClaimVerifyRequest,
    request: Request,
    x_report_token: str | None = Header(default=None, alias="X-Report-Token"),
) -> ClaimPublicResponse:
    """Submit 3 verification answers; arranges pickup when approved."""
    container = get_container(request)
    enforce_rate_limit(
        request,
        bucket="claim_verify",
        limit=container.settings.rate_limit_claims_per_min,
    )
    claim = container.repo.get_claim(claim_id)
    if claim is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Claim not found.")

    _verify_claim_owner(
        lost_item_id=claim.lost_item_id,
        found_item_id=claim.found_item_id,
        x_report_token=x_report_token,
        request=request,
        allow_found_owner=False,
    )

    try:
        updated = container.orchestrator.submit_verification_answers(claim_id, body.answers)
        container.cache.clear()
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    return to_claim_public(updated, max_attempts=container.settings.max_claim_attempts)
