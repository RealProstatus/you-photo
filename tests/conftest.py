"""Fixtures for deterministic tests without real photos or external services."""

from dataclasses import dataclass
from types import SimpleNamespace
from uuid import uuid4

import pytest
from apps.core.enums import OrderStatus, UserRole
from apps.core.models import Equipment, Order, Salon, Service, User
from apps.storage.services import MinioFileStorage
from django.contrib.auth.hashers import make_password
from django.utils import timezone
from rest_framework.test import APIClient

from tests.support import API, PASSWORD, order_item, photo_upload


@dataclass(frozen=True)
class Scenario:
    """Three salons and independent client/staff identities for access checks."""

    a: Salon
    b: Salon
    hidden: Salon
    large_printer: Equipment
    small_printer: Equipment
    service: Service
    owner: User
    stranger: User
    manager_a: User
    manager_b: User
    admin: User


@pytest.fixture
def local_storage(settings, tmp_path):
    """Use a private on-disk photo store and keep Telegram offline."""
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.USE_MINIO = False
    settings.TELEGRAM_BOT_TOKEN = ""
    return MinioFileStorage()


@pytest.fixture(scope="session")
def seed_password_hash() -> str:
    """Create one reusable PBKDF2 hash for seed accounts, outside timed requests."""
    return make_password(PASSWORD)


@pytest.fixture
def scenario(db, local_storage, seed_password_hash) -> Scenario:
    """Prepare a reproducible catalog with an active and inactive pickup choice."""
    a = Salon.objects.create(name="Север", address="Северная, 1", delivery_cost="20.00")
    b = Salon.objects.create(name="Юг", address="Южная, 2", delivery_cost="100.00")
    hidden = Salon.objects.create(name="Закрытый", address="Полевая, 3", is_active=False)
    large = Equipment.objects.create(
        salon=a,
        name="Широкоформатный",
        equipment_type="printer",
        max_width_cm=100.0,
        max_height_cm=200.0,
    )
    small = Equipment.objects.create(
        salon=b,
        name="Стандартный",
        equipment_type="printer",
        max_width_cm=30.0,
        max_height_cm=45.0,
    )
    Equipment.objects.create(
        salon=hidden,
        name="Архивный",
        equipment_type="printer",
        max_width_cm=200.0,
        max_height_cm=300.0,
    )
    service = Service.objects.create(
        name="Фотопечать",
        service_type="photo",
        base_price="10.00",
        price_per_sq_cm="0.10",
        allowed_materials=["Бумага", "Холст"],
        allowed_options={"Рамка": "2.50"},
        required_equipment_type="printer",
    )
    service.salons.set([a, b, hidden])

    def make_user(index: int, role: UserRole, salon: Salon | None = None) -> User:
        return User.objects.create(
            name=f"Тестовый пользователь {index}",
            email=f"user{index}@example.test",
            phone=f"+7999000000{index}",
            password=seed_password_hash,
            role=role,
            salon=salon,
            pdn_consent_at=timezone.now() if role == UserRole.CLIENT else None,
        )

    return Scenario(
        a,
        b,
        hidden,
        large,
        small,
        service,
        make_user(1, UserRole.CLIENT),
        make_user(2, UserRole.CLIENT),
        make_user(3, UserRole.MANAGER, a),
        make_user(4, UserRole.MANAGER, b),
        make_user(5, UserRole.ADMIN),
    )


@pytest.fixture
def authenticated():
    """Create an independent API client at a chosen permission boundary."""

    def client_for(user: User) -> APIClient:
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    return client_for


@pytest.fixture
def online_order(scenario, authenticated):
    """Run the actual upload and confirmation API rather than building direct rows."""
    client = authenticated(scenario.owner)

    def create(*, pickup=None, **item_overrides):
        upload = client.post(f"{API}/photos/upload/", {"file": photo_upload()}, format="multipart")
        assert upload.status_code == 201, upload.content
        photo = upload.json()
        payload = {
            "pickup_salon_id": str((pickup or scenario.a).id),
            "items": [order_item(scenario.service, photo["id"], **item_overrides)],
        }
        created = client.post(f"{API}/orders/", payload, format="json")
        assert created.status_code == 201, created.content
        return SimpleNamespace(
            detail=created.json(), order=Order.objects.get(pk=created.json()["id"]), photo=photo
        )

    return create


@pytest.fixture
def make_order(scenario):
    """Seed one stable lifecycle state for focused permission and transition tests."""

    def create(**overrides) -> Order:
        return Order.objects.create(
            **(
                {
                    "order_number": uuid4().hex,
                    "pickup_code": "680314",
                    "client": scenario.owner,
                    "assigned_salon": scenario.a,
                    "pickup_salon": scenario.a,
                    "status": OrderStatus.ASSIGNED_TO_SALON,
                }
                | overrides
            )
        )

    return create
