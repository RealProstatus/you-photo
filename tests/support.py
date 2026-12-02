"""Small, deterministic helpers for specification tests."""

from io import BytesIO

import pillow_heif
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

API = "/api/v1"
PASSWORD = "YouPhoto-shop-2026"


def image_bytes(format_name: str = "JPEG", size: tuple[int, int] = (32, 24)) -> bytes:
    """Encode a synthetic image in its real file format."""
    with Image.new("RGB", size, "#ac4e31") as image, BytesIO() as output:
        if format_name == "HEIC":
            pillow_heif.from_pillow(image).save(output)
        else:
            image.save(output, format_name)
        return output.getvalue()


def photo_upload(data: bytes | None = None, filename: str = "sample.jpg") -> SimpleUploadedFile:
    """Create a fresh multipart part; browsers may send a generic MIME type."""
    return SimpleUploadedFile(filename, image_bytes() if data is None else data)


def register_payload(**overrides) -> dict:
    """Produce valid synthetic account data with optional invalid fields."""
    return {
        "name": "Ирина Тестова",
        "email": "new-client@example.test",
        "phone": "+79990000006",
        "password": PASSWORD,
        "password_confirmation": PASSWORD,
        "pdn_consent": True,
        **overrides,
    }


def order_item(service, photo_id: str | None = None, **overrides) -> dict:
    """Produce an API line item using the specification's default photo format."""
    item = {
        "service_id": str(service.id),
        "width_cm": "10.0",
        "height_cm": "15.0",
        "quantity": 1,
        "material": "Бумага",
        "options": [],
    }
    if photo_id is not None:
        item["photo_id"] = photo_id
    return item | overrides


def assert_error(response, status: int, code: str | None = None) -> dict:
    """Assert a Russian API error with the documented response shape."""
    assert response.status_code == status, response.content
    payload = response.json()
    assert {"code", "message", "details"} <= payload.keys()
    if code is not None:
        assert payload["code"] == code
    assert any("а" <= c.lower() <= "я" for c in payload["message"])
    return payload
