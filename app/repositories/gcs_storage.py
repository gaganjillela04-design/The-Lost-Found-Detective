"""Google Cloud Storage implementation of ImageStorage for private buckets."""

from datetime import timedelta
from typing import Any

from google.cloud import storage

from app.logging_config import get_logger
from app.repositories.base import ImageStorage

logger = get_logger(__name__)


class GCSImageStorage(ImageStorage):
    """Stores images in a private GCS bucket and serves via backend or signed URLs."""

    def __init__(
        self,
        bucket_name: str,
        project_id: str = "",
        credentials: Any | None = None,
    ) -> None:
        self._client = storage.Client(project=project_id or None, credentials=credentials)
        self._bucket = self._client.bucket(bucket_name)

    def put_bytes(self, key: str, data: bytes, content_type: str) -> str:
        blob = self._bucket.blob(key)
        blob.upload_from_string(data, content_type=content_type)
        return key

    def get_bytes(self, key: str) -> tuple[bytes, str] | None:
        blob = self._bucket.blob(key)
        if not blob.exists():
            return None
        data = blob.download_as_bytes()
        content_type = blob.content_type or "image/jpeg"
        return data, content_type

    def get_signed_url(self, key: str, expires_seconds: int = 300) -> str | None:
        """Attempt V4 signed URL generation; return None if running without private signing key."""
        try:
            blob = self._bucket.blob(key)
            return blob.generate_signed_url(
                version="v4",
                expiration=timedelta(seconds=expires_seconds),
                method="GET",
            )
        except Exception as exc:
            logger.info(
                "Falling back to backend image streaming because signed URL unavailable",
                extra={"context": {"reason": type(exc).__name__}},
            )
            return None

    def delete_bytes(self, key: str) -> None:
        blob = self._bucket.blob(key)
        if blob.exists():
            blob.delete()
