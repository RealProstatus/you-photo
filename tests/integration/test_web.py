"""Customer portal and session integration tests for US-01, US-04, and US-08."""

import re
from decimal import Decimal
from io import BytesIO

import pytest
from apps.core.enums import OrderStatus, UserRole
from apps.core.models import Equipment, Order, PhotoFile, Salon, Service, User
from apps.web import throttling
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from PIL import Image

pytestmark = [pytest.mark.integration, pytest.mark.django_db]


@pytest.fixture
def registration_data():
    """Return otherwise valid synthetic contact and consent details."""
    return {
        "name": "Ирина Тестова",
        "email": "WEB-TEST@example.org",
        "phone": "8 (900) 555-01-19",
        "password": "example-password-8",
        "password_confirm": "example-password-8",
        "pdn_consent": "on",
    }


def test_customer_registration_uses_csrf_forces_role_and_restores_order_flow(
    registration_data,
):
    browser = Client(enforce_csrf_checks=True)
    path = reverse("web:register")
    response = browser.get(path)
    assert response.status_code == 200
    assert b'type="checkbox"' in response.content
    assert b'type="submit" disabled' in response.content
    assert browser.post(path, registration_data).status_code == 403

    registration_data.update(role=UserRole.ADMIN, next=reverse("web:order_create"))
    response = browser.post(
        path, registration_data, HTTP_X_CSRFTOKEN=browser.cookies["csrftoken"].value
    )

    assert response.status_code == 302
    assert response["Location"] == reverse("web:order_create")
    user = User.objects.get(email="web-test@example.org")
    assert str(user.pk) == browser.session["_auth_user_id"]
    assert user.phone == "+79005550119"
    assert user.role == UserRole.CLIENT
    assert user.pdn_consent_at is not None
    assert user.password != registration_data["password"]
    assert user.check_password(registration_data["password"])


@pytest.mark.parametrize(
    ("updates", "expected_error"),
    [
        ({"pdn_consent": ""}, "Для регистрации требуется согласие"),
        ({"password": "1234567", "password_confirm": "1234567"}, "не менее 8 символов"),
        ({"password_confirm": "different"}, "Пароли не совпадают"),
        ({"email": "wrong"}, "действительный адрес электронной почты"),
        ({"phone": "12345"}, "номер телефона с кодом страны"),
    ],
)
def test_invalid_registration_retains_fields_without_echoing_password(
    client, registration_data, updates, expected_error
):
    registration_data.update(updates)
    response = client.post(reverse("web:register"), registration_data)
    html = response.content.decode()
    assert response.status_code == 400
    assert expected_error in html
    assert registration_data["name"] in html
    assert registration_data["password"] not in html
    assert not User.objects.exists()


def test_duplicate_registration_offers_sign_in_without_creating_duplicates(
    client, registration_data
):
    User.objects.create_user(
        email=registration_data["email"].lower(),
        name="Тест",
        phone="+79005550119",
        password="different-password",
    )
    response = client.post(reverse("web:register"), registration_data)
    html = response.content.decode()
    assert response.status_code == 400
    assert "уже зарегистрирована" in html
    assert "уже зарегистрирован" in html
    assert reverse("web:login") in html
    assert User.objects.count() == 1


@pytest.mark.parametrize("login_value", ["web-test@example.org", "8 (900) 555-01-19"])
def test_login_by_contact_rejects_external_return_url(client, login_value):
    user = User.objects.create_user(
        email="web-test@example.org",
        phone="+79005550119",
        name="Тест",
        password="example-password-8",
    )
    response = client.post(
        reverse("web:login"),
        {"login": login_value, "password": "example-password-8", "next": "//outside.example"},
    )
    assert response.status_code == 302
    assert response["Location"] == reverse("web:orders")
    assert client.session["_auth_user_id"] == str(user.pk)
    assert client.post(reverse("web:logout")).status_code == 302
    assert "_auth_user_id" not in client.session


def test_invalid_blocked_and_staff_accounts_cannot_start_customer_sessions(client):
    salon = Salon.objects.create(name="Север", address="Тестовая, 1")
    manager = User.objects.create_user(
        email="staff@example.org",
        phone="+79000001000",
        name="Менеджер",
        password="example-password-8",
        role=UserRole.MANAGER,
        salon=salon,
    )
    blocked = User.objects.create_user(
        email="blocked@example.org",
        phone="+79000001001",
        name="Клиент",
        password="example-password-8",
        is_blocked=True,
    )
    path = reverse("web:login")
    assert client.post(path, {"login": manager.email, "password": "wrong"}).status_code == 401
    assert (
        client.post(path, {"login": blocked.email, "password": "example-password-8"}).status_code
        == 401
    )
    assert (
        client.post(path, {"login": manager.email, "password": "example-password-8"}).status_code
        == 403
    )
    assert "_auth_user_id" not in client.session


def test_account_post_limit_is_shared_and_expires(client, settings, monkeypatch):
    settings.REST_FRAMEWORK = settings.REST_FRAMEWORK | {"NUM_PROXIES": 0}
    clock = [120013]
    monkeypatch.setattr(throttling, "AUTH_ATTEMPTS", 2)
    monkeypatch.setattr(throttling, "time", lambda: clock[0])
    login_path = reverse("web:login")
    registration_path = reverse("web:register")
    remote = {"REMOTE_ADDR": "192.0.2.10"}

    assert client.post(login_path, **remote).status_code == 400
    assert client.post(registration_path, **remote).status_code == 400
    limited = client.post(login_path, HTTP_X_FORWARDED_FOR="198.51.100.10", **remote)

    assert limited.status_code == 429
    assert limited["Retry-After"] == "47"
    assert "Слишком много попыток" in limited.content.decode()
    assert client.get(login_path, **remote).status_code == 200
    assert client.post(registration_path, REMOTE_ADDR="192.0.2.11").status_code == 400

    clock[0] += 47
    assert client.post(registration_path, **remote).status_code == 400


def test_account_post_limit_uses_client_ip_from_configured_proxy(client, settings, monkeypatch):
    settings.REST_FRAMEWORK = settings.REST_FRAMEWORK | {"NUM_PROXIES": 1}
    monkeypatch.setattr(throttling, "AUTH_ATTEMPTS", 1)
    monkeypatch.setattr(throttling, "time", lambda: 120091)
    login_path = reverse("web:login")
    remote = {"REMOTE_ADDR": "192.0.2.20"}

    assert (
        client.post(login_path, HTTP_X_FORWARDED_FOR="198.51.100.20", **remote).status_code == 400
    )
    assert (
        client.post(login_path, HTTP_X_FORWARDED_FOR="198.51.100.21", **remote).status_code == 400
    )
    assert (
        client.post(login_path, HTTP_X_FORWARDED_FOR="198.51.100.20", **remote).status_code == 429
    )


def test_portal_scopes_pages_and_draft_metadata_to_the_customer(client):
    owner = User.objects.create_user(
        email="owner@example.org",
        phone="+79000002000",
        name="Владелец",
        pdn_consent_at=timezone.now(),
    )
    stranger = User.objects.create_user(
        email="stranger@example.org", phone="+79000002001", name="Другой"
    )
    salon = Salon.objects.create(name="Север", address="Тестовая, 1")
    order = Order.objects.create(
        client=owner, pickup_salon=salon, order_number="YP-2468", pickup_code="012345"
    )
    PhotoFile.objects.create(
        uploaded_by=owner,
        file_key="draft/owner.png",
        original_name="owner-private.png",
        file_format="PNG",
        size_bytes=12,
    )
    PhotoFile.objects.create(
        uploaded_by=stranger,
        file_key="draft/stranger.png",
        original_name="stranger-private.png",
        file_format="PNG",
        size_bytes=12,
    )
    card_url = reverse("web:order_detail", args=[order.id])
    guest_response = client.get(card_url)
    assert guest_response.status_code == 302
    assert reverse("web:login") in guest_response["Location"]

    client.force_login(stranger)
    assert client.get(card_url).status_code == 404
    assert "YP-2468" not in client.get(reverse("web:orders")).content.decode()
    assert "Оформить заказ" in client.get(reverse("web:orders")).content.decode()

    client.force_login(owner)
    html = client.get(card_url).content.decode()
    assert "YP-2468" in html and "012345" in html
    draft = client.get(reverse("web:order_create")).content.decode()
    assert "owner-private.png" in draft
    assert "stranger-private.png" not in draft
    assert "JPEG, PNG, HEIC или TIFF. До 50 МБ на файл." in draft


def make_png(filename: str) -> SimpleUploadedFile:
    """Return one valid image without using real client files."""
    data = BytesIO()
    Image.new("RGB", (20, 30), (230, 160, 80)).save(data, format="PNG")
    return SimpleUploadedFile(filename, data.getvalue(), content_type="image/png")


def test_order_creation_uses_session_csrf_and_preserves_a_valid_upload(
    settings, tmp_path, registration_data
):
    settings.USE_MINIO = False
    settings.MEDIA_ROOT = tmp_path
    salon = Salon.objects.create(name="Север", address="Тестовая, 1")
    Equipment.objects.create(
        salon=salon,
        name="Принтер",
        equipment_type="printer",
        max_width_cm=30,
        max_height_cm=40,
    )
    service = Service.objects.create(
        name="Печать",
        service_type="print",
        required_equipment_type="printer",
        base_price=Decimal("15.00"),
        price_per_sq_cm=Decimal("0.02"),
        allowed_materials=["Бумага"],
        allowed_options={"Рамка": "1.25"},
    )
    service.salons.add(salon)

    browser = Client(enforce_csrf_checks=True)
    register = reverse("web:register")
    browser.get(register)
    assert (
        browser.post(
            register, registration_data, HTTP_X_CSRFTOKEN=browser.cookies["csrftoken"].value
        ).status_code
        == 302
    )
    assert browser.get(reverse("web:order_create")).status_code == 200
    csrf = {"HTTP_X_CSRFTOKEN": browser.cookies["csrftoken"].value}
    upload_url = "/api/v1/photos/upload/"

    assert browser.post(upload_url, {"file": make_png("photo.png")}).status_code == 403
    upload = browser.post(upload_url, {"file": make_png("photo.png")}, **csrf)
    assert upload.status_code == 201, upload.content
    photo_id = upload.json()["id"]
    invalid_file = SimpleUploadedFile("fake.png", b"text", content_type="image/png")
    assert browser.post(upload_url, {"file": invalid_file}, **csrf).status_code == 400
    assert PhotoFile.objects.filter(pk=photo_id, order__isnull=True).exists()
    assert "photo.png" in browser.get(reverse("web:order_create")).content.decode()

    item = {
        "photo_id": photo_id,
        "service_id": str(service.id),
        "width_cm": "10",
        "height_cm": "15",
        "quantity": "3",
        "material": "Бумага",
        "options": ["Рамка"],
    }
    quote = browser.post(
        "/api/v1/orders/calculate-price/",
        {"items": [item]},
        content_type="application/json",
        **csrf,
    )
    assert quote.status_code == 200, quote.content
    assert Decimal(quote.json()["total_price"]) == Decimal("57.75")
    creation = browser.post(
        "/api/v1/orders/",
        {"items": [item], "pickup_salon_id": str(salon.id)},
        content_type="application/json",
        **csrf,
    )
    assert creation.status_code == 201, creation.content
    created = creation.json()
    order = Order.objects.get(pk=created["id"])
    assert order.status == OrderStatus.ASSIGNED_TO_SALON
    assert order.total_price == Decimal("57.75")
    assert PhotoFile.objects.get(pk=photo_id).order_id == order.pk
    card = browser.get(reverse("web:order_detail", args=[order.id])).content.decode()
    assert order.order_number in card and order.pickup_code in card
    assert order.get_status_display() in card and "История заказа" in card
    link = re.search(r'href="([^"]+/download/\?ticket=[^"]+)"', card)
    assert link
    photo_response = browser.get(link.group(1))
    assert photo_response.status_code == 200
    assert b"".join(photo_response.streaming_content) == make_png("expected.png").read()


def test_cancelled_web_draft_removes_staged_photo_without_creating_order(
    client, settings, tmp_path
):
    settings.USE_MINIO = False
    settings.MEDIA_ROOT = tmp_path
    customer = User.objects.create_user(
        email="customer@example.org",
        phone="+79000003199",
        name="Клиент",
        pdn_consent_at=timezone.now(),
    )
    client.force_login(customer)
    response = client.post("/api/v1/photos/upload/", {"file": make_png("cancelled.png")})
    assert response.status_code == 201
    photo_id = response.json()["id"]
    order_page = reverse("web:order_create")
    assert "cancelled.png" in client.get(order_page).content.decode()
    assert client.delete(f"/api/v1/photos/{photo_id}/").status_code == 204
    assert "cancelled.png" not in client.get(order_page).content.decode()
    assert not Order.objects.filter(client=customer).exists()
    assert not PhotoFile.objects.filter(pk=photo_id, is_deleted_from_storage=False).exists()


def test_existing_client_can_record_consent_before_opening_checkout(client):
    customer = User.objects.create_user(
        email="existing@example.org", phone="+79000004200", name="Клиент"
    )
    client.force_login(customer)
    checkout = reverse("web:order_create")
    response = client.get(checkout)
    assert response.status_code == 302
    assert response["Location"].startswith(reverse("web:profile") + "?next=")

    profile = reverse("web:profile")
    without_consent = client.post(profile, {"next": checkout})
    assert without_consent.status_code == 400
    assert "Для продолжения требуется согласие" in without_consent.content.decode()
    customer.refresh_from_db()
    assert customer.pdn_consent_at is None

    with_consent = client.post(profile, {"pdn_consent": "on", "next": checkout})
    assert with_consent.status_code == 302
    assert with_consent["Location"] == checkout
    customer.refresh_from_db()
    initial_consent = customer.pdn_consent_at
    assert initial_consent is not None
    assert client.get(checkout).status_code == 200
    assert client.post(profile, {"pdn_consent": "on"}).status_code == 302
    customer.refresh_from_db()
    assert customer.pdn_consent_at == initial_consent
