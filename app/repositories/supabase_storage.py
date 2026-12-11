"""Supabase Storage implementation of ImageStorage for private buckets."""

from typing import Any

from app.repositories.base import ImageStorage


def _infer_content_type(key: str, data: bytes) -> str:
    """Infer MIME type from sanitized image magic bytes or key extension."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    lowered = key.lower()
    if lowered.endswith(".png"):
        return "image/png"
    if lowered.endswith(".webp"):
        return "image/webp"
    return "image/jpeg"


def _is_not_found_error(exc: Exception) -> bool:
    """Return True if a Supabase Storage API error represents a missing object."""
    status_str = str(getattr(exc, "status", ""))
    message = str(getattr(exc, "message", "")).lower()
    return status_str in {"400", "404"} or "not found" in message


class SupabaseImageStorage(ImageStorage):
    """Stores images in a private Supabase Storage bucket and serves only via backend."""

    def __init__(self, client: Any, bucket_name: str = "item-images") -> None:
        self._client = client
        self._bucket_name = bucket_name

    def put_bytes(self, key: str, data: bytes, content_type: str) -> str:
        self._client.storage.from_(self._bucket_name).upload(
            path=key,
            file=data,
            file_options={"content-type": content_type, "upsert": "true"},
        )
        return key

    def get_bytes(self, key: str) -> tuple[bytes, str] | None:
        from storage3.exceptions import StorageApiError

        try:
            data = self._client.storage.from_(self._bucket_name).download(key)
        except StorageApiError as exc:
            if _is_not_found_error(exc):
                return None
            raise
        except FileNotFoundError:
            return None
        return data, _infer_content_type(key, data)

    def get_signed_url(self, key: str, expires_seconds: int = 300) -> str | None:
        # Always stream through the authenticated FastAPI /api/reports/{item_id}/image route
        # so blurred vs original access rules are enforced per request.
        return None

    def delete_bytes(self, key: str) -> None:
        from storage3.exceptions import StorageApiError

        try:
            self._client.storage.from_(self._bucket_name).remove([key])
        except StorageApiError as exc:
            if not _is_not_found_error(exc):
                raise
        except FileNotFoundError:
            return
