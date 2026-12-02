"""Photo upload and draft cleanup operations."""

from django.conf import settings
from django.core.files.uploadedfile import UploadedFile
from django.db import transaction

from apps.core.exceptions import FileValidationError, PermissionDeniedDomainError
from apps.core.models import PhotoFile, User
from apps.storage.services import MinioFileStorage


def upload_photo(actor: User, uploaded: UploadedFile) -> PhotoFile:
    """Validate an individual file before writing storage and draft metadata."""
    limit = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
    if uploaded.size > limit:
        raise FileValidationError(f"Файл превышает лимит {settings.MAX_UPLOAD_SIZE_MB} МБ.")
    storage = MinioFileStorage()
    meta = storage.upload_photo(uploaded.read(limit + 1), uploaded.name)
    try:
        return PhotoFile.objects.create(
            uploaded_by=actor, file_key=meta.file_key, original_name=meta.original_name,
            file_format=meta.file_format, size_bytes=meta.size_bytes,
        )
    except Exception:
        storage.delete_photo(meta.file_key)
        raise


@transaction.atomic
def discard_photo(actor: User, photo_id: str) -> None:
    """Discard only an unassigned draft file owned by the actor."""
    photo = PhotoFile.objects.select_for_update().filter(pk=photo_id).first()
    if photo is None:
        return
    if photo.uploaded_by_id != actor.pk or photo.order_id is not None:
        raise PermissionDeniedDomainError("Нельзя удалить этот файл.")
    MinioFileStorage().delete_photo(photo.file_key)
    photo.delete()
