"""Specification 6.4, 6.5 and 6.9: state and stored-file invariants."""

from datetime import timedelta
from unittest.mock import Mock

import pytest
from apps.core.enums import OrderStatus
from apps.core.models import Order, OrderStatusHistory, PhotoFile
from apps.storage.services import MinioFileStorage
from apps.storage.tasks import RetentionCleanupJob
from django.utils import timezone

from tests.support import image_bytes

pytestmark = pytest.mark.unit


def test_652_ten_public_statuses_have_exact_russian_labels_and_completion_is_terminal():
    """Both clients consume the same status vocabulary and terminal state."""
    assert [status.label_ru for status in OrderStatus] == [
        "Новый",
        "Ожидает распределения",
        "Передан в салон",
        "В работе",
        "В печати",
        "Оформление",
        "Требует уточнения",
        "Передается в салон выдачи",
        "Готов к выдаче",
        "Завершен",
    ]
    completed = Order(status=OrderStatus.COMPLETED)
    assert all(not completed.can_transition_to(target) for target in OrderStatus)


def test_651_s3_presigning_uses_an_explicit_nine_hundred_second_lifetime(monkeypatch, settings):
    """The storage adapter passes the protected URL lifetime to the S3 SDK."""
    settings.USE_MINIO = True
    s3 = Mock()
    s3.generate_presigned_url.return_value = "https://s3.example.test/download"
    storage = MinioFileStorage()
    monkeypatch.setattr(storage, "_get_s3_client", lambda: s3)
    url = storage.get_download_url("orders/photo.jpg", ttl_seconds=900)
    assert url == "https://s3.example.test/download"
    s3.generate_presigned_url.assert_called_once_with(
        "get_object",
        Params={"Bucket": storage.bucket_name, "Key": "orders/photo.jpg"},
        ExpiresIn=900,
    )


def test_692_retention_keeps_recent_and_active_files_and_preserves_order_history(
    scenario, make_order, local_storage
):
    """Only originals eligible under the 30-day completed-order rule are removed."""
    clock = timezone.now()
    old = make_order(status=OrderStatus.COMPLETED, completed_at=clock - timedelta(days=31))
    young = make_order(status=OrderStatus.COMPLETED, completed_at=clock - timedelta(days=29))
    active = make_order(status=OrderStatus.IN_PROGRESS, created_at=clock - timedelta(days=40))
    records = []
    histories = []
    for order, tag in [(old, "old"), (young, "young"), (active, "active")]:
        original = local_storage.upload_photo(image_bytes(), f"{tag}.jpg")
        records.append(
            PhotoFile.objects.create(
                order=order,
                uploaded_by=scenario.owner,
                file_key=original.file_key,
                original_name=original.original_name,
                file_format=original.file_format,
                size_bytes=original.size_bytes,
                # Ensure stale deletion metadata cannot make an active order eligible.
                delete_after=clock - timedelta(days=1) if order == active else None,
            )
        )
        histories.append(
            OrderStatusHistory.objects.create(
                order=order, new_status=order.status, comment="История обработки."
            )
        )

    cleanup = RetentionCleanupJob(file_storage=local_storage)
    assert cleanup.purge_expired_photos() == 1
    assert cleanup.purge_expired_photos() == 0
    for photo in records:
        photo.refresh_from_db()
    expired, unexpired, processing = records
    assert expired.is_deleted_from_storage and expired.deleted_at is not None
    assert expired.deleted_at >= clock
    assert not local_storage.exists(expired.file_key)
    for kept in (unexpired, processing):
        assert not kept.is_deleted_from_storage and kept.deleted_at is None
        assert local_storage.get_file_bytes(kept.file_key) == image_bytes()
    assert Order.objects.filter(pk__in=[old.pk, young.pk, active.pk]).count() == 3
    assert OrderStatusHistory.objects.filter(pk__in=[h.pk for h in histories]).count() == 3


def test_692_retention_can_retry_a_failed_storage_delete(
    scenario, make_order, local_storage, monkeypatch
):
    """A storage timeout does not mark an original as logically deleted."""
    order = make_order(
        status=OrderStatus.COMPLETED, completed_at=timezone.now() - timedelta(days=31)
    )
    original = local_storage.upload_photo(image_bytes(), "retry.jpg")
    photo = PhotoFile.objects.create(
        order=order,
        uploaded_by=scenario.owner,
        file_key=original.file_key,
        original_name=original.original_name,
        file_format=original.file_format,
        size_bytes=original.size_bytes,
    )
    cleanup = RetentionCleanupJob(file_storage=local_storage)
    with monkeypatch.context() as patch:
        patch.setattr(
            local_storage, "delete_photo", Mock(side_effect=OSError("test transient I/O"))
        )
        assert cleanup.purge_expired_photos() == 0
    photo.refresh_from_db()
    assert not photo.is_deleted_from_storage and photo.deleted_at is None
    assert cleanup.purge_expired_photos() == 1
    photo.refresh_from_db()
    assert photo.is_deleted_from_storage and photo.deleted_at is not None
