"""FastAPI application factory, lifespan wiring, security headers, and logging."""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles

from app.agents.orchestrator import AgentOrchestrator
from app.api.dependencies import AppContainer
from app.api.routes_claims import router as claims_router
from app.api.routes_health import router as health_router
from app.api.routes_pages import router as pages_router
from app.api.routes_reports import router as reports_router
from app.config import Settings, get_settings
from app.logging_config import configure_logging, get_logger
from app.repositories import (
    InMemoryDataRepository,
    InMemoryImageStorage,
    create_repositories,
)
from app.services.cache import TTLCache
from app.services.gcp_auth import (
    build_gcp_credentials,
    reset_request_oidc_token,
    set_request_oidc_token,
)
from app.services.gemini_client import GeminiService
from app.services.security import SECURITY_HEADERS, InMemoryRateLimiter
from app.services.seed_service import seed_demo_data_if_empty

logger = get_logger(__name__)
STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build and configure the FastAPI application."""
    cfg = settings or get_settings()
    configure_logging(cfg.log_level)

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI) -> AsyncIterator[None]:
        credentials, cred_source = build_gcp_credentials(cfg)
        invalid_vercel_creds = cred_source in {
            "invalid_service_account_json",
            "invalid_wif_config",
            "missing_vercel_credentials",
        }
        effective_cfg = cfg
        if invalid_vercel_creds:
            updates: dict[str, object] = {"use_vertex_ai": False}
            if cfg.storage_backend.lower() == "gcp":
                updates["storage_backend"] = "memory"
            effective_cfg = cfg.model_copy(update=updates)

        requested_backend = effective_cfg.storage_backend.lower()
        try:
            repo, image_storage = create_repositories(effective_cfg, credentials=credentials)
            # When seeding is enabled, seed_demo_data_if_empty proves the Supabase connection.
            if requested_backend == "supabase" and not effective_cfg.seed_demo_data:
                check_fn = getattr(repo, "check_connection", None)
                if callable(check_fn):
                    check_fn()
        except Exception as exc:
            if requested_backend == "supabase":
                logger.error(
                    "Failed to connect to Supabase storage (project may be paused, unreachable, "
                    "or missing SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY / schema). "
                    "Falling back to in-memory store.",
                    extra={"context": {"error_type": type(exc).__name__}},
                )
                effective_cfg = effective_cfg.model_copy(update={"storage_backend": "memory"})
            else:
                logger.error(
                    "Failed to initialize GCP repositories; check GOOGLE_SERVICE_ACCOUNT_JSON, "
                    "GOOGLE_CLOUD_PROJECT, and GCS_BUCKET_NAME. Falling back to in-memory store.",
                    extra={"context": {"error_type": type(exc).__name__}},
                )
                effective_cfg = effective_cfg.model_copy(
                    update={"storage_backend": "memory", "use_vertex_ai": False}
                )
            repo, image_storage = InMemoryDataRepository(), InMemoryImageStorage()

        gemini = GeminiService(effective_cfg, credentials=credentials)
        orchestrator = AgentOrchestrator(
            repo=repo,
            image_storage=image_storage,
            gemini=gemini,
            settings=effective_cfg,
        )
        if effective_cfg.seed_demo_data:
            try:
                seed_demo_data_if_empty(repo, orchestrator)
            except Exception as exc:
                if effective_cfg.storage_backend.lower() != "supabase":
                    raise
                logger.error(
                    "Supabase became unreachable during startup seeding; "
                    "falling back to in-memory store.",
                    extra={"context": {"error_type": type(exc).__name__}},
                )
                effective_cfg = effective_cfg.model_copy(update={"storage_backend": "memory"})
                repo, image_storage = InMemoryDataRepository(), InMemoryImageStorage()
                orchestrator = AgentOrchestrator(
                    repo=repo,
                    image_storage=image_storage,
                    gemini=gemini,
                    settings=effective_cfg,
                )
                seed_demo_data_if_empty(repo, orchestrator)

        app_instance.state.container = AppContainer(
            settings=effective_cfg,
            repo=repo,
            image_storage=image_storage,
            gemini=gemini,
            orchestrator=orchestrator,
            rate_limiter=InMemoryRateLimiter(window_seconds=60),
            cache=TTLCache(ttl_seconds=15.0, max_entries=64),
        )
        logger.info(
            "Application started",
            extra={
                "context": {
                    "deploy_target": effective_cfg.deploy_target,
                    "storage_backend": effective_cfg.storage_backend,
                    "credential_source": cred_source,
                    "gemini_available": gemini.is_available,
                }
            },
        )
        yield

    app = FastAPI(
        title=cfg.app_name,
        version="1.0.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Content-Type", "X-Report-Token"],
    )

    @app.middleware("http")
    async def add_security_headers_and_log(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        oidc_ctx = set_request_oidc_token(request.headers.get("x-vercel-oidc-token"))
        try:
            response = await call_next(request)
        finally:
            reset_request_oidc_token(oidc_ctx)
        for header, value in SECURITY_HEADERS.items():
            response.headers[header] = value
        if request.url.path.startswith("/static/") and response.status_code == 200:
            response.headers.setdefault(
                "Cache-Control", "public, max-age=31536000, immutable"
            )
        else:
            response.headers.setdefault("Cache-Control", "private, no-store")
        # Log request path only (never query strings or tokens)
        logger.info(
            "HTTP request handled",
            extra={
                "context": {
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": response.status_code,
                }
            },
        )
        return response

    app.add_middleware(GZipMiddleware, minimum_size=500)

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    app.include_router(pages_router)
    app.include_router(health_router)
    app.include_router(reports_router)
    app.include_router(claims_router)
    return app


app = create_app()
