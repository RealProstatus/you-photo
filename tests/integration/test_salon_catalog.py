"""Specification 6.2: salon, equipment, service and staff boundaries."""

from decimal import Decimal
from uuid import UUID

import pytest
from apps.core.enums import OrderStatus, UserRole
from apps.core.models import Equipment, OrderStatusHistory, Salon, User

from tests.support import API, PASSWORD, assert_error

pytestmark = [pytest.mark.integration, pytest.mark.django_db]


def test_621_admin_creates_updates_and_hides_salon(scenario, authenticated, make_order):
    """Hidden salons disappear for pickup while their existing orders stay visible."""
    admin = authenticated(scenario.admin)
    owner = authenticated(scenario.owner)
    path = f"{API}/salons/"
    response = admin.post(
        path, {"name": "Новое отделение", "address": "Первомайская, 2"}, format="json"
    )
    assert response.status_code == 201, response.content
    salon_id = response.json()["id"]
    assert UUID(salon_id).version == 4
    assert salon_id in {salon["id"] for salon in owner.get(path).json()}
    assert str(scenario.hidden.id) not in {salon["id"] for salon in owner.get(path).json()}

    order = make_order(pickup_salon_id=salon_id)
    response = admin.patch(
        f"{path}{salon_id}/", {"is_active": False, "address": "Первомайская, 3"}, format="json"
    )
    assert response.status_code == 200
    assert Salon.objects.get(pk=salon_id).address == "Первомайская, 3"
    assert salon_id not in {s["id"] for s in owner.get(path, {"activeOnly": "true"}).json()}
    assert owner.get(f"{API}/orders/{order.id}/").status_code == 200


def test_621_blocks_deleting_salon_with_active_orders_and_manager_creation(
    scenario, authenticated, make_order
):
    """Hidden histories survive and administrators alone may create branches."""
    order = make_order()
    response = authenticated(scenario.admin).delete(f"{API}/salons/{scenario.a.pk}/")
    assert_error(response, 409)
    order.refresh_from_db()
    assert order.assigned_salon_id == scenario.a.pk
    assert Salon.objects.filter(pk=scenario.a.pk).exists()

    response = authenticated(scenario.manager_a).post(
        f"{API}/salons/", {"name": "Запрещено", "address": "Улица, 1"}, format="json"
    )
    assert_error(response, 403, "FORBIDDEN")


def test_622_catalog_changes_require_own_salon_and_warn_before_reroute(
    scenario, authenticated, online_order
):
    """Disabling a printer names affected live orders and reroutes only after confirmation."""
    order = online_order().order
    assert order.assigned_salon_id == scenario.a.pk
    manager = authenticated(scenario.manager_a)
    equipment_payload = {
        "id": str(scenario.large_printer.id),
        "name": scenario.large_printer.name,
        "equipment_type": "printer",
        "max_width_cm": "100.1",
        "max_height_cm": "200.1",
        "is_operational": False,
    }
    payload = {
        "service_ids": [str(scenario.service.id)],
        "equipment": [equipment_payload],
        "confirm_reassign": False,
    }
    response = manager.put(f"{API}/salons/{scenario.b.pk}/catalog/", payload, format="json")
    assert_error(response, 403, "FORBIDDEN")
    path = f"{API}/salons/{scenario.a.id}/catalog/"
    response = manager.put(path, payload, format="json")
    warning = assert_error(response, 409)
    assert str(order.id) in str(warning["details"])
    scenario.large_printer.refresh_from_db()
    assert scenario.large_printer.is_operational

    confirmation = manager.put(path, {**payload, "confirm_reassign": True}, format="json")
    assert confirmation.status_code == 200, confirmation.content
    scenario.large_printer.refresh_from_db()
    assert not scenario.large_printer.is_operational
    assert Decimal(str(scenario.large_printer.max_width_cm)) == Decimal("100.1")
    order.refresh_from_db()
    assert order.assigned_salon_id == scenario.b.pk
    assert OrderStatusHistory.objects.filter(
        order=order, new_status=OrderStatus.PENDING_ROUTING
    ).exists()


def test_622_added_equipment_and_services_participate_in_next_assignment(
    scenario, authenticated, online_order
):
    """An equipment type and catalog change affects new assignments immediately."""
    scenario.service.salons.remove(scenario.a)
    first = online_order().order
    assert first.assigned_salon_id == scenario.b.pk
    path = f"{API}/salons/{scenario.a.pk}/catalog/"
    manager = authenticated(scenario.manager_a)
    response = manager.put(
        path,
        {
            "service_ids": [str(scenario.service.pk)],
            "equipment": [
                {
                    "id": str(scenario.large_printer.pk),
                    "name": "Обновлённый принтер",
                    "equipment_type": "printer",
                    "max_width_cm": "100.0",
                    "max_height_cm": "200.0",
                    "is_operational": True,
                }
            ],
            "confirm_reassign": False,
        },
        format="json",
    )
    assert response.status_code == 200, response.content
    assert Equipment.objects.get(pk=scenario.large_printer.pk).is_operational
    assert online_order(width_cm="60", height_cm="90").order.assigned_salon_id == scenario.a.pk


def test_622_only_admin_creates_and_blocks_employees_in_assigned_salon(scenario, authenticated):
    """Employee role and salon are assigned by an admin and passwords remain private."""
    path = f"{API}/users/"
    payload = {
        "name": "Новый менеджер",
        "email": "new-employee@example.test",
        "phone": "+79990000007",
        "password": PASSWORD,
        "role": UserRole.MANAGER,
        "salon_id": str(scenario.b.pk),
    }
    assert_error(
        authenticated(scenario.manager_a).post(path, payload, format="json"), 403, "FORBIDDEN"
    )
    admin = authenticated(scenario.admin)
    created = admin.post(path, payload, format="json")
    assert created.status_code == 201, created.content
    employee = User.objects.get(email=payload["email"])
    assert employee.role == UserRole.MANAGER
    assert employee.salon_id == scenario.b.pk
    assert employee.check_password(PASSWORD)
    assert "password" not in created.json()
    result = admin.patch(f"{path}{employee.pk}/", {"is_blocked": True}, format="json")
    assert result.status_code == 200
    employee.refresh_from_db()
    assert employee.is_blocked
