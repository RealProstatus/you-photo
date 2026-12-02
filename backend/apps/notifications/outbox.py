"""Deliver queued Telegram status notifications outside order requests."""

import logging
from datetime import timedelta

from django.db import connection, transaction
from django.utils import timezone

from apps.core.enums import OrderStatus
from apps.notifications.models import OrderNotification
from apps.notifications.services import AppriseNotificationService

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 5


def _send(event: OrderNotification) -> bool:
    order = event.order
    user = order.client
    comment = event.comment
    if event.new_status == OrderStatus.READY_FOR_PICKUP:
        comment = (
            f"{comment} Адрес выдачи: {order.pickup_salon.address}. "
            f"Код выдачи: {order.pickup_code}."
        ).strip()
    try:
        return bool(
            AppriseNotificationService().send_order_status_changed(
                user, order, old_status=event.old_status,
                new_status=event.new_status, comment=comment,
            )
        )
    except Exception:  # noqa: BLE001 - record failure and retry without logging provider data
        logger.warning("Order status notification could not be sent.")
        return False


def deliver_pending_notifications(limit: int = 50) -> int:
    """Process a bounded batch of due notifications and return the attempts handled."""
    handled = 0
    for _ in range(limit):
        with transaction.atomic():
            now = timezone.now()
            pending = OrderNotification.objects.filter(
                delivered_at__isnull=True, next_attempt_at__lte=now,
                attempts__lt=MAX_ATTEMPTS,
            ).order_by("created_at", "pk")
            if connection.features.has_select_for_update_skip_locked:
                pending = pending.select_for_update(skip_locked=True)
            else:
                pending = pending.select_for_update()
            event = pending.first()
            if event is None:
                break
            actor = event.order.client
            if actor is None or actor.is_blocked or not actor.is_active or not actor.telegram_chat_id:
                event.attempts = MAX_ATTEMPTS
            else:
                event.attempts += 1
                if _send(event):
                    event.delivered_at = timezone.now()
                else:
                    event.next_attempt_at = now + timedelta(minutes=2 ** (event.attempts - 1))
            event.save(update_fields=["attempts", "delivered_at", "next_attempt_at"])
            handled += 1
    return handled
