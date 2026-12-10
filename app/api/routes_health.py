"""Health check endpoint for Cloud Run liveness and readiness probes."""

from fastapi import APIRouter, Request

from app.api.dependencies import get_container

router = APIRouter(tags=["health"])


@router.get("/healthz")
def healthz(request: Request) -> dict[str, str]:
    """Return service health and active backend/AI mode."""
    container = get_container(request)
    if container.settings.use_vertex_ai and container.gemini.is_available:
        ai_mode = "vertex_ai"
    elif container.gemini.is_available:
        ai_mode = "gemini_api_key"
    else:
        ai_mode = "deterministic_fallback"
    return {
        "status": "ok",
        "storage_backend": container.settings.storage_backend,
        "ai_mode": ai_mode,
    }
