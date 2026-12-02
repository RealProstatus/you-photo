"""Transactional order lifecycle and salon routing."""

import secrets
from datetime import timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q, QuerySet

from apps.core.enums import DocumentStandard, OrderStatus, OrderType, UserRole
from apps.core.exceptions import (
    EquipmentMismatchError,
    InvalidPickupCodeError,
    InvalidStatusTransitionError,
    PermissionDeniedDomainError,
)
from apps.core.models import Order, OrderItem, OrderStatusHistory, PhotoFile, Salon, Service, User
from apps.core.services.pricing import calculate_prices, document_quote
from apps.notifications.models import OrderNotification
from apps.notifications.services import AppriseNotificationService


def visible_orders(actor: User) -> QuerySet[Order]:
    """Apply the same ownership and salon rules to every order read."""
    qs = Order.objects.all()
    if actor.role == UserRole.ADMIN:
        return qs
    if actor.role == UserRole.MANAGER and actor.salon_id is not None:
        return qs.filter(Q(assigned_salon_id=actor.salon_id) | Q(pickup_salon_id=actor.salon_id))
    if actor.role == UserRole.CLIENT:
        return qs.filter(client_id=actor.pk)
    return qs.none()


def lock_salons() -> list[Salon]:
    """Serialize salon mutations and assignment decisions in a stable lock order."""
    return list(Salon.objects.select_for_update().order_by("pk"))


def _locked_order(actor: User, order_id: UUID) -> Order:
    order = visible_orders(actor).select_for_update().filter(pk=order_id).first()
    if order is None:
        raise PermissionDeniedDomainError("Заказ недоступен.")
    return order


def _owned_drafts(actor: User, photo_ids: set[UUID]) -> dict[UUID, PhotoFile]:
    if not photo_ids:
        raise ValidationError("Загрузите хотя бы одну фотографию.")
    photos = {
        photo.pk: photo
        for photo in PhotoFile.objects.select_for_update().filter(
            pk__in=photo_ids, uploaded_by_id=actor.pk, order__isnull=True,
            is_deleted_from_storage=False,
        ).order_by("pk")
    }
    if photos.keys() != photo_ids:
        raise PermissionDeniedDomainError("Один или несколько файлов недоступны для заказа.")
    return photos


def _transition(
    order: Order, target: OrderStatus, actor: User | None = None, comment: str = "",
) -> None:
    previous = order.get_status()
    order.change_status(target, actor=actor, comment=comment)
    if order.order_type == OrderType.ONLINE and order.client_id and order.client.telegram_chat_id:
        OrderNotification.objects.create(
            order=order, old_status=previous, new_status=target, comment=comment,
        )


def _sync_loads(*salon_ids: UUID | None) -> None:
    for salon_id in set(salon_ids) - {None}:
        total = Order.objects.filter(
            assigned_salon_id=salon_id, status__in=Salon.ACTIVE_LOAD_STATUSES,
        ).count()
        Salon.objects.filter(pk=salon_id).update(current_load=total)


def route_order(order: Order, salons: list[Salon], *, excluded: UUID | None = None) -> None:
    """Assign the lowest-cost eligible salon or preserve the pending queue."""
    candidates = [
        salon for salon in salons if salon.pk != excluded and salon.can_fulfill_order(order)
    ]

    def score(salon: Salon) -> tuple[Decimal, Decimal, UUID]:
        delivery = Decimal(0) if salon.pk == order.pickup_salon_id else salon.delivery_cost
        return salon.get_current_load() * Decimal(100) + delivery, delivery, salon.pk

    previous = order.assigned_salon_id
    if not candidates:
        if order.status == OrderStatus.NEW:
            _transition(order, OrderStatus.PENDING_ROUTING, comment="Подходящий салон не найден.")
        return
    selected = min(candidates, key=score)
    order.assigned_salon = selected
    _transition(
        order, OrderStatus.ASSIGNED_TO_SALON, comment=f"Назначен салон: {selected.name}.",
    )
    _sync_loads(previous, selected.pk)


def _new_order(**fields: Any) -> Order:
    return Order.objects.create(
        order_number=f"YP-{uuid4().hex[:20].upper()}",
        pickup_code=f"{secrets.randbelow(1_000_000):06d}",
        **fields,
    )


@transaction.atomic
def create_online_order(
    actor: User, salon_id: UUID, items: list[dict[str, Any]],
) -> Order:
    """Create one client order and assign its salon within a single transaction."""
    if actor.role != UserRole.CLIENT or not actor.pdn_consent_at:
        raise PermissionDeniedDomainError("Оформление требует учётной записи клиента и согласия.")
    salons = lock_salons()
    pickup = next((salon for salon in salons if salon.pk == salon_id and salon.is_active), None)
    if pickup is None:
        raise ValidationError("Выберите действующий салон выдачи.")
    photos = _owned_drafts(actor, {item["photo_id"] for item in items})
    service_ids = {item["service"].pk for item in items}
    current_services = Service.objects.in_bulk(service_ids)
    if len(current_services) != len(service_ids):
        raise ValidationError("Услуга сейчас недоступна.")
    items = [item | {"service": current_services[item["service"].pk]} for item in items]
    total, prices = calculate_prices(items)
    order = _new_order(client=actor, pickup_salon=pickup, total_price=total)
    PhotoFile.objects.filter(pk__in=photos).update(order=order)
    OrderItem.objects.bulk_create(
        OrderItem(order=order, item_price=price, **item)
        for item, price in zip(items, prices, strict=True)
    )
    OrderStatusHistory.objects.create(order=order, actor=actor, new_status=OrderStatus.NEW)
    route_order(order, salons)
    return order


@transaction.atomic
def create_document_order(
    actor: User, photo_id: UUID, standard: DocumentStandard, copies: int,
) -> Order:
    """Record an in-salon order without client registration or automatic routing."""
    salons = lock_salons()
    pickup = next((s for s in salons if s.pk == actor.salon_id and s.is_active), None)
    if actor.role != UserRole.MANAGER or pickup is None:
        raise PermissionDeniedDomainError("Услуга доступна менеджеру действующего салона.")
    photo = _owned_drafts(actor, {photo_id})[photo_id]
    item, price = document_quote(standard, copies)
    order = _new_order(
        pickup_salon=pickup, assigned_salon=pickup, total_price=price,
        status=OrderStatus.PRINTING, order_type=OrderType.IN_SALON,
    )
    photo.order = order
    photo.save(update_fields=["order"])
    OrderItem.objects.create(order=order, photo=photo, item_price=price, **item)
    OrderStatusHistory.objects.create(order=order, actor=actor, new_status=OrderStatus.PRINTING)
    _sync_loads(pickup.pk)
    return order


@transaction.atomic
def reassign_order(actor: User, order_id: UUID, salon_id: UUID, comment: str) -> Order:
    """Manually assign one suitable fulfillment salon and retain the audit history."""
    if actor.role != UserRole.ADMIN:
        raise PermissionDeniedDomainError("Назначать салон может только администратор.")
    salons = lock_salons()
    order = _locked_order(actor, order_id)
    if order.status not in {OrderStatus.PENDING_ROUTING, OrderStatus.ASSIGNED_TO_SALON}:
        raise InvalidStatusTransitionError("Переназначение недоступно для этого статуса.")
    selected = next((s for s in salons if s.pk == salon_id), None)
    if selected is None or not selected.can_fulfill_order(order):
        raise EquipmentMismatchError("В выбранном салоне нет нужной услуги или оборудования.")
    if order.assigned_salon_id == selected.pk:
        return order
    previous = order.assigned_salon
    order.assigned_salon = selected
    old_name = previous.name if previous is not None else "не назначен"
    audit = f"Салон: {old_name} → {selected.name}."
    _transition(order, OrderStatus.ASSIGNED_TO_SALON, actor, f"{audit} {comment}".strip())
    _sync_loads(previous.pk if previous is not None else None, selected.pk)
    return order


def staff_statuses(order: Order, actor: User) -> list[OrderStatus]:
    """List actions available through the status endpoint."""
    if actor.role not in {UserRole.ADMIN, UserRole.MANAGER}:
        return []
    choices = [
        target for target in OrderStatus
        if target not in {OrderStatus.NEW, OrderStatus.ASSIGNED_TO_SALON, OrderStatus.COMPLETED}
        and order.can_transition_to(target, actor)
    ]
    return choices


def send_back_to_routing(
    order: Order, actor: User, salons: list[Salon], comment: str,
) -> None:
    """Release the original salon before attempting assignment elsewhere."""
    previous = order.assigned_salon_id
    _transition(order, OrderStatus.PENDING_ROUTING, actor, comment)
    order.assigned_salon = None
    order.save(update_fields=["assigned_salon"])
    _sync_loads(previous)
    route_order(order, salons, excluded=previous)


@transaction.atomic
def update_status(actor: User, order_id: UUID, target: OrderStatus, comment: str) -> Order:
    """Apply a permitted staff action and keep order history and load in sync."""
    salons = lock_salons()
    order = _locked_order(actor, order_id)
    if actor.role not in {UserRole.ADMIN, UserRole.MANAGER}:
        raise PermissionDeniedDomainError("Менять статус может только сотрудник.")
    if (
        target == OrderStatus.READY_FOR_PICKUP
        and order.status in {OrderStatus.PRINTING, OrderStatus.FINISHING}
        and order.assigned_salon_id != order.pickup_salon_id
    ):
        target = OrderStatus.IN_TRANSIT
    if target not in staff_statuses(order, actor):
        raise InvalidStatusTransitionError("Этот переход статуса недопустим.")
    if target in {OrderStatus.NEEDS_CLARIFICATION, OrderStatus.PENDING_ROUTING} and not comment:
        raise ValidationError("Укажите причину изменения статуса.")
    if target == OrderStatus.PENDING_ROUTING:
        send_back_to_routing(order, actor, salons, comment)
    else:
        _transition(order, target, actor, comment)
        _sync_loads(order.assigned_salon_id)
    return order


def _can_handover(order: Order, actor: User) -> bool:
    return actor.role == UserRole.ADMIN or (
        actor.role == UserRole.MANAGER and actor.salon_id == order.pickup_salon_id
    )


@transaction.atomic
def complete_pickup(
    actor: User, order_id: UUID, code: str, *, paid: bool, immediate: bool,
) -> Order:
    """Complete an order after in-salon payment and pickup verification."""
    lock_salons()
    order = _locked_order(actor, order_id)
    if not _can_handover(order, actor):
        raise PermissionDeniedDomainError("Выдача доступна сотруднику салона выдачи.")
    if order.status != OrderStatus.READY_FOR_PICKUP:
        raise InvalidStatusTransitionError("Заказ ещё не готов к выдаче.")
    if not paid:
        raise ValidationError("Подтвердите оплату в салоне.")
    walk_in = (
        immediate and order.order_type == OrderType.IN_SALON
        and actor.role == UserRole.MANAGER and actor.salon_id == order.pickup_salon_id
    )
    if not walk_in and not order.verify_pickup_code(code):
        raise InvalidPickupCodeError("Неверный код выдачи.")
    _transition(order, OrderStatus.COMPLETED, actor, "Оплата и выдача подтверждены.")
    order.photos.update(delete_after=order.completed_at + timedelta(days=settings.FILE_RETENTION_DAYS))
    _sync_loads(order.assigned_salon_id)
    return order


def remind_pickup(actor: User, order_id: UUID) -> bool:
    """Notify the registered client without changing the order state."""
    order = visible_orders(actor).filter(pk=order_id).first()
    if order is None or not _can_handover(order, actor):
        raise PermissionDeniedDomainError("Напоминание доступно сотруднику салона выдачи.")
    if order.status != OrderStatus.READY_FOR_PICKUP:
        raise InvalidStatusTransitionError("Заказ ещё не готов к выдаче.")
    return bool(
        order.client_id
        and order.client.telegram_chat_id
        and AppriseNotificationService().send_pickup_reminder(order.client, order)
    )


@transaction.atomic
def answer_clarification(
    actor: User, order_id: UUID, agree: bool, photo_id: UUID | None,
    replacement_id: UUID | None,
) -> Order:
    """Resume an owned order after explicit approval or a draft photo replacement."""
    lock_salons()
    order = _locked_order(actor, order_id)
    if actor.role != UserRole.CLIENT or order.client_id != actor.pk:
        raise PermissionDeniedDomainError("Подтверждение доступно только клиенту заказа.")
    if order.status != OrderStatus.NEEDS_CLARIFICATION:
        raise InvalidStatusTransitionError("Заказ не ожидает уточнения.")
    if agree and photo_id is None and replacement_id is None:
        comment = "Клиент подтвердил печать без замены."
    elif not agree and photo_id is not None and replacement_id is not None:
        lines = order.items.filter(photo_id=photo_id)
        if not lines.exists():
            raise ValidationError("Выберите фотографию из этого заказа.")
        replacement = _owned_drafts(actor, {replacement_id})[replacement_id]
        replacement.order = order
        replacement.save(update_fields=["order"])
        lines.update(photo=replacement)
        comment = "Клиент заменил фотографию."
    else:
        raise ValidationError("Подтвердите печать или укажите файл для замены.")
    _transition(order, OrderStatus.IN_PROGRESS, actor, comment)
    _sync_loads(order.assigned_salon_id)
    return order
