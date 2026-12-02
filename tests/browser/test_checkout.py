"""Verify the Russian customer workflow on desktop browser engines (§6.8.2)."""

import re
from decimal import Decimal
from importlib import import_module
from importlib.util import find_spec

import pytest
from apps.core.enums import OrderStatus
from apps.core.models import Order
from django.urls import reverse

from tests.support import PASSWORD, image_bytes

if find_spec("playwright") is None:
    pytest.skip("Install requirements-browser.txt to run browser tests.", allow_module_level=True)

playwright = import_module("playwright.sync_api")
expect = playwright.expect
pytestmark = pytest.mark.integration


def assert_desktop_layout(page):
    expect(page.locator("html")).to_have_attribute("lang", "ru")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def register_and_sign_in(page, url):
    email = "browser-customer@example.test"
    page.goto(url + reverse("web:register"))
    expect(page.get_by_role("heading", name="Регистрация")).to_be_visible()
    assert_desktop_layout(page)
    submit = page.get_by_role("button", name="Зарегистрироваться")
    expect(submit).to_be_disabled()
    page.get_by_label(re.compile(r"^Имя:?$")).fill("Тестовый клиент")
    page.get_by_label("Электронная почта").fill(email)
    page.get_by_label(re.compile(r"^Телефон:?$")).fill("+79990000006")
    page.get_by_label(re.compile(r"^Пароль:?$")).fill(PASSWORD)
    page.get_by_label("Повторите пароль").fill(PASSWORD)
    page.get_by_role("checkbox").check()
    expect(submit).to_be_enabled()
    submit.click()
    expect(page).to_have_url(url + reverse("web:profile"))
    page.get_by_role("button", name="Выйти").click()
    expect(page).to_have_url(url + reverse("web:login"))
    expect(page.get_by_role("heading", name="Вход в кабинет")).to_be_visible()
    page.locator("[name=login]").fill(email)
    page.get_by_label(re.compile(r"^Пароль:?$")).fill(PASSWORD)
    page.get_by_role("button", name="Войти", exact=True).click()
    expect(page).to_have_url(url + reverse("web:orders"))


def upload_mixed_batch(page):
    picture = image_bytes("PNG")
    photos = page.locator("#order-photos")
    expect(photos).to_be_enabled()
    photos.set_input_files(
        [
            {"name": "first.png", "mimeType": "image/png", "buffer": picture},
            {"name": "invalid.png", "mimeType": "image/png", "buffer": b"not an image"},
            {"name": "second.png", "mimeType": "image/png", "buffer": picture},
        ]
    )
    expect(page.locator("[data-photo-name]")).to_have_text(["first.png", "second.png"])
    expect(page.locator("[data-upload-errors]")).to_contain_text(
        re.compile(r"invalid\.png.*[А-Яа-я]")
    )


def checkout(page, server_url: str, pickup_id: str, salon_name: str, salon_address: str) -> str:
    errors = []
    failed_responses = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def record_failed_response(response):
        if response.status == 404 or response.status >= 500:
            failed_responses.append(f"{response.status} {response.url}")

    page.on("response", record_failed_response)
    register_and_sign_in(page, server_url)
    page.get_by_role("link", name="Оформить заказ").click()
    expect(page.get_by_role("heading", name="Новый заказ")).to_be_visible()
    pickup = page.get_by_role("combobox", name="Салон выдачи")
    expect(pickup).to_be_enabled()
    confirm = page.get_by_role("button", name="Подтвердить заказ")
    expect(confirm).to_be_disabled()
    upload_mixed_batch(page)
    expect(page.locator("[data-order-total]")).to_contain_text("50,00")
    expect(confirm).to_be_disabled()

    pickup.press("ArrowDown")
    menu = page.get_by_role("listbox", name="Салон выдачи")
    expect(menu).to_be_visible()
    expect(menu.get_by_role("option")).to_have_count(3)
    option = menu.get_by_role("option", name=re.compile(re.escape(salon_name)))
    expect(option).to_contain_text(salon_address)
    assert menu.evaluate("menu => menu.scrollWidth <= menu.clientWidth")
    assert option.evaluate("item => item.scrollWidth <= item.clientWidth")
    pickup.press("Escape")
    expect(menu).to_be_hidden()
    expect(page.locator("#pickup-salon")).to_have_value("")
    pickup.click()
    option.click()
    expect(pickup).to_contain_text(salon_name)
    expect(pickup).to_contain_text(salon_address)
    expect(page.locator("#pickup-salon")).to_have_value(pickup_id)

    first_photo = page.locator(".photo-row").first
    format_choice = first_photo.get_by_role("combobox", name="Формат")
    format_choice.press("End")
    format_choice.press("Enter")
    expect(first_photo.get_by_label("Ширина, см")).to_be_visible()
    format_choice.press("Home")
    format_choice.press("Enter")
    expect(first_photo.get_by_label("Ширина, см")).to_be_hidden()
    first_photo.get_by_label("Тираж").fill("2")
    first_photo.get_by_label("Рамка").check()
    first_photo.get_by_role("button", name="Применить ко всем").click()
    expect(page.locator("[data-order-total]")).to_contain_text("110,00")
    expect(confirm).to_be_enabled()
    assert_desktop_layout(page)
    confirm.click()

    expect(page.locator("[data-order-detail]")).to_be_visible()
    expect(page.locator("[data-order-status]")).to_have_text("Передан в салон")
    expect(page.get_by_text("Код выдачи", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="first.png")).to_be_visible()
    expect(page.get_by_role("link", name="second.png")).to_be_visible()
    assert_desktop_layout(page)
    assert not errors, errors
    assert not failed_responses, failed_responses

    return page.locator("[data-order-id]").get_attribute("data-order-id")


@pytest.mark.parametrize("engine", ("chromium", "firefox", "webkit"))
@pytest.mark.parametrize("size", ((1280, 720), (1920, 1080)), ids=("1280x720", "1920x1080"))
def test_customer_checkout_on_desktop(engine, size, live_server, scenario, settings):
    settings.SECURE_SSL_REDIRECT = False
    settings.SESSION_COOKIE_SECURE = False
    settings.CSRF_COOKIE_SECURE = False
    width, height = size
    salon_name = "Северный салон фотопечати и оформления фотографий"
    salon_address = "Нижний Новгород, улица Примерная, дом 120, корпус 3, второй этаж"
    scenario.a.name = salon_name
    scenario.a.address = salon_address
    scenario.a.save(update_fields=["name", "address"])

    # Keep Django's ORM and fixtures outside the event loop used by Playwright's sync API.
    with playwright.sync_playwright() as session:
        browser = getattr(session, engine).launch()
        try:
            page = browser.new_page(viewport={"width": width, "height": height}, locale="ru-RU")
            order_id = checkout(page, live_server.url, str(scenario.a.pk), salon_name, salon_address)
        finally:
            browser.close()

    order = Order.objects.get(pk=order_id)
    assert order.client.pdn_consent_at is not None
    assert order.pickup_salon == scenario.a
    assert order.assigned_salon == scenario.a
    assert order.status == OrderStatus.ASSIGNED_TO_SALON
    assert order.total_price == Decimal("110.00")
