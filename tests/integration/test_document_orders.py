"""Specification 6.7.2 and 6.6: walk-in document orders on the shared backend."""

from decimal import Decimal
from unittest.mock import Mock

import pytest
from apps.core.enums import DocumentStandard, OrderStatus, OrderType
from apps.core.models import Order, PhotoFile, Service
from apps.notifications.services import AppriseNotificationService

from tests.support import API, assert_error, image_bytes, photo_upload

pytestmark = [pytest.mark.integration, pytest.mark.django_db]


@pytest.fixture
def document_tariff(scenario):
    """Make the documented walk-in tariff available from the shared catalog."""
    service = Service.objects.create(
        name="Фото на документы",
        service_type="document_photo",
        base_price="32.50",
        price_per_sq_cm="0.00",
        allowed_materials=["Бумага"],
    )
    service.salons.add(scenario.a)
    return service


@pytest.mark.parametrize(
    ("standard", "pixels", "dimensions"),
    [
        (DocumentStandard.RF_PASSPORT_35x45, (413, 531), (3.5, 4.5)),
        (DocumentStandard.FOREIGN_PASSPORT_35x45, (413, 531), (3.5, 4.5)),
        (DocumentStandard.SCHENGEN_VISA_35x45, (413, 531), (3.5, 4.5)),
        (DocumentStandard.US_VISA_50x50, (591, 591), (5.0, 5.0)),
    ],
)
def test_672_document_quote_persists_manual_result_in_own_salon_without_client(
    scenario,
    authenticated,
    document_tariff,
    monkeypatch,
    django_capture_on_commit_callbacks,
    standard,
    pixels,
    dimensions,
):
    """All supported presets can be quoted and saved as a client-free print order."""
    send = Mock()
    monkeypatch.setattr(AppriseNotificationService, "send_order_status_changed", send)
    client = authenticated(scenario.manager_a)
    path = f"{API}/orders/document-photo/"
    quote = client.get(f"{path}quote/", {"standard": standard, "copies": 2})
    assert quote.status_code == 200, quote.content
    assert Decimal(str(quote.json()["total_price"])) == Decimal("65.00")
    assert not Order.objects.exists()

    data = {"file": photo_upload(image_bytes("JPEG", pixels)), "standard": standard, "copies": 2}
    with django_capture_on_commit_callbacks(execute=True):
        response = client.post(path, data, format="multipart")
    assert response.status_code == 201, response.content
    order = Order.objects.get(pk=response.json()["id"])
    assert order.order_type == OrderType.IN_SALON
    assert order.client_id is None and order.status == OrderStatus.PRINTING
    assert order.assigned_salon_id == order.pickup_salon_id == scenario.a.pk
    assert order.history.get().new_status == OrderStatus.PRINTING
    item = order.items.get()
    assert item.service_id == document_tariff.pk
    assert item.quantity == 2 and item.item_price == Decimal("65.00")
    assert (item.width_cm, item.height_cm) == dimensions
    assert item.photo.order_id == order.pk
    send.assert_not_called()


@pytest.mark.parametrize(
    ("standard", "copies"),
    [
        ("NOT_A_STANDARD", 1),
        (DocumentStandard.RF_PASSPORT_35x45, 0),
        (DocumentStandard.RF_PASSPORT_35x45, 13),
    ],
)
def test_672_invalid_document_selection_never_persists_a_photo_or_order(
    scenario, authenticated, document_tariff, standard, copies
):
    """Validation happens before large files and client-free orders are written."""
    client = authenticated(scenario.manager_a)
    data = {"file": photo_upload(), "standard": standard, "copies": copies}
    response = client.post(f"{API}/orders/document-photo/", data, format="multipart")
    assert_error(response, 400, "VALIDATION_ERROR")
    assert not Order.objects.exists()
    assert not PhotoFile.objects.filter(uploaded_by=scenario.manager_a).exists()


@pytest.mark.parametrize("immediate", [False, True], ids=["delayed-code", "walk-in"])
def test_672_document_order_can_be_handed_over_after_confirmed_payment(
    scenario, authenticated, document_tariff, immediate
):
    """Walk-in orders support immediate receipt or a delayed pickup with their own code."""
    manager = authenticated(scenario.manager_a)
    other_salon = authenticated(scenario.manager_b)
    data = {
        "file": photo_upload(image_bytes("JPEG", (413, 531))),
        "standard": DocumentStandard.RF_PASSPORT_35x45,
        "copies": 1,
    }
    created = manager.post(f"{API}/orders/document-photo/", data, format="multipart")
    assert created.status_code == 201, created.content
    order = Order.objects.get(pk=created.json()["id"])
    assert (
        manager.post(
            f"{API}/orders/{order.pk}/status/",
            {"status": OrderStatus.READY_FOR_PICKUP},
            format="json",
        ).status_code
        == 200
    )
    path = f"{API}/orders/{order.pk}/complete-pickup/"
    payload = {
        "paid": True,
        "immediate": immediate,
        "pickup_code": "" if immediate else order.pickup_code,
    }
    assert_error(other_salon.post(path, payload, format="json"), 403, "FORBIDDEN")
    response = manager.post(path, payload, format="json")
    assert response.status_code == 200, response.content
    order.refresh_from_db()
    assert order.status == OrderStatus.COMPLETED and order.completed_at
