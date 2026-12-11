"""JSON API endpoints for lost/found reports, images, matches, and notifications."""

import json
from datetime import datetime

from fastapi import (
    APIRouter,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import RedirectResponse
from pydantic import ValidationError

from app.agents.recovery_agent import InvalidStatusTransitionError
from app.api.dependencies import (
    enforce_rate_limit,
    get_container,
    get_optional_api_owner_item,
    require_api_owner_item,
)
from app.api.serializers import (
    to_match_public_views,
    to_owner_item,
    to_public_item,
)
from app.models import (
    CampusLocation,
    ItemCategory,
    ItemCreate,
    ItemListResponse,
    ItemOwnerResponse,
    ItemPublicResponse,
    ItemStatus,
    MatchPublicView,
    NotificationListResponse,
    ReportCreatedResponse,
    ReportType,
    StatusUpdateRequest,
)
from app.services.image_service import ImageValidationError
from app.services.security import verify_token

router = APIRouter(prefix="/api/reports", tags=["reports"])


@router.post("", response_model=ReportCreatedResponse, status_code=status.HTTP_201_CREATED)
async def create_report(
    request: Request,
    report_type: ReportType = Form(...),
    category: ItemCategory = Form(...),
    description: str = Form(...),
    event_timestamp: datetime = Form(...),
    location: CampusLocation = Form(...),
    contact_name: str = Form(...),
    contact_email: str = Form(...),
    private_notes: str = Form(default=""),
    photo: UploadFile | None = File(default=None),
) -> ReportCreatedResponse:
    """Create a lost or found report, run Intake + synchronous Matching, and return token."""
    container = get_container(request)
    enforce_rate_limit(
        request,
        bucket="create_report",
        limit=container.settings.rate_limit_reports_per_min,
    )

    try:
        validated = ItemCreate(
            report_type=report_type,
            category=category,
            description=description,
            event_timestamp=event_timestamp,
            location=location,
            contact_name=contact_name,
            contact_email=contact_email,
            private_notes=private_notes,
        )
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=json.loads(exc.json(include_context=False)),
        ) from exc

    image_bytes: bytes | None = None
    if photo is not None and photo.filename:
        # Read at most max_upload_bytes + 1 to enforce size cap without buffering huge payloads.
        image_bytes = await photo.read(container.settings.max_upload_bytes + 1)
        if len(image_bytes) > container.settings.max_upload_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"Image exceeds the {container.settings.max_upload_mb} MB upload limit.",
            )

    try:
        item, management_token, matches = container.orchestrator.submit_report(
            validated,
            image_bytes=image_bytes,
            require_photo=(validated.report_type == ReportType.FOUND),
        )
        container.cache.clear()
    except ImageValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return ReportCreatedResponse(
        item=to_public_item(item),
        management_token=management_token,
        management_url=f"/reports/{item.id}?token={management_token}",
        matches_found=len(matches),
    )


@router.get("", response_model=ItemListResponse)
def list_reports(
    request: Request,
    response: Response,
    report_type: ReportType | None = Query(default=None),
    category: ItemCategory | None = Query(default=None),
    location: CampusLocation | None = Query(default=None),
    since: datetime | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=12, ge=1, le=50),
) -> ItemListResponse:
    """List paginated public reports with optional filters."""
    container = get_container(request)
    cache_key = (
        "api_reports",
        report_type.value if report_type else "",
        category.value if category else "",
        location.value if location else "",
        since.isoformat() if since else "",
        page,
        page_size,
    )
    cached = container.cache.get(cache_key)
    if cached is not None:
        response.headers["Cache-Control"] = "public, s-maxage=15, stale-while-revalidate=120"
        return cached

    items, total = container.repo.list_public_items(
        report_type=report_type,
        category=category,
        location=location,
        since=since,
        page=page,
        page_size=page_size,
        include_logs=True,
    )
    payload = ItemListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
    )
    container.cache.set(cache_key, payload)
    response.headers["Cache-Control"] = "public, s-maxage=15, stale-while-revalidate=120"
    return payload


@router.get("/{item_id}", response_model=ItemOwnerResponse | ItemPublicResponse)
def get_report(
    item_id: str,
    request: Request,
    response: Response,
    x_report_token: str | None = Header(default=None, alias="X-Report-Token"),
) -> ItemOwnerResponse | ItemPublicResponse:
    """Get a single report (redacted public view unless X-Report-Token is valid)."""
    response.headers["Cache-Control"] = "private, no-store"
    item, is_owner = get_optional_api_owner_item(item_id, request, x_report_token)
    if is_owner:
        return to_owner_item(item)
    return to_public_item(item)


@router.get("/{item_id}/matches", response_model=list[MatchPublicView])
def get_report_matches(
    item_id: str,
    request: Request,
    response: Response,
) -> list[MatchPublicView]:
    """Return ranked candidate matches for a report."""
    container = get_container(request)
    item = container.repo.get_public_item_with_token_hash(item_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Report not found.")
    matches = container.repo.list_matches_for_item(item_id)
    response.headers["Cache-Control"] = "public, s-maxage=15, stale-while-revalidate=120"
    return to_match_public_views(item_id, matches, container.repo)


@router.get("/{item_id}/image")
def get_report_image(
    item_id: str,
    request: Request,
    x_report_token: str | None = Header(default=None, alias="X-Report-Token"),
) -> Response:
    """Serve safe public image (always blurred for sensitive IDs unless valid owner header)."""
    container = get_container(request)
    meta = container.repo.get_item_image_meta(item_id)
    if meta is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Report not found.")
    token_hash, is_sensitive_id, image_key, blurred_image_key = meta

    is_owner = verify_token(x_report_token, token_hash, container.settings.token_pepper)
    key = (
        blurred_image_key
        if is_sensitive_id and not is_owner
        else (image_key or blurred_image_key)
    )

    if not key:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image not found.")

    cache_control = (
        "private, no-store"
        if (x_report_token is not None or is_owner)
        else "public, max-age=3600"
    )

    signed_url = container.image_storage.get_signed_url(key, expires_seconds=180)
    if signed_url:
        return RedirectResponse(
            url=signed_url,
            status_code=status.HTTP_307_TEMPORARY_REDIRECT,
            headers={"Cache-Control": "private, no-store", "Vary": "X-Report-Token"},
        )

    stored = container.image_storage.get_bytes(key)
    if stored is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image bytes missing.")
    data, content_type = stored
    return Response(
        content=data,
        media_type=content_type,
        headers={"Cache-Control": cache_control, "Vary": "X-Report-Token"},
    )


@router.post("/{item_id}/status", response_model=ItemOwnerResponse)
def update_report_status(
    item_id: str,
    body: StatusUpdateRequest,
    request: Request,
    x_report_token: str | None = Header(default=None, alias="X-Report-Token"),
) -> ItemOwnerResponse:
    """Owner-authenticated status transition (returned or closed)."""
    require_api_owner_item(item_id, request, x_report_token)
    container = get_container(request)
    target = ItemStatus(body.target_status)
    try:
        updated = container.orchestrator.transition_item_status(item_id, target)
        container.cache.clear()
    except InvalidStatusTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return to_owner_item(updated)


@router.get("/{item_id}/notifications", response_model=NotificationListResponse)
def get_report_notifications(
    item_id: str,
    request: Request,
    mark_read: bool = Query(default=False),
    x_report_token: str | None = Header(default=None, alias="X-Report-Token"),
) -> NotificationListResponse:
    """Return owner-authenticated notifications for a report."""
    require_api_owner_item(item_id, request, x_report_token)
    container = get_container(request)
    if mark_read:
        container.repo.mark_notifications_read(item_id)
    notes = container.repo.list_notifications_for_item(item_id)
    unread = sum(1 for n in notes if not n.read)
    return NotificationListResponse(
        item_id=item_id,
        notifications=notes,
        unread_count=unread,
    )


@router.delete("/{item_id}", status_code=status.HTTP_200_OK)
def delete_report(
    item_id: str,
    request: Request,
    x_report_token: str | None = Header(default=None, alias="X-Report-Token"),
) -> dict[str, str]:
    """Delete an owner-authenticated report, its images, and related records."""
    item = require_api_owner_item(item_id, request, x_report_token)
    container = get_container(request)
    for key in (item.image_key, item.blurred_image_key):
        if key:
            container.image_storage.delete_bytes(key)
    container.repo.delete_item_and_related(item_id)
    container.cache.clear()
    return {"status": "deleted", "item_id": item_id}
