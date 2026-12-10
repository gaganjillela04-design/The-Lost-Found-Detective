"""Repository factory selecting InMemory, Google Cloud, or Supabase backends."""

from typing import Any

from app.config import Settings
from app.repositories.base import DataRepository, ImageStorage
from app.repositories.firestore_repo import FirestoreDataRepository
from app.repositories.gcs_storage import GCSImageStorage
from app.repositories.memory import InMemoryDataRepository, InMemoryImageStorage
from app.repositories.supabase_repo import SupabaseDataRepository, create_supabase_client
from app.repositories.supabase_storage import SupabaseImageStorage


def create_repositories(
    settings: Settings,
    credentials: Any | None = None,
) -> tuple[DataRepository, ImageStorage]:
    """Instantiate data and image repositories based on STORAGE_BACKEND."""
    backend = settings.storage_backend.lower()
    if backend == "gcp":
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
    if backend == "supabase":
        client = create_supabase_client(
            settings.supabase_url,
            settings.supabase_service_role_key,
        )
        return (
            SupabaseDataRepository(client),
            SupabaseImageStorage(client, bucket_name=settings.supabase_storage_bucket),
        )
    return InMemoryDataRepository(), InMemoryImageStorage()


__all__ = [
    "DataRepository",
    "FirestoreDataRepository",
    "GCSImageStorage",
    "ImageStorage",
    "InMemoryDataRepository",
    "InMemoryImageStorage",
    "SupabaseDataRepository",
    "SupabaseImageStorage",
    "create_repositories",
    "create_supabase_client",
]
