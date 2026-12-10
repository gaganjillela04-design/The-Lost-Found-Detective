"""In-memory Google Cloud credential resolver for Cloud Run (ADC) and Vercel (OIDC WIF / JSON)."""

import base64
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
        return dict(json.loads(stripped))
    decoded = base64.b64decode(stripped).decode("utf-8")
    return dict(json.loads(decoded))


def build_gcp_credentials(settings: Settings) -> tuple[Any | None, str]:
    """Resolve GCP credentials in memory without touching disk.

    Order:
    1. Vercel OIDC + Google Workload Identity Federation (when GCP_WIF_AUDIENCE and
       GCP_SERVICE_ACCOUNT_EMAIL are configured).
    2. Base64/JSON service account key in GOOGLE_SERVICE_ACCOUNT_JSON env var (in-memory only).
    3. Default Application Default Credentials (Cloud Run attached service account).
    """
    if settings.gcp_wif_audience and settings.gcp_service_account_email:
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

    if settings.google_service_account_json:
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

    return None, "default_adc"
