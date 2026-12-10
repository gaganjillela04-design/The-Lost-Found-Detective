"""Structured JSON logging for Cloud Logging with sensitive field redaction."""

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any

REDACTED_KEYS = frozenset(
    {
        "token",
        "management_token",
        "x-report-token",
        "query",
        "query_string",
        "email",
        "contact_email",
        "api_key",
        "gemini_api_key",
        "token_pepper",
        "token_hash",
        "pickup_code",
        "private_details",
        "google_service_account_json",
        "vercel_oidc_token",
        "x-vercel-oidc-token",
        "supabase_service_role_key",
        "service_role_key",
        "apikey",
        "authorization",
    }
)


def _sanitize_value(key: str, value: Any) -> Any:
    """Redact sensitive values before logging."""
    if key.lower() in REDACTED_KEYS:
        return "[REDACTED]"
    if isinstance(value, dict):
        return {k: _sanitize_value(k, v) for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize_value(key, item) for item in value]
    return value


class JsonFormatter(logging.Formatter):
    """Emit structured JSON log records compatible with Google Cloud Logging."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "severity": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        extra_context = getattr(record, "context", None)
        if isinstance(extra_context, dict):
            for k, v in extra_context.items():
                payload[k] = _sanitize_value(k, v)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> None:
    """Configure root logger to write structured JSON logs to stdout."""
    root = logging.getLogger()
    root.setLevel(level.upper())
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root.handlers = [handler]

    # Prevent uvicorn access logs from printing raw query strings containing tokens.
    uvicorn_access = logging.getLogger("uvicorn.access")
    uvicorn_access.disabled = True


def get_logger(name: str) -> logging.Logger:
    """Return a named logger."""
    return logging.getLogger(name)
