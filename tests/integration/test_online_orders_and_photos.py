"""Specification 6.3 and 6.5.1: observable order and storage integration."""

from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest
from apps.core.enums import OrderStatus
from apps.core.models import Order, PhotoFile
from django.core import signing
from rest_framework.test import APIClient

from tests.support import API, assert_error, image_bytes, order_item, photo_upload

pytestmark = [pytest.mark.integration, pytest.mark.django_db]


@pytest.mark.parametrize(
    ("format_name", "filename"),
    [("JPEG", "one.jpg"), ("PNG", "two.png"), ("HEIC", "three.heic"), ("TIFF", "four.tiff")],
)
def test_631_uploads_real_formats_without_mutating_the_binary(
    scenario, authenticated, local_storage, format_name, filename
):
    """The API validates signatures, persists metadata and keeps the original bytes intact."""
    client = authenticated(scenario.owner)
    original = image_bytes(format_name)
    response = client.post(
        f"{API}/photos/upload/", {"file": photo_upload(original, filename)}, format="multipart"
    )
    assert response.status_code == 201, response.content
    payload = response.json()
    assert payload["original_name"] == filename
    assert payload["file_format"] == format_name
    assert payload["size_bytes"] == len(original)
    assert UUID(payload["id"]).version == 4
    stored = PhotoFile.objects.get(pk=payload["id"])
    assert stored.order_id is None and stored.uploaded_by_id == scenario.owner.pk
    assert (
        sha256(local_storage.get_file_bytes(stored.file_key)).digest() == sha256(original).digest()
    )
    download = client.get(payload["download_url"])
    assert download.status_code == 200
    assert b"".join(download.streaming_content) == original


@pytest.mark.parametrize(
    ("source", "filename"),
    [
        ("BMP", "wrong.bmp"),
        ("PDF", "wrong.pdf"),
        ("PNG", "renamed.jpg"),
        ("TEXT", "fake.jpg"),
        ("EMPTY", "empty.jpg"),
    ],
)
def test_631_rejects_invalid_files_but_keeps_previously_accepted_draft(
    scenario, authenticated, local_storage, source, filename
):
    """A later invalid part cannot overwrite an accepted photo or its metadata."""
    client = authenticated(scenario.owner)
    first = client.post(f"{API}/photos/upload/", {"file": photo_upload()}, format="multipart")
    assert first.status_code == 201
    stored = PhotoFile.objects.get(pk=first.json()["id"])
    data = {"TEXT": b"plain text", "PDF": b"%PDF-1.6", "EMPTY": b""}.get(source)
    if data is None:
        data = image_bytes(source)
    response = client.post(
        f"{API}/photos/upload/", {"file": photo_upload(data, filename)}, format="multipart"
    )
    error = assert_error(response, 400)
    assert any(text in str(error).lower() for text in ("формат", "повреж", "пуст"))
    assert PhotoFile.objects.filter(uploaded_by=scenario.owner).count() == 1
    assert local_storage.get_file_bytes(stored.file_key) == image_bytes()


def test_631_accepts_tiff_at_exact_fifty_mib_and_rejects_fifty_one(
    scenario, authenticated, local_storage
):
    """Exercise exact upload boundaries through the multipart endpoint."""
    client = authenticated(scenario.owner)
    limit = 50 * 1024 * 1024
    tiff = image_bytes("TIFF").ljust(limit, b"\0")
    accepted = client.post(
        f"{API}/photos/upload/", {"file": photo_upload(tiff, "limit.tiff")}, format="multipart"
    )
    assert accepted.status_code == 201, accepted.content
    assert accepted.json()["size_bytes"] == limit
    stored = PhotoFile.objects.get(pk=accepted.json()["id"])
    assert stored.size_bytes == limit
    assert sha256(local_storage.get_file_bytes(stored.file_key)).digest() == sha256(tiff).digest()

    larger = tiff + b"\0" * (1024 * 1024)
    rejected = client.post(
        f"{API}/photos/upload/",
        {"file": photo_upload(larger, "too-large.tiff")},
        format="multipart",
    )
    assert "50 МБ" in str(assert_error(rejected, 400))
    assert PhotoFile.objects.filter(uploaded_by=scenario.owner).count() == 1


@pytest.mark.parametrize(
    "invalid",
    [
        pytest.param({"width_cm": "500.0", "height_cm": "500.0"}, id="out-of-bounds"),
        pytest.param({"material": "Неизвестный материал"}, id="material"),
        pytest.param({"options": ["Несовместимая опция"]}, id="option"),
        pytest.param({"quantity": 0}, id="zero"),
        pytest.param({"quantity": -1}, id="negative"),
    ],
)
def test_632_rejects_print_dimensions_material_options_and_quantity(
    scenario, authenticated, invalid
):
    """Incompatible print parameters never get a quote or a confirmed order."""
    client = authenticated(scenario.owner)
    upload = client.post(f"{API}/photos/upload/", {"file": photo_upload()}, format="multipart")
    assert upload.status_code == 201
    item = order_item(scenario.service, upload.json()["id"], **invalid)
    assert_error(
        client.post(f"{API}/orders/calculate-price/", {"items": [item]}, format="json"), 400
    )
    assert_error(
        client.post(
            f"{API}/orders/",
            {"items": [item], "pickup_salon_id": str(scenario.a.pk)},
            format="json",
        ),
        400,
    )
    assert not Order.objects.exists()
    assert not PhotoFile.objects.get(pk=upload.json()["id"]).order_id


def test_633_calculates_item_prices_and_confirms_exact_saved_details(scenario, authenticated):
    """A quote and a confirmed multi-file order share the same Decimal tariff."""
    client = authenticated(scenario.owner)
    uploads = []
    for fmt, name in [("JPEG", "first.jpg"), ("PNG", "second.png")]:
        response = client.post(
            f"{API}/photos/upload/",
            {"file": photo_upload(image_bytes(fmt), name)},
            format="multipart",
        )
        assert response.status_code == 201
        uploads.append(response.json()["id"])
    items = [
        order_item(scenario.service, uploads[0], quantity=2, options=["Рамка"]),
        order_item(
            scenario.service, uploads[1], width_cm="20.5", height_cm="31.0", material="Холст"
        ),
    ]
    first = (Decimal("10.00") + Decimal(150) * Decimal("0.10") + Decimal("2.50")) * 2
    second = Decimal("10.00") + Decimal("20.5") * Decimal("31.0") * Decimal("0.10")
    quote = client.post(f"{API}/orders/calculate-price/", {"items": items}, format="json")
    assert quote.status_code == 200, quote.content
    assert [Decimal(str(price)) for price in quote.json()["item_prices"]] == [first, second]
    assert Decimal(str(quote.json()["total_price"])) == first + second
    assert not Order.objects.exists()

    response = client.post(
        f"{API}/orders/", {"items": items, "pickup_salon_id": str(scenario.a.pk)}, format="json"
    )
    assert response.status_code == 201, response.content
    payload = response.json()
    assert UUID(payload["id"]).version == 4
    assert payload["pickup_code"].isdigit()
    order = Order.objects.get(pk=payload["id"])
    assert order.pickup_salon_id == scenario.a.pk
    assert order.order_number == payload["order_number"]
    assert order.total_price == first + second
    assert order.status == OrderStatus.ASSIGNED_TO_SALON
    assert OrderStatus.NEW in order.history.values_list("new_status", flat=True)
    by_photo = {str(item.photo_id): item for item in order.items.all()}
    assert by_photo[uploads[0]].quantity == 2
    assert by_photo[uploads[0]].options == ["Рамка"]
    assert by_photo[uploads[1]].material == "Холст"
    assert (by_photo[uploads[1]].width_cm, by_photo[uploads[1]].height_cm) == (20.5, 31.0)


def test_633_hidden_pickup_foreign_or_reused_photo_never_creates_an_order(
    scenario, authenticated, online_order
):
    """Use a hidden branch, a photo owned by another user and a previously consumed draft."""
    client = authenticated(scenario.owner)
    upload = client.post(f"{API}/photos/upload/", {"file": photo_upload()}, format="multipart")
    assert upload.status_code == 201
    photo_id = upload.json()["id"]
    line = order_item(scenario.service, photo_id)
    response = client.post(
        f"{API}/orders/",
        {"items": [line], "pickup_salon_id": str(scenario.hidden.pk)},
        format="json",
    )
    assert_error(response, 400, "VALIDATION_ERROR")
    stranger = authenticated(scenario.stranger)
    payload = {"items": [line], "pickup_salon_id": str(scenario.a.pk)}
    denied = stranger.post(f"{API}/orders/", payload, format="json")
    assert_error(denied, 403, "FORBIDDEN")
    assert not Order.objects.exists()
    assert PhotoFile.objects.get(pk=photo_id).order_id is None

    existing = online_order()
    denied = client.post(
        f"{API}/orders/",
        {
            "items": [order_item(scenario.service, existing.photo["id"])],
            "pickup_salon_id": str(scenario.a.pk),
        },
        format="json",
    )
    assert_error(denied, 403, "FORBIDDEN")
    assert Order.objects.count() == 1
    assert PhotoFile.objects.get(pk=existing.photo["id"]).order_id == existing.order.id


def test_633_cancelling_a_draft_deletes_the_file_but_not_unrelated_uploads(
    scenario, authenticated, local_storage
):
    """Discard a draft without creating an order or touching another customer's draft."""
    owner = authenticated(scenario.owner)
    stranger = authenticated(scenario.stranger)
    own = owner.post(f"{API}/photos/upload/", {"file": photo_upload()}, format="multipart").json()
    other_response = stranger.post(
        f"{API}/photos/upload/", {"file": photo_upload()}, format="multipart"
    )
    assert other_response.status_code == 201
    other = other_response.json()
    own_photo = PhotoFile.objects.get(pk=own["id"])
    other_photo = PhotoFile.objects.get(pk=other["id"])
    denied = owner.delete(f"{API}/photos/{other_photo.pk}/")
    assert_error(denied, 403, "FORBIDDEN")

    cancelled = owner.delete(f"{API}/photos/{own_photo.pk}/")
    assert cancelled.status_code == 204, cancelled.content
    assert not Order.objects.exists()
    assert not local_storage.exists(own_photo.file_key)
    assert local_storage.exists(other_photo.file_key)


@pytest.mark.security
def test_651_protected_download_preserves_bytes_and_does_not_mount_public_originals(
    scenario, authenticated, online_order
):
    """The processing salon can download an original, while other actors cannot."""
    placed = online_order()
    file_path = f"{API}/photos/{placed.photo['id']}/download/"
    response = authenticated(scenario.manager_a).get(file_path)
    assert response.status_code == 200, response.content
    assert b"".join(response.streaming_content) == image_bytes()
    assert_error(authenticated(scenario.manager_b).get(file_path), 403, "FORBIDDEN")
    assert_error(authenticated(scenario.stranger).get(file_path), 403, "FORBIDDEN")
    assert APIClient().get(file_path).status_code == 401
    file_key = PhotoFile.objects.get(pk=placed.photo["id"]).file_key
    assert APIClient().get(f"/media/storage/{Path(file_key).as_posix()}").status_code != 200


def test_633_twenty_file_cart_remembers_every_line_and_calculates_exact_total(
    scenario, authenticated
):
    """The documented batch of 20 files remains one logical customer order."""
    client = authenticated(scenario.owner)
    items = []
    for index in range(20):
        fmt, ext = ("JPEG", "jpg") if index % 2 == 0 else ("PNG", "png")
        response = client.post(
            f"{API}/photos/upload/",
            {"file": photo_upload(image_bytes(fmt), f"photo-{index}.{ext}")},
            format="multipart",
        )
        assert response.status_code == 201, response.content
        items.append(order_item(scenario.service, response.json()["id"], quantity=index + 1))
    response = client.post(f"{API}/orders/calculate-price/", {"items": items}, format="json")
    assert response.status_code == 200, response.content
    assert len(response.json()["item_prices"]) == 20
    # Each 10 × 15 copy costs 25 rubles, with runs 1 through 20.
    assert Decimal(str(response.json()["total_price"])) == Decimal("5250.00")
    response = client.post(
        f"{API}/orders/",
        {"items": items, "pickup_salon_id": str(scenario.a.pk)},
        format="json",
    )
    assert response.status_code == 201, response.content
    order = Order.objects.get(pk=response.json()["id"])
    assert order.items.count() == order.photos.count() == 20
    assert order.total_price == Decimal("5250.00")


@pytest.mark.security
def test_651_download_ticket_expires_after_900_seconds_and_is_bound_to_requester(
    scenario, authenticated, online_order, monkeypatch
):
    """The same authorized user may use their link until the 900-second threshold."""
    order = online_order().order
    manager = authenticated(scenario.manager_a)
    issued_at = 1_800_000_000
    monkeypatch.setattr(signing, "time", SimpleNamespace(time=lambda: issued_at))
    response = manager.get(f"{API}/orders/{order.pk}/")
    assert response.status_code == 200
    link = response.json()["photos"][0]["download_url"]
    assert "?ticket=" in link
    # A different principal requires a new link even if their role permits the file.
    assert_error(authenticated(scenario.admin).get(link), 403, "FORBIDDEN")
    assert APIClient().get(link).status_code == 401

    monkeypatch.setattr(signing, "time", SimpleNamespace(time=lambda: issued_at + 900))
    at_boundary = manager.get(link)
    assert at_boundary.status_code == 200
    assert b"".join(at_boundary.streaming_content) == image_bytes()
    monkeypatch.setattr(signing, "time", SimpleNamespace(time=lambda: issued_at + 901))
    assert_error(manager.get(link), 403, "FORBIDDEN")
