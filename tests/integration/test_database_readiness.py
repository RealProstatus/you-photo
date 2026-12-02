"""Database bootstrap and concurrent order invariants for the integration stage."""

from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from threading import Barrier

import pytest
from apps.core.enums import OrderStatus
from apps.core.models import Equipment, OrderStatusHistory, Salon, Service, User
from apps.core.services.pricing import DOCUMENT_SERVICE_TYPE
from django.core.management import call_command
from django.db import close_old_connections, connection, connections
from rest_framework.test import APIClient

from tests.support import API, assert_error

pytestmark = pytest.mark.integration


@pytest.mark.django_db
def test_693_seed_catalog_is_idempotent_and_does_not_create_credentials():
    """The setup command can run again without duplicates or hidden staff accounts."""
    output = StringIO()
    call_command("seed_initial_data", stdout=output)
    original_branches = set(Salon.objects.values_list("id", flat=True))
    original_equipment = set(Equipment.objects.values_list("id", flat=True))
    original_services = set(Service.objects.values_list("id", flat=True))
    assert len(original_branches) >= 2
    assert len(original_equipment) >= 2
    assert Service.objects.filter(service_type=DOCUMENT_SERVICE_TYPE, is_active=True).exists()
    assert not User.objects.exists()
    first = Salon.objects.order_by("name").first()
    first.services.clear()
    call_command("seed_initial_data", stdout=output)
    assert set(Salon.objects.values_list("id", flat=True)) == original_branches
    assert set(Equipment.objects.values_list("id", flat=True)) == original_equipment
    assert set(Service.objects.values_list("id", flat=True)) == original_services
    assert not first.services.exists()


@pytest.mark.django_db(transaction=True)
def test_postgresql_simultaneous_pickup_logs_only_one_completion(scenario, make_order):
    """Two staff requests racing for one pickup cannot both complete the order."""
    if connection.vendor != "postgresql":
        pytest.skip("This test verifies PostgreSQL row-level locking.")
    order = make_order(status=OrderStatus.READY_FOR_PICKUP)
    manager_id = scenario.manager_a.pk
    endpoint = f"{API}/orders/{order.pk}/complete-pickup/"
    data = {"pickup_code": order.pickup_code, "paid": True}
    ready = Barrier(2, timeout=10)

    def complete() -> tuple[int, str]:
        close_old_connections()
        try:
            client = APIClient()
            client.force_authenticate(user=User.objects.get(pk=manager_id))
            ready.wait()
            response = client.post(endpoint, data, format="json")
            if response.status_code == 409:
                return response.status_code, assert_error(response, 409)["code"]
            return response.status_code, response.json().get("status", "")
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as workers:
        outcomes = [workers.submit(complete), workers.submit(complete)]
        observed = sorted(task.result(timeout=15) for task in outcomes)
    assert observed == [
        (200, OrderStatus.COMPLETED),
        (409, "INVALID_STATUS_TRANSITION"),
    ]
    assert (
        OrderStatusHistory.objects.filter(order=order, new_status=OrderStatus.COMPLETED).count()
        == 1
    )
