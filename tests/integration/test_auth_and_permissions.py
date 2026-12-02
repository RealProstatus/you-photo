"""Specification 6.1 and 6.9.1: signup, credentials, Telegram, role boundaries and CSRF."""

from datetime import timedelta
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

import pytest
from apps.core.enums import OrderStatus, UserRole
from apps.core.models import User
from apps.notifications.models import TelegramBindingToken
from django.utils import timezone
from rest_framework.test import APIClient

from tests.support import API, PASSWORD, assert_error, register_payload

pytestmark = [pytest.mark.integration, pytest.mark.django_db]


@pytest.fixture
def telegram_webhook_headers(settings):
    settings.TELEGRAM_WEBHOOK_SECRET = uuid4().hex
    return {"HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN": settings.TELEGRAM_WEBHOOK_SECRET}


def test_611_signup_records_consent_hashes_password_and_ignores_role_spoof(caplog):
    """Public signup can create one client, even if a different role was submitted."""
    response = APIClient().post(
        f"{API}/auth/register/",
        register_payload(role=UserRole.ADMIN),
        format="json",
    )
    assert response.status_code == 201, response.content
    payload = response.json()
    user = User.objects.get(email="new-client@example.test")
    assert str(user.pk) == payload["user"]["id"]
    assert user.role == UserRole.CLIENT and user.salon is None
    assert user.pdn_consent_at is not None and timezone.is_aware(user.pdn_consent_at)
    assert user.check_password(PASSWORD) and user.password != PASSWORD
    assert PASSWORD not in response.content.decode() and PASSWORD not in caplog.text

    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Token {payload['token']}")
    assert client.get(f"{API}/orders/").status_code == 200
    assert client.get(f"{API}/orders/").json() == []


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"pdn_consent": False}, id="consent-missing"),
        pytest.param({"password": "seven77", "password_confirmation": "seven77"}, id="short"),
        pytest.param({"password_confirmation": "Other-2026"}, id="passwords-differ"),
        pytest.param({"email": "not-an-email"}, id="email"),
        pytest.param({"phone": "not-a-phone"}, id="phone"),
        pytest.param({"email": "user1@example.test"}, id="duplicate-email"),
        pytest.param({"phone": "+79990000001"}, id="duplicate-phone"),
    ],
)
def test_611_rejects_bad_registration_without_creating_duplicate(scenario, overrides):
    """Every invalid signup leaves the employee and client registry untouched."""
    before = User.objects.count()
    response = APIClient().post(
        f"{API}/auth/register/", register_payload(**overrides), format="json"
    )
    assert_error(response, 400, "VALIDATION_ERROR")
    assert User.objects.count() == before


@pytest.mark.parametrize("role", ["owner", "manager_a", "admin"])
@pytest.mark.parametrize("field", ["email", "phone"])
def test_612_logs_in_using_either_contact_and_preserves_role(scenario, role, field):
    """Clients and both employee roles receive scoped tokens."""
    user = getattr(scenario, role)
    client = APIClient()
    response = client.post(
        f"{API}/auth/login/",
        {"login": getattr(user, field), "password": PASSWORD},
        format="json",
    )
    assert response.status_code == 200, response.content
    payload = response.json()
    assert payload["user"]["role"] == user.role
    assert payload["user"]["salon_id"] == (str(user.salon_id) if user.salon_id else None)
    client.credentials(HTTP_AUTHORIZATION=f"Token {payload['token']}")
    assert client.get(f"{API}/orders/").status_code == 200


def test_612_wrong_credentials_and_suspended_employee_are_rejected(scenario):
    """Wrong credentials issue no token, and suspension invalidates existing access."""
    user = scenario.manager_a
    client = APIClient()
    endpoint = f"{API}/auth/login/"
    response = client.post(endpoint, {"login": user.email, "password": "bad"}, format="json")
    assert "token" not in assert_error(response, 401, "UNAUTHORIZED")

    token = client.post(endpoint, {"login": user.email, "password": PASSWORD}, format="json")
    assert token.status_code == 200
    user.is_blocked = True
    user.save(update_fields=["is_blocked"])
    response = client.post(endpoint, {"login": user.email, "password": PASSWORD}, format="json")
    assert "token" not in assert_error(response, 401, "UNAUTHORIZED")
    client.credentials(HTTP_AUTHORIZATION=f"Token {token.json()['token']}")
    assert client.get(f"{API}/orders/").status_code in {401, 403}


def test_612_telegram_link_can_be_bound_only_once_after_profile_creation(
    scenario, authenticated, telegram_webhook_headers
):
    """A signed-in client can bind egress-independent Telegram after signup."""
    client = authenticated(scenario.owner)
    link_response = client.post(f"{API}/notifications/telegram/bind-link/", {}, format="json")
    assert link_response.status_code == 200, link_response.content
    token = parse_qs(urlparse(link_response.json()["binding_link"]).query)["start"][0]
    endpoint = f"{API}/notifications/telegram/webhook/"
    update = {"message": {"chat": {"id": 7290}, "text": f"/start {token}"}}
    unauthenticated = APIClient()
    assert unauthenticated.post(endpoint, update, format="json").status_code == 403
    wrong_headers = dict.fromkeys(telegram_webhook_headers, uuid4().hex)
    assert unauthenticated.post(endpoint, update, format="json", **wrong_headers).status_code == 403
    scenario.owner.refresh_from_db()
    assert not scenario.owner.telegram_chat_id
    reply = unauthenticated.post(endpoint, update, format="json", **telegram_webhook_headers)
    assert reply.status_code == 200
    scenario.owner.refresh_from_db()
    assert str(scenario.owner.telegram_chat_id) == "7290"

    update["message"]["chat"]["id"] = 8310
    reply = unauthenticated.post(endpoint, update, format="json", **telegram_webhook_headers)
    assert reply.status_code == 400
    scenario.owner.refresh_from_db()
    assert str(scenario.owner.telegram_chat_id) == "7290"


def test_612_telegram_binding_default_is_fifteen_minutes_and_expiration_is_enforced(
    scenario, authenticated, telegram_webhook_headers
):
    """Exercise an actual generated token and set its clock beyond the acceptance TTL."""
    response = authenticated(scenario.owner).post(
        f"{API}/notifications/telegram/bind-link/", {}, format="json"
    )
    assert response.status_code == 200
    link = response.json()["binding_link"]
    token = parse_qs(urlparse(link).query)["start"][0]
    binding = TelegramBindingToken.objects.get(token=token)
    assert (binding.expires_at - binding.created_at).total_seconds() == pytest.approx(900, abs=2)
    binding.expires_at = timezone.now() - timedelta(seconds=1)
    binding.save(update_fields=["expires_at"])
    expired = APIClient().post(
        f"{API}/notifications/telegram/webhook/",
        {"message": {"chat": {"id": 7290}, "text": f"/start {token}"}},
        format="json",
        **telegram_webhook_headers,
    )
    assert expired.status_code == 400
    scenario.owner.refresh_from_db()
    assert not scenario.owner.telegram_chat_id
    assert authenticated(scenario.owner).get(f"{API}/orders/").status_code == 200


@pytest.mark.security
def test_staff_admin_cannot_mutate_an_infrastructure_superuser(scenario, authenticated):
    supervisor = scenario.stranger
    supervisor.role = UserRole.ADMIN
    supervisor.is_superuser = True
    supervisor.save(update_fields=["role", "is_superuser"])
    admin = authenticated(scenario.admin)
    assert str(supervisor.pk) not in {record["id"] for record in admin.get(f"{API}/users/").json()}
    denied = admin.patch(f"{API}/users/{supervisor.pk}/", {"is_blocked": True}, format="json")
    assert denied.status_code == 404
    supervisor.refresh_from_db()
    assert not supervisor.is_blocked


@pytest.mark.security
def test_active_salon_filter_still_limits_a_manager_to_their_salon(scenario, authenticated):
    response = authenticated(scenario.manager_a).get(f"{API}/salons/?activeOnly=true")
    assert response.status_code == 200
    assert [record["id"] for record in response.json()] == [str(scenario.a.pk)]


@pytest.mark.security
def test_613_customer_manager_and_admin_see_only_authorized_orders(
    scenario, authenticated, make_order
):
    """Lists and direct UUID lookups enforce ownership and both assigned/pickup roles."""
    first = make_order()
    second = make_order(
        client=scenario.stranger, assigned_salon=scenario.b, pickup_salon=scenario.b
    )
    transit = make_order(pickup_salon=scenario.b, status=OrderStatus.IN_TRANSIT)
    clients = {
        "owner": (scenario.owner, {first.id, transit.id}),
        "stranger": (scenario.stranger, {second.id}),
        "manager_a": (scenario.manager_a, {first.id, transit.id}),
        "manager_b": (scenario.manager_b, {second.id, transit.id}),
        "admin": (scenario.admin, {first.id, second.id, transit.id}),
    }
    for role, (user, visible) in clients.items():
        client = authenticated(user)
        response = client.get(f"{API}/orders/")
        assert response.status_code == 200, role
        assert {order["id"] for order in response.json()} == {str(pk) for pk in visible}, role
    assert_error(authenticated(scenario.owner).get(f"{API}/orders/{second.pk}/"), 403, "FORBIDDEN")
    assert_error(
        authenticated(scenario.manager_b).get(f"{API}/orders/{first.pk}/"), 403, "FORBIDDEN"
    )
    assert_error(authenticated(scenario.owner).get(f"{API}/users/"), 403, "FORBIDDEN")
    assert_error(
        authenticated(scenario.manager_a).get(f"{API}/salons/{scenario.b.pk}/catalog/"),
        403,
        "FORBIDDEN",
    )
    assert authenticated(scenario.admin).get(f"{API}/users/").status_code == 200


@pytest.mark.security
def test_691_session_write_requires_csrf_even_for_an_admin(scenario):
    """Session credentials do not allow browser writes without Django CSRF protection."""
    client = APIClient(enforce_csrf_checks=True)
    client.force_login(scenario.admin)
    response = client.post(
        f"{API}/salons/", {"name": "Проверка", "address": "Полевая, 1"}, format="json"
    )
    assert response.status_code == 403
