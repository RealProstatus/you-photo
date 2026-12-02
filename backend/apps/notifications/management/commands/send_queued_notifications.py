"""Process the transactional Telegram notification queue."""

import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from apps.notifications.outbox import deliver_pending_notifications


class Command(BaseCommand):
    """Deliver due events once or run a long-lived polling worker."""

    help = "Отправить уведомления об изменениях заказов из очереди."

    def add_arguments(self, parser) -> None:
        """Add the optional worker mode."""
        parser.add_argument("--watch", action="store_true")

    def handle(self, *args: object, **options: object) -> None:
        """Process due messages and wait briefly in worker mode."""
        del args
        while True:
            processed = deliver_pending_notifications()
            if processed or not options["watch"]:
                self.stdout.write(f"Обработано уведомлений: {processed}")
            if not options["watch"]:
                return
            close_old_connections()
            time.sleep(5)
