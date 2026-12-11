"""FastAPI dependencies, container access, and token/rate-limit enforcement."""

from dataclasses import dataclass

from fastapi import Header, HTTPException, Request, status

from app.agents.orchestrator import AgentOrchestrator
from app.config import Settings
from app.models import ItemRecord
from app.repositories.base import DataRepository, ImageStorage
from app.services.cache import TTLCache
from app.services.gemini_client import GeminiService
from app.services.security import InMemoryRateLimiter, verify_token


@dataclass
class AppContainer:
    """Singleton service container created once at application startup."""

    settings: Settings
    repo: DataRepository
    image_storage: ImageStorage
    gemini: GeminiService
    orchestrator: AgentOrchestrator
    rate_limiter: InMemoryRateLimiter
    cache: TTLCache


def get_container(request: Request) -> AppContainer:
    """Retrieve the AppContainer stored on FastAPI app.state."""
    return request.app.state.container  # type: ignore[no-any-return]


def get_client_ip(request: Request) -> str:
    """Extract client IP safely for sliding-window rate limiting."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def enforce_rate_limit(request: Request, bucket: str, limit: int) -> None:
    """Raise HTTP 429 when a client exceeds the configured request rate."""
    container = get_container(request)
    ip = get_client_ip(request)
    if not container.rate_limiter.allow(f"{bucket}:{ip}", limit):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please wait a minute and try again.",
        )


def get_optional_api_owner_item(
    item_id: str,
    request: Request,
    x_report_token: str | None = Header(default=None, alias="X-Report-Token"),
) -> tuple[ItemRecord, bool]:
    """Fetch item and return (item, is_authenticated_owner) via X-Report-Token header."""
    container = get_container(request)
    item = container.repo.get_item(item_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Report not found.")
    is_owner = verify_token(x_report_token, item.token_hash, container.settings.token_pepper)
    return item, is_owner


def require_api_owner_item(
    item_id: str,
    request: Request,
    x_report_token: str | None = Header(default=None, alias="X-Report-Token"),
) -> ItemRecord:
    """Require valid X-Report-Token header for owner-only JSON API actions."""
    container = get_container(request)
    item = container.repo.get_item(item_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Report not found.")
    if not verify_token(x_report_token, item.token_hash, container.settings.token_pepper):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Valid X-Report-Token header is required for owner actions.",
        )
    return item
