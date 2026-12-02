"""Install a minimal demonstration catalog without overwriting existing records."""

from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.core.models import Equipment, Salon, Service
from apps.core.services.pricing import DOCUMENT_SERVICE_TYPE


class Command(BaseCommand):
    """Populate initial services, equipment and two example branches."""

    help = "Добавить стартовые услуги и два тестовых салона."

    @transaction.atomic
    def handle(self, *args: object, **options: object) -> None:
        """Create missing catalog records without modifying existing values."""
        del args, options
        print_service, _ = Service.objects.get_or_create(
            name="Фотопечать",
            defaults={
                "service_type": "print", "base_price": Decimal("12.00"),
                "price_per_sq_cm": Decimal("0.0800"),
                "required_equipment_type": "printer",
                "allowed_materials": ["Матовая", "Глянцевая"],
                "allowed_options": {"Ламинация": "30.00"},
            },
        )
        document_service, _ = Service.objects.get_or_create(
            name="Фото на документы",
            defaults={
                "service_type": DOCUMENT_SERVICE_TYPE, "base_price": Decimal("40.00"),
                "required_equipment_type": "printer",
                "allowed_materials": ["Матовая"],
            },
        )
        branches = [
            ("Учебный салон «Центр»", "Тестовый адрес 1", 60, 90),
            ("Учебный салон «Восток»", "Тестовый адрес 2", 30, 45),
        ]
        for name, address, width, height in branches:
            salon, created = Salon.objects.get_or_create(name=name, address=address)
            if created:
                Equipment.objects.create(
                    salon=salon, name="Фотопринтер", equipment_type="printer",
                    max_width_cm=width, max_height_cm=height,
                )
                salon.services.add(print_service, document_service)
        self.stdout.write(self.style.SUCCESS("Стартовый справочник готов."))
