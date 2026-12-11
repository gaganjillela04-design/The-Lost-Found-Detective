"""Repository factory selecting InMemory, Google Cloud, or Supabase backends."""

from typing import Any

from app.config import Settings
from app.repositories.base import DataRepository, ImageStorage
from app.repositories.memory import InMemoryDataRepository, InMemoryImageStorage


def create_supabase_client(supabase_url: str, service_role_key: str) -> Any:
    """Lazily create or reuse a cached server-side Supabase client."""
    from app.repositories.supabase_repo import (
        create_supabase_client as _create_supabase_client,
    )

    return _create_supabase_client(supabase_url, service_role_key)


def create_repositories(
    settings: Settings,
    credentials: Any | None = None,
) -> tuple[DataRepository, ImageStorage]:
    """Instantiate data and image repositories based on STORAGE_BACKEND."""
    backend = settings.storage_backend.lower()
    if backend == "gcp":
        if not settings.gcs_bucket_name:
            raise ValueError("GCS_BUCKET_NAME must be configured when STORAGE_BACKEND=gcp")
        from app.repositories.firestore_repo import FirestoreDataRepository
        from app.repositories.gcs_storage import GCSImageStorage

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
        from app.repositories.supabase_repo import SupabaseDataRepository
        from app.repositories.supabase_storage import SupabaseImageStorage

        client = create_supabase_client(
            settings.supabase_url,
            settings.supabase_service_role_key,
        )
        return (
            SupabaseDataRepository(client),
            SupabaseImageStorage(client, bucket_name=settings.supabase_storage_bucket),
        )
    return InMemoryDataRepository(), InMemoryImageStorage()


def __getattr__(name: str) -> Any:
    """Lazily expose backend repository classes without importing heavy SDKs at startup."""
    if name == "FirestoreDataRepository":
        from app.repositories.firestore_repo import FirestoreDataRepository

        return FirestoreDataRepository
    if name == "GCSImageStorage":
        from app.repositories.gcs_storage import GCSImageStorage

        return GCSImageStorage
    if name == "SupabaseDataRepository":
        from app.repositories.supabase_repo import SupabaseDataRepository

        return SupabaseDataRepository
    if name == "SupabaseImageStorage":
        from app.repositories.supabase_storage import SupabaseImageStorage

        return SupabaseImageStorage
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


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
