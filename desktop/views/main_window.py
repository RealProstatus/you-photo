"""Role-specific employee workstation shell."""

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QHBoxLayout,
    QMainWindow,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from desktop.api_client.rest_client import RestApiClient
from desktop.hardware.camera_service import DocumentCropper, UsbCameraService
from desktop.hardware.printer_service import WindowsPrinterService
from desktop.presenters.document_photo_presenter import DocumentPhotoPresenter
from desktop.presenters.order_queue_presenter import OrderQueuePresenter
from desktop.views.common import ActionRunner, plain_label
from desktop.views.document_photo_tab import DocumentPhotoTab
from desktop.views.employees_tab import EmployeesTab
from desktop.views.order_queue_tab import OrderQueueTab
from desktop.views.salon_admin_tab import SalonAdminTab
from desktop.views.services_tab import ServicesTab


class MainWindow(QMainWindow):
    """Compose the views allowed for the authenticated role."""

    def __init__(self, api: RestApiClient, runner: ActionRunner, scratch_path: Path) -> None:
        super().__init__()
        user = api.user
        role = user.get("role")
        if role not in {"ADMIN", "MANAGER"}:
            raise ValueError("Доступ разрешен только сотрудникам салона.")
        salon_id = user.get("salon_id")
        role_label = "Администратор" if role == "ADMIN" else "Менеджер"
        self.setWindowTitle(f"YouPhoto · {role_label}")
        self.resize(1240, 850)
        self.setMinimumSize(940, 650)
        self.logout_requested = False

        root = QWidget()
        layout = QVBoxLayout(root)
        header = plain_label(f"{user.get('name') or user.get('email', '')} · {role_label}")
        header.setObjectName("workspaceHeader")
        self.logout_button = QPushButton("Выйти")
        self.logout_button.setObjectName("logoutButton")
        self.logout_button.clicked.connect(self._logout)
        header_layout = QHBoxLayout()
        header_layout.addWidget(header, 1)
        header_layout.addWidget(self.logout_button)
        layout.addLayout(header_layout)
        self.tabs = QTabWidget()
        self.tabs.setObjectName("workspaceTabs")
        tab_bar = self.tabs.tabBar()
        tab_bar.setObjectName("workspaceTabBar")
        tab_bar.setDrawBase(False)
        tab_bar.setExpanding(False)
        tab_bar.setElideMode(Qt.TextElideMode.ElideNone)
        tab_bar.setUsesScrollButtons(True)
        layout.addWidget(self.tabs)
        self.setCentralWidget(root)
        self.printer = WindowsPrinterService()
        self.queue = OrderQueueTab(
            runner,
            OrderQueuePresenter(api, self.printer),
            role=role,
            salon_id=salon_id,
        )
        self.tabs.addTab(self.queue, "Очередь заказов")
        self.documents = None
        if role == "MANAGER":
            presenter = DocumentPhotoPresenter(
                api,
                UsbCameraService(scratch_path),
                DocumentCropper(),
                self.printer,
            )
            self.documents = DocumentPhotoTab(runner, presenter)
            self.tabs.addTab(self.documents, "Фото на документы")
        self.catalog = SalonAdminTab(runner, api, role=role, salon_id=salon_id)
        self.tabs.addTab(self.catalog, "Салоны и оборудование" if role == "ADMIN" else "Мой салон")
        self.employees = None
        self.services = None
        if role == "ADMIN":
            self.services = ServicesTab(runner, api)
            self.tabs.addTab(self.services, "Услуги")
            self.employees = EmployeesTab(runner, api)
            self.tabs.addTab(self.employees, "Сотрудники")
        self.runner = runner
        self._loaded = {self.queue}
        self._pending_tab = False
        self.tabs.currentChanged.connect(self._tab_changed)
        runner.busy_changed.connect(self._resume_pending_tab)
        self.queue.refresh()

    def _tab_changed(self, _index: int) -> None:
        selected = self.tabs.currentWidget()
        if self.runner.busy:
            self._pending_tab = True
            return
        self._pending_tab = False
        if selected is self.queue:
            self.queue.refresh()
        elif selected not in self._loaded:
            self._loaded.add(selected)
            if selected is self.documents:
                self.documents.refresh_printers()
            else:
                selected.refresh()

    def _resume_pending_tab(self, busy: bool) -> None:
        self.logout_button.setEnabled(not busy)
        if not busy and self._pending_tab:
            QTimer.singleShot(0, self, lambda: self._tab_changed(self.tabs.currentIndex()))

    def _logout(self) -> None:
        self.logout_requested = True
        self.close()

    def closeEvent(self, event) -> None:
        """Stop queue polling before the main event loop exits."""
        self.queue.timer.stop()
        super().closeEvent(event)
