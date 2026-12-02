"""Cross-feature acceptance from online signup through physical handover."""

from datetime import timedelta
from hashlib import sha256
from unittest.mock import Mock
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

import pytest
from apps.core.enums import OrderStatus
from apps.core.models import Order, PhotoFile
from apps.notifications.outbox import deliver_pending_notifications
from apps.notifications.services import AppriseNotificationService
from apps.storage.tasks import RetentionCleanupJob
from django.utils import timezone
from rest_framework.test import APIClient

from tests.support import API, PASSWORD, image_bytes, order_item, photo_upload, register_payload

pytestmark = [pytest.mark.integration, pytest.mark.django_db]


def test_us_01_to_us_08_signup_upload_routing_production_pickup_retention(
    scenario, local_storage, monkeypatch, settings
):
    """Three authentic tokens execute the full distributed workflow with local storage."""
    telegram = Mock(return_value=True)
    monkeypatch.setattr(AppriseNotificationService, "send_order_status_changed", telegram)
    customer = APIClient()
    signed_up = customer.post(f"{API}/auth/register/", register_payload(), format="json")
    assert signed_up.status_code == 201, signed_up.content
    customer.credentials(HTTP_AUTHORIZATION=f"Token {signed_up.json()['token']}")
    settings.TELEGRAM_WEBHOOK_SECRET = uuid4().hex
    link = customer.post(f"{API}/notifications/telegram/bind-link/", {}, format="json")
    assert link.status_code == 200
    binding_token = parse_qs(urlparse(link.json()["binding_link"]).query)["start"][0]
    webhook = APIClient().post(
        f"{API}/notifications/telegram/webhook/",
        {"message": {"chat": {"id": 72500}, "text": f"/start {binding_token}"}},
        format="json", HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN=settings.TELEGRAM_WEBHOOK_SECRET,
    )
    assert webhook.status_code == 200 and webhook.json()["bound"]

    processing = APIClient()
    response = processing.post(
        f"{API}/auth/login/",
        {"login": scenario.manager_a.email, "password": PASSWORD},
        format="json",
    )
    assert response.status_code == 200
    processing.credentials(HTTP_AUTHORIZATION=f"Token {response.json()['token']}")
    pickup = APIClient()
    response = pickup.post(
        f"{API}/auth/login/",
        {"login": scenario.manager_b.phone, "password": PASSWORD},
        format="json",
    )
    assert response.status_code == 200
    pickup.credentials(HTTP_AUTHORIZATION=f"Token {response.json()['token']}")

    original = image_bytes("TIFF")
    uploaded = customer.post(
        f"{API}/photos/upload/",
        {"file": photo_upload(original, "journey.tiff")},
        format="multipart",
    )
    assert uploaded.status_code == 201
    photo_id = uploaded.json()["id"]
    payload = {
        "items": [order_item(scenario.service, photo_id, width_cm="60", height_cm="90")],
        "pickup_salon_id": str(scenario.b.pk),
    }
    placed = customer.post(f"{API}/orders/", payload, format="json")
    assert placed.status_code == 201, placed.content
    order_id = placed.json()["id"]
    detail = f"{API}/orders/{order_id}/"
    assert placed.json()["assigned_salon_id"] == str(scenario.a.pk)
    assert placed.json()["pickup_salon_id"] == str(scenario.b.pk)
    file_response = processing.get(f"{API}/photos/{photo_id}/download/")
    assert file_response.status_code == 200
    assert sha256(b"".join(file_response.streaming_content)).digest() == sha256(original).digest()

    for client, next_status in [
        (processing, OrderStatus.IN_PROGRESS),
        (processing, OrderStatus.PRINTING),
        (processing, OrderStatus.IN_TRANSIT),
        (pickup, OrderStatus.READY_FOR_PICKUP),
    ]:
        result = client.post(f"{detail}status/", {"status": next_status}, format="json")
        assert result.status_code == 200, result.content
        assert customer.get(detail).json()["status"] == next_status

    # The customer obtains the pickup code from their authenticated tracking page.
    code = customer.get(detail).json()["pickup_code"]
    response = pickup.post(
        f"{detail}complete-pickup/", {"pickup_code": code, "paid": True}, format="json"
    )
    assert response.status_code == 200, response.content
    telegram.assert_not_called()
    expected_notifications = [
        OrderStatus.ASSIGNED_TO_SALON, OrderStatus.IN_PROGRESS, OrderStatus.PRINTING,
        OrderStatus.IN_TRANSIT, OrderStatus.READY_FOR_PICKUP, OrderStatus.COMPLETED,
    ]
    assert deliver_pending_notifications() == len(expected_notifications)
    actual_notifications = [call.kwargs["new_status"] for call in telegram.call_args_list]
    assert actual_notifications == expected_notifications
    ready_notice = telegram.call_args_list[actual_notifications.index(OrderStatus.READY_FOR_PICKUP)]
    assert ready_notice.args[0].telegram_chat_id == "72500"
    assert scenario.b.address in ready_notice.kwargs["comment"]
    assert code in ready_notice.kwargs["comment"]
    order = Order.objects.get(pk=order_id)
    assert order.status == OrderStatus.COMPLETED
    photo = PhotoFile.objects.get(pk=photo_id)
    assert local_storage.exists(photo.file_key)
    completed_at = timezone.now() - timedelta(days=31)
    Order.objects.filter(pk=order.pk).update(completed_at=completed_at)
    PhotoFile.objects.filter(pk=photo.pk).update(delete_after=completed_at + timedelta(days=30))
    assert RetentionCleanupJob(file_storage=local_storage).purge_expired_photos() == 1
    assert not local_storage.exists(photo.file_key)
    assert Order.objects.filter(pk=order.pk, status=OrderStatus.COMPLETED).exists()
    assert Order.objects.get(pk=order.pk).history.count() == 7
    assert customer.get(detail).json()["status_label"] == "Завершен"
