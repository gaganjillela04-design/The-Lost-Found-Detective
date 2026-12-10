"""Repository factory selecting InMemory or Google Cloud backends."""

from typing import Any

from app.config import Settings
from app.repositories.base import DataRepository, ImageStorage
from app.repositories.firestore_repo import FirestoreDataRepository
from app.repositories.gcs_storage import GCSImageStorage
from app.repositories.memory import InMemoryDataRepository, InMemoryImageStorage


def create_repositories(
    settings: Settings,
    credentials: Any | None = None,
) -> tuple[DataRepository, ImageStorage]:
    """Instantiate data and image repositories based on STORAGE_BACKEND."""
    if settings.storage_backend.lower() == "gcp":
        if not settings.gcs_bucket_name:
            raise ValueError("GCS_BUCKET_NAME must be configured when STORAGE_BACKEND=gcp")
        return (
            FirestoreDataRepository(
                project_id=settings.google_cloud_project,
                database=settings.firestore_database,
                credentials=credentials,
            ),
            GCSImageStorage(
                bucket_name=settings.gcs_bucket_name,
                project_id=settings.google_cloud_project,
                credentials=credentials,
            ),
        )
    return InMemoryDataRepository(), InMemoryImageStorage()


__all__ = [
    "DataRepository",
    "FirestoreDataRepository",
    "GCSImageStorage",
    "ImageStorage",
    "InMemoryDataRepository",
    "InMemoryImageStorage",
    "create_repositories",
]
