"""Reusable Qt components for serial background actions and inline feedback."""

import logging
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal, Slot
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from desktop.api_client.rest_client import ApiError

logger = logging.getLogger(__name__)


class _ActionSignals(QObject):
    complete = Signal(object, object)


class _Worker(QRunnable):
    def __init__(self, operation: Callable[[], Any]) -> None:
        super().__init__()
        self.operation = operation
        self.signals = _ActionSignals()

    @Slot()
    def run(self) -> None:
        """Report results to the Qt main thread, including handled failures."""
        try:
            result = self.operation()
        except Exception as error:  # noqa: BLE001 - report all worker failures to the UI
            self.signals.complete.emit(None, error)
        else:
            self.signals.complete.emit(result, None)


class ActionRunner(QObject):
    """Run one network or device operation at a time without blocking Qt."""

    busy_changed = Signal(bool)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self._callbacks: tuple[Callable, Callable] | None = None

    @property
    def busy(self) -> bool:
        """Return whether a user action or queue refresh is in flight."""
        return self._callbacks is not None

    def submit(self, operation: Callable, success: Callable, failure: Callable) -> bool:
        """Start the action if the serial worker is available."""
        if self.busy:
            return False
        self._callbacks = (success, failure)
        worker = _Worker(operation)
        worker.signals.complete.connect(self._deliver, Qt.ConnectionType.QueuedConnection)
        self.busy_changed.emit(True)
        self.pool.start(worker)
        return True

    @Slot(object, object)
    def _deliver(self, result: Any, error: Exception | None) -> None:
        success, failure = self._callbacks
        self._callbacks = None
        self.busy_changed.emit(False)
        if error is None:
            success(result)
        else:
            failure(error)

    def wait(self) -> None:
        """Wait for completion during application shutdown before deleting scratch files."""
        self.pool.waitForDone()


def plain_label(text: str = "", *, wrap: bool = False) -> QLabel:
    """Render messages and values as plain text, including employee input."""
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(wrap)
    return label


class WorkspacePage(QWidget):
    """A tab with action controls and an accessible status label."""

    def __init__(self, runner: ActionRunner) -> None:
        super().__init__()
        self.runner = runner
        self.layout = QVBoxLayout(self)
        self.feedback = plain_label(wrap=True)
        self.feedback.setObjectName("feedback")
        self.feedback.setAccessibleName("Результат действия")

    def message(self, text: str, *, error: bool = False) -> None:
        """Display a status or error beside the controls that initiated the action."""
        self.feedback.setText(text)
        self.feedback.setStyleSheet("color: #a52b23;" if error else "color: #355a52;")

    def error(self, error: Exception) -> None:
        """Show expected failures and log unexpected failures for diagnosis."""
        if isinstance(error, (ApiError, ValueError, RuntimeError)):
            self.message(str(error), error=True)
        elif isinstance(error, OSError):
            self.message("Не удалось прочитать или сохранить файл. Проверьте путь.", error=True)
        else:
            logger.error("Unexpected desktop error", exc_info=error)
            self.message("Не удалось выполнить действие. Повторите попытку.", error=True)

    def run(self, operation: Callable, success: Callable, failure: Callable | None = None) -> None:
        """Schedule an employee action or indicate that another action is running."""
        if self.runner.submit(operation, success, failure or self.error):
            self.message("Выполняется…")
        else:
            self.message("Дождитесь завершения текущего действия.")

    def confirm_catalog_impact(self, error: Exception, retry: Callable[[], None]) -> None:
        """Ask before making a catalog change that moves active orders."""
        from PySide6.QtWidgets import QMessageBox

        self.error(error)
        if not isinstance(error, ApiError) or error.code != "ACTIVE_ORDERS_CONFLICT":
            return
        accepted = QMessageBox.question(
            self,
            "Перераспределение заказов",
            "Изменение затрагивает активные заказы. Сохранить и отправить их на перераспределение?",
        )
        if accepted == QMessageBox.StandardButton.Yes:
            retry()
