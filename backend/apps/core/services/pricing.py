"""Order pricing and catalog validation."""

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from django.core.exceptions import ValidationError

from apps.core.enums import DOCUMENT_STANDARD_SPECS, DocumentStandard
from apps.core.models import Equipment, Service

MONEY = Decimal("0.01")
MAX_ITEM_PRICE = Decimal("99999999.99")
MAX_ORDER_PRICE = Decimal("9999999999.99")
DOCUMENT_SERVICE_TYPE = "document_photo"


def calculate_item_price(
    service: Service,
    width_cm: float,
    height_cm: float,
    quantity: int,
    material: str,
    options: list[str],
    *,
    check_equipment: bool = True,
) -> Decimal:
    """Validate a print specification and calculate its price in rubles."""
    materials = service.get_allowed_material_names()
    option_prices = service.get_allowed_options_map()
    if not service.is_active:
        raise ValidationError("Услуга сейчас недоступна.")
    width = Decimal(str(width_cm))
    height = Decimal(str(height_cm))
    if not width.is_finite() or not height.is_finite() or min(width, height) <= 0 or quantity <= 0:
        raise ValidationError("Размеры и тираж должны быть положительными.")
    if (materials and material not in materials) or (not materials and material):
        raise ValidationError("Выбранный материал недоступен для этой услуги.")
    if len(set(options)) != len(options) or any(option not in option_prices for option in options):
        raise ValidationError("Выбранные опции недоступны для этой услуги.")
    if check_equipment:
        equipment = Equipment.objects.filter(salon__is_active=True)
        if service.required_equipment_type:
            equipment = equipment.filter(equipment_type=service.required_equipment_type)
        # Keep nominal size validation separate from the current availability used by routing.
        if not any(device.supports_format(width_cm, height_cm) for device in equipment):
            raise ValidationError("Размер превышает возможности печати в сети салонов.")
    surcharges = sum((option_prices[option] for option in options), Decimal(0))
    price = (service.base_price + width * height * service.price_per_sq_cm + surcharges) * quantity
    price = price.quantize(MONEY, rounding=ROUND_HALF_UP)
    if not Decimal(0) <= price <= MAX_ITEM_PRICE:
        raise ValidationError("Стоимость позиции вне допустимого диапазона.")
    return price


def calculate_prices(items: list[dict[str, Any]]) -> tuple[Decimal, list[Decimal]]:
    """Price a set of prepared order items and return the total and line amounts."""
    prices = [
        calculate_item_price(
            item["service"], item["width_cm"], item["height_cm"],
            item["quantity"], item["material"], item["options"],
        )
        for item in items
    ]
    total = sum(prices, Decimal("0.00"))
    if total > MAX_ORDER_PRICE:
        raise ValidationError("Сумма заказа превышает допустимый предел.")
    return total, prices


def document_quote(standard: DocumentStandard, copies: int) -> tuple[dict[str, Any], Decimal]:
    """Resolve the document-print service and calculate a walk-in order quote."""
    service = Service.objects.filter(
        service_type=DOCUMENT_SERVICE_TYPE, is_active=True,
    ).order_by("pk").first()
    if service is None:
        raise ValidationError("Услуга «Фото на документы» не настроена.")
    spec = DOCUMENT_STANDARD_SPECS[standard]
    material = next(iter(service.get_allowed_material_names()), "")
    item = {
        "service": service,
        "width_cm": spec["width_cm"],
        "height_cm": spec["height_cm"],
        "quantity": copies,
        "material": material,
        "options": [],
    }
    return item, calculate_item_price(**item, check_equipment=False)
