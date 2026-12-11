"""Server-rendered Jinja2 HTML page routes."""

import hashlib
import math
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import (
    APIRouter,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError

from app.agents.recovery_agent import InvalidStatusTransitionError
from app.api.dependencies import enforce_rate_limit, get_container
from app.api.serializers import (
    to_claim_public,
    to_match_public_views,
    to_public_item,
)
from app.models import (
    CampusLocation,
    ItemCategory,
    ItemCreate,
    ItemStatus,
    ReportType,
)
from app.services.image_service import ImageValidationError
from app.services.security import verify_token

try:
    IST_TZ = ZoneInfo("Asia/Kolkata")
except ZoneInfoNotFoundError:
    IST_TZ = timezone(timedelta(hours=5, minutes=30), name="IST")


def format_ist(value: datetime) -> str:
    """Format a stored UTC datetime in IST (Asia/Kolkata) for UI display."""
    aware = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return aware.astimezone(IST_TZ).strftime("%Y-%m-%d %H:%M IST")


TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
FAVICON_PATH = STATIC_DIR / "favicon.svg"

PUBLIC_PAGE_CACHE_CONTROL = "public, s-maxage=15, stale-while-revalidate=120"
PRIVATE_NO_STORE = "private, no-store"


def _compute_static_hashes() -> dict[str, str]:
    hashes: dict[str, str] = {}
    if STATIC_DIR.exists():
        for file_path in STATIC_DIR.iterdir():
            if file_path.is_file():
                hashes[file_path.name] = hashlib.sha256(file_path.read_bytes()).hexdigest()[:8]
    return hashes


STATIC_ASSET_HASHES = _compute_static_hashes()


def asset_url(filename: str) -> str:
    """Return a versioned /static/{filename}?v={hash} URL for long-lived CDN caching."""
    version = STATIC_ASSET_HASHES.get(filename)
    if version:
        return f"/static/{filename}?v={version}"
    return f"/static/{filename}"


templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
templates.env.autoescape = True
templates.env.filters["format_ist"] = format_ist
templates.env.globals["asset_url"] = asset_url

router = APIRouter(tags=["pages"])


@router.get("/favicon.ico", include_in_schema=False)
def favicon_ico() -> Response:
    """Serve the SVG favicon at /favicon.ico to prevent browser 404s."""
    if FAVICON_PATH.exists():
        return FileResponse(
            FAVICON_PATH,
            media_type="image/svg+xml",
            headers={"Cache-Control": "public, max-age=86400"},
        )
    return RedirectResponse(
        url="/static/favicon.svg",
        status_code=status.HTTP_307_TEMPORARY_REDIRECT,
    )


def _parse_report_type(report_type: str) -> ReportType:
    try:
        return ReportType(report_type.lower())
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invalid report type.",
        ) from exc


@router.get("/", response_class=HTMLResponse)
def home_page(request: Request) -> HTMLResponse:
    """Render the home page with live stats and recent autonomous matches."""
    container = get_container(request)
    cached = container.cache.get("home_data")
    if cached is not None:
        stats, recent_matches = cached
    else:
        stats = container.repo.get_stats()
        found_items, _ = container.repo.list_public_items(
            report_type=ReportType.FOUND,
            page=1,
            page_size=12,
            include_logs=False,
        )
        matches = container.repo.list_matches_for_found_items([fi.id for fi in found_items])
        matches_by_found: dict[str, list[Any]] = {}
        for m in matches:
            matches_by_found.setdefault(m.found_item_id, []).append(m)

        recent_matches = []
        seen_match_ids: set[str] = set()
        for fi in found_items:
            for m in matches_by_found.get(fi.id, ()):
                if m.id not in seen_match_ids:
                    seen_match_ids.add(m.id)
                    recent_matches.append({"match": m, "found_item": fi})
                if len(recent_matches) >= 4:
                    break
            if len(recent_matches) >= 4:
                break
        container.cache.set("home_data", (stats, recent_matches))

    return templates.TemplateResponse(
        request=request,
        name="index.html",
        headers={"Cache-Control": PUBLIC_PAGE_CACHE_CONTROL},
        context={
            "stats": stats,
            "recent_matches": recent_matches,
        },
    )


@router.get("/report/{report_type}", response_class=HTMLResponse)
def report_form_page(request: Request, report_type: str) -> HTMLResponse:
    """Render the lost or found submission form."""
    rt = _parse_report_type(report_type)
    container = get_container(request)
    now_local = datetime.now(IST_TZ).strftime("%Y-%m-%dT%H:%M")
    return templates.TemplateResponse(
        request=request,
        name="report_form.html",
        context={
            "report_type": rt.value,
            "categories": list(ItemCategory),
            "locations": list(CampusLocation),
            "default_timestamp": now_local,
            "max_timestamp": now_local,
            "max_upload_mb": container.settings.max_upload_mb,
            "form_data": {},
            "errors": [],
        },
    )


@router.post("/report/{report_type}", response_class=HTMLResponse)
async def submit_report_page(
    request: Request,
    report_type: str,
    category: str = Form(...),
    description: str = Form(...),
    event_timestamp: str = Form(...),
    location: str = Form(...),
    contact_name: str = Form(...),
    contact_email: str = Form(...),
    private_notes: str = Form(default=""),
    photo: UploadFile | None = File(default=None),
) -> HTMLResponse:
    """Process HTML form submission and display the private management link."""
    rt = _parse_report_type(report_type)
    container = get_container(request)
    enforce_rate_limit(
        request,
        bucket="create_report",
        limit=container.settings.rate_limit_reports_per_min,
    )

    now_local = datetime.now(IST_TZ).strftime("%Y-%m-%dT%H:%M")
    form_data = {
        "category": category,
        "description": description,
        "event_timestamp": event_timestamp,
        "location": location,
        "contact_name": contact_name,
        "contact_email": contact_email,
        "private_notes": private_notes,
    }
    errors: list[str] = []

    try:
        parsed_ts = datetime.fromisoformat(event_timestamp)
        if parsed_ts.tzinfo is None:
            parsed_ts = parsed_ts.replace(tzinfo=IST_TZ)
        parsed_ts = parsed_ts.astimezone(UTC)
    except ValueError:
        errors.append("Invalid date and time format.")
        parsed_ts = datetime.now(UTC)

    validated: ItemCreate | None = None
    if not errors:
        try:
            validated = ItemCreate(
                report_type=rt,
                category=ItemCategory(category),
                description=description,
                event_timestamp=parsed_ts,
                location=CampusLocation(location),
                contact_name=contact_name,
                contact_email=contact_email,
                private_notes=private_notes,
            )
        except (ValidationError, ValueError) as exc:
            if isinstance(exc, ValidationError):
                errors.extend(err.get("msg", "Invalid field") for err in exc.errors())
            else:
                errors.append(str(exc))

    image_bytes: bytes | None = None
    if not errors and photo is not None and photo.filename:
        image_bytes = await photo.read(container.settings.max_upload_bytes + 1)
        if len(image_bytes) > container.settings.max_upload_bytes:
            errors.append(
                f"Image exceeds the {container.settings.max_upload_mb} MB upload limit."
            )

    if not errors and validated is not None:
        try:
            item, token, matches = container.orchestrator.submit_report(
                validated,
                image_bytes=image_bytes,
                require_photo=(rt == ReportType.FOUND),
            )
            container.cache.clear()
            management_path = f"/reports/{item.id}?token={token}"
            base_url = str(request.base_url).rstrip("/")
            return templates.TemplateResponse(
                request=request,
                name="report_created.html",
                status_code=status.HTTP_201_CREATED,
                headers={"Cache-Control": PRIVATE_NO_STORE},
                context={
                    "item": item,
                    "management_token": token,
                    "management_path": management_path,
                    "full_management_url": f"{base_url}{management_path}",
                    "matches_found": len(matches),
                },
            )
        except ImageValidationError as exc:
            errors.append(str(exc))

    return templates.TemplateResponse(
        request=request,
        name="report_form.html",
        status_code=status.HTTP_400_BAD_REQUEST,
        context={
            "report_type": rt.value,
            "categories": list(ItemCategory),
            "locations": list(CampusLocation),
            "default_timestamp": now_local,
            "max_timestamp": now_local,
            "max_upload_mb": container.settings.max_upload_mb,
            "form_data": form_data,
            "errors": errors,
        },
    )


@router.get("/browse", response_class=HTMLResponse)
def browse_page(
    request: Request,
    category: str = Query(default=""),
    location: str = Query(default=""),
    since: str = Query(default=""),
    page: int = Query(default=1, ge=1),
) -> HTMLResponse:
    """Render public directory of found items with filters and pagination."""
    container = get_container(request)
    cat_filter = ItemCategory(category) if category else None
    loc_filter = CampusLocation(location) if location else None
    since_dt: datetime | None = None
    if since:
        try:
            since_dt = datetime.fromisoformat(since).replace(tzinfo=IST_TZ).astimezone(UTC)
        except ValueError:
            since_dt = None

    page_size = 9
    cache_key = ("browse", category, location, since, page, page_size)
    cached = container.cache.get(cache_key)
    if cached is not None:
        items, total = cached
    else:
        items, total = container.repo.list_public_items(
            report_type=ReportType.FOUND,
            category=cat_filter,
            location=loc_filter,
            since=since_dt,
            page=page,
            page_size=page_size,
            include_logs=False,
        )
        container.cache.set(cache_key, (items, total))
    total_pages = max(1, math.ceil(total / page_size))

    return templates.TemplateResponse(
        request=request,
        name="browse.html",
        headers={"Cache-Control": PUBLIC_PAGE_CACHE_CONTROL},
        context={
            "items": items,
            "total": total,
            "page": page,
            "total_pages": total_pages,
            "categories": list(ItemCategory),
            "locations": list(CampusLocation),
            "selected_category": category,
            "selected_location": location,
            "selected_since": since,
        },
    )


@router.get("/reports/{item_id}", response_class=HTMLResponse)
def report_detail_page(
    request: Request,
    item_id: str,
    token: str | None = Query(default=None),
) -> HTMLResponse:
    """Render report details, ranked matches, and Agent Activity Log timeline."""
    container = get_container(request)
    result = container.repo.get_public_item_with_token_hash(item_id)
    if result is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Report not found.")
    pub_item, token_hash = result

    is_owner = verify_token(token, token_hash, container.settings.token_pepper)
    matches = container.repo.list_matches_for_item(item_id)
    match_views = to_match_public_views(item_id, matches, container.repo)

    cache_header = PUBLIC_PAGE_CACHE_CONTROL if token is None else PRIVATE_NO_STORE
    return templates.TemplateResponse(
        request=request,
        name="report_detail.html",
        headers={"Cache-Control": cache_header},
        context={
            "item": pub_item,
            "matches": match_views,
            "is_owner": is_owner,
            "owner_token": token if is_owner else "",
        },
    )


@router.post("/reports/{item_id}/status", response_model=None)
def update_status_form(
    request: Request,
    item_id: str,
    token: str = Form(...),
    target_status: str = Form(...),
) -> Response:
    """Handle owner HTML form status transition (returned or closed)."""
    container = get_container(request)
    item = container.repo.get_item(item_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Report not found.")
    if not verify_token(token, item.token_hash, container.settings.token_pepper):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid owner token.")

    try:
        next_status = ItemStatus(target_status)
        if next_status not in {ItemStatus.RETURNED, ItemStatus.CLOSED}:
            raise ValueError("Unsupported status action.")
        container.orchestrator.transition_item_status(item_id, next_status)
        container.cache.clear()
    except (InvalidStatusTransitionError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    return RedirectResponse(
        url=f"/reports/{item_id}?token={token}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.get("/reports/{item_id}/notifications", response_class=HTMLResponse)
def notifications_page(
    request: Request,
    item_id: str,
    token: str | None = Query(default=None),
) -> HTMLResponse:
    """Render owner notifications page keyed to the private report link."""
    container = get_container(request)
    item = container.repo.get_item(item_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Report not found.")
    if not verify_token(token, item.token_hash, container.settings.token_pepper):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid owner token.")

    notes = container.repo.list_notifications_for_item(item_id)
    container.repo.mark_notifications_read(item_id)
    return templates.TemplateResponse(
        request=request,
        name="notifications.html",
        headers={"Cache-Control": PRIVATE_NO_STORE},
        context={
            "item": to_public_item(item),
            "notifications": notes,
            "owner_token": token,
        },
    )


@router.get("/claims/{match_id}", response_class=HTMLResponse)
def claim_page(
    request: Request,
    match_id: str,
    token: str | None = Query(default=None),
) -> HTMLResponse:
    """Render the 3-question ownership verification page for the lost-item owner."""
    container = get_container(request)
    match = container.repo.get_match(match_id)
    if match is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found.")

    lost_item = container.repo.get_item(match.lost_item_id)
    if lost_item is None or not verify_token(
        token, lost_item.token_hash, container.settings.token_pepper
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Valid management token for the lost report is required.",
        )

    claim = container.orchestrator.initiate_claim(match_id)
    container.cache.clear()
    return templates.TemplateResponse(
        request=request,
        name="claim_verify.html",
        headers={"Cache-Control": PRIVATE_NO_STORE},
        context={
            "claim": to_claim_public(claim, container.settings.max_claim_attempts),
            "owner_token": token,
            "error_message": "",
        },
    )


@router.post("/claims/{claim_id}/verify", response_class=HTMLResponse)
def submit_claim_page(
    request: Request,
    claim_id: str,
    token: str = Form(...),
    answer_1: str = Form(...),
    answer_2: str = Form(...),
    answer_3: str = Form(...),
) -> HTMLResponse:
    """Evaluate 3 verification answers submitted via the HTML form."""
    container = get_container(request)
    enforce_rate_limit(
        request,
        bucket="claim_verify",
        limit=container.settings.rate_limit_claims_per_min,
    )
    claim = container.repo.get_claim(claim_id)
    if claim is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Claim not found.")

    lost_item = container.repo.get_item(claim.lost_item_id)
    if lost_item is None or not verify_token(
        token, lost_item.token_hash, container.settings.token_pepper
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid owner token.")

    answers = [answer_1.strip(), answer_2.strip(), answer_3.strip()]
    error_message = ""
    if any(not a for a in answers):
        error_message = "Please answer all 3 ownership verification questions."
        updated = claim
    else:
        try:
            updated = container.orchestrator.submit_verification_answers(claim_id, answers)
            container.cache.clear()
        except ValueError as exc:
            error_message = str(exc)
            updated = container.repo.get_claim(claim_id) or claim

    return templates.TemplateResponse(
        request=request,
        name="claim_verify.html",
        headers={"Cache-Control": PRIVATE_NO_STORE},
        context={
            "claim": to_claim_public(updated, container.settings.max_claim_attempts),
            "owner_token": token,
            "error_message": error_message,
        },
    )


@router.get("/reports/{item_id}/pickup", response_class=HTMLResponse)
def pickup_page(
    request: Request,
    item_id: str,
    token: str | None = Query(default=None),
) -> HTMLResponse:
    """Render pickup plan and one-time pickup code for an authenticated owner."""
    container = get_container(request)
    item = container.repo.get_item(item_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Report not found.")
    if not verify_token(token, item.token_hash, container.settings.token_pepper):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid owner token.")

    pickup_plan = None
    for match in container.repo.list_matches_for_item(item_id):
        claim = container.repo.get_claim_by_match(match.id)
        if claim and claim.pickup_plan is not None:
            pickup_plan = claim.pickup_plan
            break

    return templates.TemplateResponse(
        request=request,
        name="pickup.html",
        headers={"Cache-Control": PRIVATE_NO_STORE},
        context={
            "item": to_public_item(item),
            "pickup_plan": pickup_plan,
            "owner_token": token,
        },
    )
