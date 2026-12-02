"""Catalog changes that preserve order and salon assignment invariants."""

from typing import Any
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.core.enums import OrderStatus, UserRole
from apps.core.exceptions import ActiveOrdersConflictError, PermissionDeniedDomainError
from apps.core.models import Equipment, Order, Salon, Service, User
from apps.core.services.orders import lock_salons, send_back_to_routing


def editable_salon(actor: User, salon_id: UUID) -> Salon:
    """Resolve a salon the current staff member is allowed to maintain."""
    if actor.role != UserRole.ADMIN and (
        actor.role != UserRole.MANAGER or actor.salon_id != salon_id
    ):
        raise PermissionDeniedDomainError("Доступ к справочнику этого салона запрещён.")
    salon = Salon.objects.filter(pk=salon_id, archived_at__isnull=True).first()
    if salon is None:
        raise ValidationError("Салон не найден.")
    return salon


def active_orders(salon: Salon) -> list[Order]:
    """Lock incomplete orders in the salon's fulfillment queue."""
    return list(
        salon.assigned_orders.select_for_update().filter(
            status__in=Salon.ACTIVE_LOAD_STATUSES,
        ).order_by("pk")
    )


def apply_catalog_impact(
    actor: User, salons: list[Salon], affected: list[Order], *, confirmed: bool,
) -> None:
    """Require confirmation and return affected orders to routing atomically."""
    if not affected:
        return
    if not confirmed or any(
        o.status not in {OrderStatus.ASSIGNED_TO_SALON, OrderStatus.IN_PROGRESS}
        for o in affected
    ):
        error = ActiveOrdersConflictError(
            "Изменение затрагивает активные заказы. Подтвердите перераспределение "
            "или завершите уже начатую печать и оформление."
        )
        error.affected_order_ids = [str(order.pk) for order in affected]
        raise error
    for order in affected:
        send_back_to_routing(order, actor, salons, "Изменён справочник салона.")


@transaction.atomic
def update_salon_catalog(
    actor: User, salon_id: UUID, *, service_ids: list[UUID],
    equipment: list[dict[str, Any]], confirm_reassign: bool,
) -> Salon:
    """Update a salon catalog and optionally reroute affected active orders."""
    salons = lock_salons()
    salon = editable_salon(actor, salon_id)
    orders = [order for order in active_orders(salon) if salon.can_fulfill_order(order)]
    services = list(Service.objects.filter(pk__in=service_ids, is_active=True))
    if len(services) != len(set(service_ids)):
        raise ValidationError("Выбрана недоступная услуга.")

    current = {row.pk: row for row in salon.equipment.all()}
    retained: set[UUID] = set()
    for data in equipment:
        fields = data.copy()
        equipment_id = fields.pop("id", None)
        if equipment_id is None:
            row = Equipment.objects.create(salon=salon, **fields)
        else:
            row = current.get(equipment_id)
            if row is None or equipment_id in retained:
                raise ValidationError("Выбрано неизвестное или повторяющееся оборудование.")
            for key, value in fields.items():
                setattr(row, key, value)
            row.save(update_fields=list(fields))
        retained.add(row.pk)
    salon.equipment.exclude(pk__in=retained).delete()
    salon.services.set(services)

    affected = [order for order in orders if not salon.can_fulfill_order(order)]
    apply_catalog_impact(actor, salons, affected, confirmed=confirm_reassign)
    return salon


@transaction.atomic
def delete_salon(actor: User, salon_id: UUID) -> None:
    """Remove an empty salon or archive it while preserving historic orders."""
    if actor.role != UserRole.ADMIN:
        raise PermissionDeniedDomainError("Удалять салон может только администратор.")
    lock_salons()
    salon = editable_salon(actor, salon_id)
    if (
        salon.assigned_orders.exclude(status=OrderStatus.COMPLETED).exists()
        or salon.pickup_orders.exclude(status=OrderStatus.COMPLETED).exists()
    ):
        raise ActiveOrdersConflictError("У салона есть незавершённые заказы.")
    if salon.assigned_orders.exists() or salon.pickup_orders.exists():
        salon.archived_at = timezone.now()
        salon.is_active = False
        salon.save(update_fields=["archived_at", "is_active"])
    else:
        salon.delete()
