"""Health check endpoint for Cloud Run liveness and readiness probes."""

from fastapi import APIRouter, Request

from app.api.dependencies import get_container

router = APIRouter(tags=["health"])


@router.get("/healthz")
def healthz(request: Request) -> dict[str, str]:
    """Return service health, deploy target, and actual AI mode ('gemini' or 'fallback')."""
    container = get_container(request)
    ai_mode = (
        "gemini"
        if (container.gemini.is_available and not container.gemini.last_call_failed)
        else "fallback"
    )
    return {
        "status": "ok",
        "deploy_target": container.settings.deploy_target,
        "storage_backend": container.settings.storage_backend,
        "ai_mode": ai_mode,
    }
