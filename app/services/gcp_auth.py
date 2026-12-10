"""In-memory Google Cloud credential resolver for Cloud Run (ADC) and Vercel (OIDC WIF / JSON)."""

import base64
import binascii
import contextvars
import json
import os
from typing import Any

from google.auth import exceptions as auth_exceptions
from google.auth import identity_pool
from google.oauth2 import service_account

from app.config import Settings
from app.logging_config import get_logger

logger = get_logger(__name__)

CLOUD_PLATFORM_SCOPE = ("https://www.googleapis.com/auth/cloud-platform",)
_REQUEST_OIDC_TOKEN: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "request_vercel_oidc_token",
    default=None,
)


def set_request_oidc_token(token: str | None) -> contextvars.Token[str | None]:
    """Bind the incoming x-vercel-oidc-token header for the duration of a request."""
    cleaned = token.strip() if token else None
    return _REQUEST_OIDC_TOKEN.set(cleaned or None)


def reset_request_oidc_token(ctx_token: contextvars.Token[str | None]) -> None:
    """Reset the per-request OIDC token context variable."""
    _REQUEST_OIDC_TOKEN.reset(ctx_token)


class VercelOIDCTokenSupplier(identity_pool.SubjectTokenSupplier):
    """Supplies Vercel OIDC JWTs from per-request header or VERCEL_OIDC_TOKEN env var."""

    def get_subject_token(self, context: Any, request: Any) -> str:
        token = _REQUEST_OIDC_TOKEN.get() or os.environ.get("VERCEL_OIDC_TOKEN", "").strip()
        if not token:
            raise auth_exceptions.RefreshError(
                "Vercel OIDC token unavailable in request header or VERCEL_OIDC_TOKEN."
            )
        return token


def _decode_service_account_json(raw_value: str) -> dict[str, Any]:
    """Decode base64-encoded or raw JSON service account credentials strictly in memory."""
    stripped = raw_value.strip()
    if stripped.startswith("{"):
        parsed = json.loads(stripped)
    else:
        decoded = base64.b64decode(stripped, validate=True).decode("utf-8")
        parsed = json.loads(decoded)
    if not isinstance(parsed, dict):
        raise ValueError("Decoded GOOGLE_SERVICE_ACCOUNT_JSON must be a JSON object.")
    return parsed


def build_gcp_credentials(settings: Settings) -> tuple[Any | None, str]:
    """Resolve GCP credentials in memory without touching disk or crashing on bad config."""
    if settings.gcp_wif_audience and settings.gcp_service_account_email:
        try:
            impersonation_url = (
                "https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/"
                f"{settings.gcp_service_account_email}:generateAccessToken"
            )
            wif_creds = identity_pool.Credentials(
                audience=settings.gcp_wif_audience,
                subject_token_type="urn:ietf:params:oauth:token-type:jwt",
                token_url="https://sts.googleapis.com/v1/token",
                service_account_impersonation_url=impersonation_url,
                subject_token_supplier=VercelOIDCTokenSupplier(),
                scopes=list(CLOUD_PLATFORM_SCOPE),
            )
            logger.info(
                "Configured GCP credentials via Vercel OIDC Workload Identity Federation",
                extra={"context": {"deploy_target": settings.deploy_target}},
            )
            return wif_creds, "vercel_oidc_wif"
        except Exception as exc:
            logger.error(
                "Invalid GCP_WIF_AUDIENCE or GCP_SERVICE_ACCOUNT_EMAIL configuration; "
                "cannot initialize Workload Identity Federation.",
                extra={"context": {"error_type": type(exc).__name__}},
            )
            return None, "invalid_wif_config"

    if settings.google_service_account_json:
        try:
            info = _decode_service_account_json(settings.google_service_account_json)
            sa_creds = service_account.Credentials.from_service_account_info(
                info,
                scopes=list(CLOUD_PLATFORM_SCOPE),
            )
            logger.info(
                "Configured GCP credentials via in-memory GOOGLE_SERVICE_ACCOUNT_JSON",
                extra={"context": {"deploy_target": settings.deploy_target}},
            )
            return sa_creds, "service_account_json_env"
        except (binascii.Error, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            logger.error(
                "Invalid GOOGLE_SERVICE_ACCOUNT_JSON environment variable: must be valid "
                "base64-encoded (or raw) GCP service account JSON. Falling back safely.",
                extra={"context": {"error_type": type(exc).__name__}},
            )
            return None, "invalid_service_account_json"

    if settings.deploy_target == "vercel" and (
        settings.storage_backend.lower() == "gcp" or settings.use_vertex_ai
    ):
        logger.error(
            "Missing GOOGLE_SERVICE_ACCOUNT_JSON (and GCP_WIF_AUDIENCE/GCP_SERVICE_ACCOUNT_EMAIL) "
            "on Vercel with STORAGE_BACKEND=gcp or USE_VERTEX_AI=true. Falling back safely.",
            extra={"context": {"deploy_target": settings.deploy_target}},
        )
        return None, "missing_vercel_credentials"

    return None, "default_adc"
