"""Specification 6.4–6.6: routing, production states, audit and in-person pickup."""

from datetime import timedelta

import pytest
from apps.core.enums import OrderStatus
from apps.core.models import Equipment, OrderStatusHistory, PhotoFile, Salon
from apps.notifications.models import OrderNotification
from apps.notifications.outbox import deliver_pending_notifications
from apps.notifications.services import AppriseNotificationService
from django.utils import timezone

from tests.support import API, assert_error, image_bytes, photo_upload

pytestmark = [pytest.mark.integration, pytest.mark.django_db]


def status_change(client, order, target: OrderStatus, comment: str = ""):
    """Perform a staff status command on the documented endpoint."""
    return client.post(
        f"{API}/orders/{order.pk}/status/",
        {"status": target, "comment": comment},
        format="json",
    )


def test_641_wide_print_and_rotation_use_a_single_eligible_salon(scenario, online_order):
    """Large prints cannot go to small or inactive salons; rotation is allowed."""
    large = online_order(pickup=scenario.b, width_cm="60", height_cm="90").order
    assert large.assigned_salon_id == scenario.a.pk
    assert large.history.filter(new_status=OrderStatus.ASSIGNED_TO_SALON).exists()
    assert Salon.objects.get(pk=scenario.a.pk).get_current_load() == 1

    rotated = online_order(pickup=scenario.b, width_cm="45", height_cm="30").order
    assert rotated.assigned_salon_id == scenario.b.pk
    assert Salon.objects.get(pk=scenario.b.pk).get_current_load() == 1


def test_641_balances_load_and_pickup_logistics(scenario, make_order, online_order):
    """Prefer a nearby branch when empty, then use an available less loaded branch."""
    local = online_order(pickup=scenario.a).order
    assert local.assigned_salon_id == scenario.a.pk
    for _ in range(5):
        make_order()
    # Directly seeded rows and the cached count describe the same workload.
    Salon.objects.filter(pk=scenario.a.pk).update(current_load=6)
    rerouted = online_order(pickup=scenario.a).order
    assert rerouted.assigned_salon_id == scenario.b.pk


def test_642_supported_order_waits_for_routing_when_equipment_is_down(
    scenario, authenticated, online_order
):
    """A valid job queues for admin and rejects a manual assignment to a broken printer."""
    Equipment.objects.filter(salon__in=[scenario.a, scenario.b]).update(is_operational=False)
    placed = online_order(pickup=scenario.b, width_cm="60", height_cm="90")
    order = placed.order
    assert order.status == OrderStatus.PENDING_ROUTING and order.assigned_salon_id is None
    admin = authenticated(scenario.admin)
    listing = admin.get(f"{API}/orders/", {"status": OrderStatus.PENDING_ROUTING})
    assert listing.status_code == 200
    assert [item["id"] for item in listing.json()] == [str(order.pk)]
    path = f"{API}/orders/{order.pk}/reassign/"
    bad = admin.post(path, {"salon_id": str(scenario.b.pk)}, format="json")
    assert_error(bad, 409, "EQUIPMENT_UNAVAILABLE")

    Equipment.objects.filter(pk=scenario.large_printer.pk).update(is_operational=True)
    fixed = admin.post(
        path, {"salon_id": str(scenario.a.pk), "comment": "Восстановлен принтер."}, format="json"
    )
    assert fixed.status_code == 200, fixed.content
    order.refresh_from_db()
    assert order.status == OrderStatus.ASSIGNED_TO_SALON
    assert order.assigned_salon_id == scenario.a.pk
    assert order.history.filter(
        actor=scenario.admin, new_status=OrderStatus.ASSIGNED_TO_SALON
    ).exists()


def test_642_reassign_updates_both_loads_and_appends_audit_record(
    scenario, authenticated, online_order
):
    """An admin moves an eligible order; the old and new salons remain auditable."""
    order = online_order().order
    assert order.assigned_salon_id == scenario.a.pk
    path = f"{API}/orders/{order.pk}/reassign/"
    payload = {"salon_id": str(scenario.b.pk), "comment": "Перенос по заявке."}
    assert_error(authenticated(scenario.manager_a).post(path, payload, format="json"), 403)
    response = authenticated(scenario.admin).post(path, payload, format="json")
    assert response.status_code == 200, response.content
    order.refresh_from_db()
    assert order.assigned_salon_id == scenario.b.pk
    entry = order.history.filter(actor=scenario.admin).get()
    assert entry.old_status == entry.new_status == OrderStatus.ASSIGNED_TO_SALON
    assert scenario.a.name in entry.comment
    assert scenario.b.name in entry.comment and payload["comment"] in entry.comment
    assert entry.changed_at is not None
    assert Salon.objects.get(pk=scenario.a.pk).current_load == 0
    assert Salon.objects.get(pk=scenario.b.pk).current_load == 1


def test_651_manager_queue_filters_by_status_and_order_number(scenario, authenticated, make_order):
    """Search filters apply after access to the processing and pickup queues."""
    expected = make_order(order_number="TEST-PIXEL-15", status=OrderStatus.IN_PROGRESS)
    make_order(order_number="TEST-PIXEL-16", status=OrderStatus.PRINTING)
    make_order(
        order_number="TEST-PIXEL-17",
        status=OrderStatus.IN_PROGRESS,
        assigned_salon=scenario.b,
        pickup_salon=scenario.b,
    )
    manager = authenticated(scenario.manager_a)
    listing = manager.get(f"{API}/orders/", {"status": OrderStatus.IN_PROGRESS, "q": "PIXEL"})
    assert listing.status_code == 200
    assert [order["id"] for order in listing.json()] == [str(expected.pk)]


def test_652_valid_transitions_append_history_and_invalid_transition_does_not(
    scenario, authenticated, online_order, make_order
):
    """The fulfillment timeline preserves previous states, actors and remarks."""
    order = online_order().order
    manager = authenticated(scenario.manager_a)
    for target in (
        OrderStatus.IN_PROGRESS,
        OrderStatus.PRINTING,
        OrderStatus.FINISHING,
        OrderStatus.READY_FOR_PICKUP,
    ):
        result = status_change(manager, order, target, "Операция завершена.")
        assert result.status_code == 200, result.content
    expected = [
        OrderStatus.NEW,
        OrderStatus.ASSIGNED_TO_SALON,
        OrderStatus.IN_PROGRESS,
        OrderStatus.PRINTING,
        OrderStatus.FINISHING,
        OrderStatus.READY_FOR_PICKUP,
    ]
    history = list(order.history.order_by("changed_at"))
    assert [entry.new_status for entry in history] == expected
    assert [entry.old_status for entry in history[1:]] == expected[:-1]
    assert all(
        entry.actor_id == scenario.manager_a.pk and entry.changed_at for entry in history[2:]
    )
    assert history[2].comment == "Операция завершена."

    assert_error(status_change(manager, order, OrderStatus.NEW), 409, "INVALID_STATUS_TRANSITION")
    assert order.history.count() == len(history)
    terminal = make_order(status=OrderStatus.COMPLETED)
    assert_error(
        status_change(manager, terminal, OrderStatus.NEW), 409, "INVALID_STATUS_TRANSITION"
    )
    new_order = make_order(status=OrderStatus.NEW)
    admin = authenticated(scenario.admin)
    assert_error(
        status_change(admin, new_order, OrderStatus.COMPLETED), 409, "INVALID_STATUS_TRANSITION"
    )


def test_652_equipment_breakdown_records_reason_and_moves_the_processing_order(
    scenario, authenticated, online_order
):
    """Rerouting excludes the salon that reported a breakdown."""
    order = online_order().order
    manager = authenticated(scenario.manager_a)
    assert status_change(manager, order, OrderStatus.IN_PROGRESS).status_code == 200
    no_reason = status_change(manager, order, OrderStatus.PENDING_ROUTING)
    assert_error(no_reason, 400, "VALIDATION_ERROR")
    rerouted = status_change(manager, order, OrderStatus.PENDING_ROUTING, "Принтер неисправен.")
    assert rerouted.status_code == 200, rerouted.content
    order.refresh_from_db()
    assert order.assigned_salon_id == scenario.b.pk
    assert order.status == OrderStatus.ASSIGNED_TO_SALON
    assert order.history.filter(
        new_status=OrderStatus.PENDING_ROUTING,
        actor=scenario.manager_a,
        comment="Принтер неисправен.",
    ).exists()


@pytest.mark.parametrize("replace", [False, True], ids=["continue-as-is", "replace-photo"])
def test_652_customer_may_confirm_or_replace_only_their_own_photo(
    scenario, authenticated, online_order, replace
):
    """Clarification can be accepted by the owner, with or without a new draft."""
    placed = online_order()
    order = placed.order
    manager = authenticated(scenario.manager_a)
    assert status_change(manager, order, OrderStatus.IN_PROGRESS).status_code == 200
    assert_error(
        status_change(manager, order, OrderStatus.NEEDS_CLARIFICATION),
        400,
        "VALIDATION_ERROR",
    )
    clarification = status_change(
        manager, order, OrderStatus.NEEDS_CLARIFICATION, "Низкое качество фото."
    )
    assert clarification.status_code == 200, clarification.content

    owner = authenticated(scenario.owner)
    stranger = authenticated(scenario.stranger)
    path = f"{API}/orders/{order.pk}/clarification-response/"
    assert_error(stranger.post(path, {"agree_as_is": True}, format="json"), 403)
    original_photo_id = placed.photo["id"]
    payload = {"agree_as_is": True}
    expected_photo = original_photo_id
    if replace:
        foreign_draft = stranger.post(
            f"{API}/photos/upload/", {"file": photo_upload()}, format="multipart"
        )
        assert foreign_draft.status_code == 201
        rejected = owner.post(
            path,
            {"photo_id": original_photo_id, "replacement_photo_id": foreign_draft.json()["id"]},
            format="json",
        )
        assert rejected.status_code in {400, 403}
        replacement = owner.post(
            f"{API}/photos/upload/",
            {"file": photo_upload(image_bytes("PNG"), "replacement.png")},
            format="multipart",
        )
        assert replacement.status_code == 201
        expected_photo = replacement.json()["id"]
        payload = {"photo_id": original_photo_id, "replacement_photo_id": expected_photo}
    response = owner.post(path, payload, format="json")
    assert response.status_code == 200, response.content
    order.refresh_from_db()
    assert order.status == OrderStatus.IN_PROGRESS
    assert str(order.items.get().photo_id) == expected_photo
    assert order.history.filter(actor=scenario.owner, new_status=OrderStatus.IN_PROGRESS).exists()


@pytest.mark.parametrize("fail", [False, True], ids=["delivers", "telegram-offline"])
def test_653_updates_trackable_status_even_if_telegram_fails(
    scenario, authenticated, online_order, monkeypatch, fail
):
    """Status is saved independently of Telegram delivery and scheduled retries."""
    order = online_order().order
    scenario.owner.telegram_chat_id = "7001"
    scenario.owner.save(update_fields=["telegram_chat_id"])
    calls = []

    def send(_service, user, notified_order, *, old_status, new_status, comment):
        calls.append((user.pk, notified_order.pk, old_status, new_status, comment))
        if fail and len(calls) == 1:
            raise OSError("Telegram test transport unavailable")
        return True

    monkeypatch.setattr(AppriseNotificationService, "send_order_status_changed", send)
    response = status_change(authenticated(scenario.manager_a), order, OrderStatus.IN_PROGRESS)
    assert response.status_code == 200, response.content
    assert calls == []
    queued = OrderNotification.objects.get(order=order)
    assert queued.attempts == 0 and queued.delivered_at is None
    assert deliver_pending_notifications() == 1
    assert len(calls) == 1
    assert calls[0][:4] == (
        scenario.owner.pk,
        order.pk,
        OrderStatus.ASSIGNED_TO_SALON,
        OrderStatus.IN_PROGRESS,
    )
    tracking = authenticated(scenario.owner).get(f"{API}/orders/{order.pk}/")
    assert tracking.status_code == 200
    assert tracking.json()["status_label"] == "В работе"
    assert tracking.json()["status"] == OrderStatus.IN_PROGRESS
    assert tracking.json()["history"]
    repeat = status_change(authenticated(scenario.manager_a), order, OrderStatus.IN_PROGRESS)
    assert_error(repeat, 409, "INVALID_STATUS_TRANSITION")
    assert OrderNotification.objects.filter(order=order).count() == 1
    assert deliver_pending_notifications() == 0
    queued.refresh_from_db()
    assert queued.attempts == 1
    if fail:
        assert queued.delivered_at is None and queued.next_attempt_at > timezone.now()
        OrderNotification.objects.filter(pk=queued.pk).update(next_attempt_at=timezone.now())
        assert deliver_pending_notifications() == 1
        queued.refresh_from_db()
        assert queued.attempts == 2 and calls == [calls[0], calls[0]]
    assert queued.delivered_at is not None
    assert deliver_pending_notifications() == 0


@pytest.mark.security
def test_pickup_salon_can_read_order_without_having_access_to_originals(
    scenario, authenticated, online_order
):
    created = online_order(pickup=scenario.b, width_cm="60", height_cm="90")
    assert created.order.assigned_salon_id == scenario.a.pk
    detail = f"{API}/orders/{created.order.pk}/"
    download = f"{API}/photos/{created.photo['id']}/download/"
    pickup = authenticated(scenario.manager_b)
    response = pickup.get(detail)
    assert response.status_code == 200 and response.json()["photos"] == []
    assert pickup.get(download).status_code == 403
    assert pickup.get(created.detail["photos"][0]["download_url"]).status_code == 403
    assert authenticated(scenario.manager_a).get(download).status_code == 200


def test_661_cross_salon_receipt_then_paid_pickup_is_terminal(
    scenario, authenticated, online_order
):
    """Only the pickup branch may receive and close a transferred order."""
    order = online_order(pickup=scenario.b, width_cm="60", height_cm="90").order
    processing = authenticated(scenario.manager_a)
    pickup = authenticated(scenario.manager_b)
    for status in (OrderStatus.IN_PROGRESS, OrderStatus.PRINTING, OrderStatus.FINISHING):
        assert status_change(processing, order, status).status_code == 200
    shipment = status_change(processing, order, OrderStatus.IN_TRANSIT)
    assert shipment.status_code == 200, shipment.content
    denied = status_change(processing, order, OrderStatus.READY_FOR_PICKUP)
    assert denied.status_code in {403, 409}
    assert status_change(pickup, order, OrderStatus.READY_FOR_PICKUP).status_code == 200

    path = f"{API}/orders/{order.pk}/complete-pickup/"
    settings = {"pickup_code": order.pickup_code, "paid": True, "immediate": False}
    assert_error(processing.post(path, settings, format="json"), 403, "FORBIDDEN")
    assert_error(
        status_change(pickup, order, OrderStatus.COMPLETED), 409, "INVALID_STATUS_TRANSITION"
    )
    missing_payment = pickup.post(path, {**settings, "paid": False}, format="json")
    assert_error(missing_payment, 400, "VALIDATION_ERROR")
    order.refresh_from_db()
    assert order.status == OrderStatus.READY_FOR_PICKUP and order.completed_at is None

    response = pickup.post(path, settings, format="json")
    assert response.status_code == 200, response.content
    order.refresh_from_db()
    assert order.status == OrderStatus.COMPLETED and order.completed_at is not None
    assert order.history.filter(new_status=OrderStatus.COMPLETED, actor=scenario.manager_b).exists()
    assert PhotoFile.objects.get(order=order).delete_after == order.completed_at + timedelta(
        days=30
    )
    assert Salon.objects.get(pk=scenario.a.pk).get_current_load() == 0


@pytest.mark.parametrize("state", [OrderStatus.IN_TRANSIT, OrderStatus.READY_FOR_PICKUP])
def test_662_wrong_code_and_defect_preserve_auditable_flow(
    scenario, authenticated, make_order, state
):
    """Wrong codes are refused without state changes; damaged prints record a reason."""
    order = make_order(pickup_salon=scenario.b, status=state)
    client = authenticated(scenario.manager_b)
    if state == OrderStatus.READY_FOR_PICKUP:
        rejected = client.post(
            f"{API}/orders/{order.pk}/complete-pickup/",
            {"pickup_code": "000000", "paid": True, "immediate": False},
            format="json",
        )
        assert_error(rejected, 409, "INVALID_PICKUP_CODE")
        order.refresh_from_db()
        assert order.status == state and not OrderStatusHistory.objects.filter(order=order).exists()
    response = status_change(client, order, OrderStatus.NEEDS_CLARIFICATION, "Повреждён оттиск.")
    assert response.status_code == 200, response.content
    record = order.history.get()
    assert record.old_status == state and record.new_status == OrderStatus.NEEDS_CLARIFICATION
    assert record.actor_id == scenario.manager_b.pk and record.comment == "Повреждён оттиск."


def test_662_no_show_reminder_does_not_change_ready_status(
    scenario, authenticated, make_order, monkeypatch
):
    """A pickup manager can send a reminder without recording a lifecycle transition."""
    order = make_order(pickup_salon=scenario.b, status=OrderStatus.READY_FOR_PICKUP)
    scenario.owner.telegram_chat_id = "7110"
    scenario.owner.save(update_fields=["telegram_chat_id"])
    calls = []

    def remind(_service, user, ready_order):
        calls.append((user.pk, ready_order.pk, ready_order.pickup_code))
        return True

    monkeypatch.setattr(AppriseNotificationService, "send_pickup_reminder", remind)
    path = f"{API}/orders/{order.pk}/pickup-reminder/"
    assert_error(authenticated(scenario.manager_a).post(path, {}, format="json"), 403)
    response = authenticated(scenario.manager_b).post(path, {}, format="json")
    assert response.status_code == 200, response.content
    assert calls == [(scenario.owner.pk, order.pk, order.pickup_code)]
    order.refresh_from_db()
    assert order.status == OrderStatus.READY_FOR_PICKUP
    assert not order.history.exists()


def test_661_ready_notification_contains_pickup_address_and_code(
    scenario, authenticated, make_order, monkeypatch
):
    """Ready-to-pick-up messages go only to the client and identify the correct branch."""
    order = make_order(pickup_salon=scenario.b, status=OrderStatus.IN_TRANSIT)
    scenario.owner.telegram_chat_id = "7107"
    scenario.owner.save(update_fields=["telegram_chat_id"])
    delivered = []

    def send(_service, user, ready_order, *, old_status, new_status, comment):
        delivered.append((user.pk, ready_order.pk, old_status, new_status, comment))
        return True

    monkeypatch.setattr(AppriseNotificationService, "send_order_status_changed", send)
    response = status_change(
        authenticated(scenario.manager_b), order, OrderStatus.READY_FOR_PICKUP
    )
    assert response.status_code == 200
    assert not delivered
    assert deliver_pending_notifications() == 1
    assert len(delivered) == 1
    user_id, order_id, previous, current, message = delivered[0]
    assert (user_id, order_id) == (scenario.owner.pk, order.pk)
    assert previous == OrderStatus.IN_TRANSIT and current == OrderStatus.READY_FOR_PICKUP
    assert scenario.b.address in message and order.pickup_code in message
