"""Administrator controls for the shared service and pricing catalog."""

from decimal import Decimal, InvalidOperation

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
)

from desktop.api_client.rest_client import RestApiClient
from desktop.views.common import ActionRunner, WorkspacePage


class ServicesTab(WorkspacePage):
    """Create, edit and deactivate service definitions across salons."""

    def __init__(self, runner: ActionRunner, api: RestApiClient) -> None:
        super().__init__(runner)
        self.api = api
        self.services = QListWidget()
        self.services.setAccessibleName("Определения услуг")
        self.name = QLineEdit()
        self.kind = QLineEdit()
        self.price = QLineEdit("0.00")
        self.area_price = QLineEdit("0.0000")
        self.equipment = QLineEdit()
        self.materials = QPlainTextEdit()
        self.materials.setPlaceholderText("Один материал на строку")
        self.options = QPlainTextEdit()
        self.options.setPlaceholderText("Одна опция на строку, например: Рамка = 75.00")
        self.materials.setMaximumHeight(90)
        self.options.setMaximumHeight(90)
        self.active = QCheckBox("Услуга доступна")
        self.active.setChecked(True)
        self.refresh_button = QPushButton("Обновить список")
        self.new_button = QPushButton("Новая услуга")
        self.save_button = QPushButton("Сохранить услугу")
        actions = QHBoxLayout()
        actions.addWidget(self.refresh_button)
        actions.addWidget(self.new_button)
        self.layout.addLayout(actions)
        self.layout.addWidget(self.services, 1)
        form = QFormLayout()
        for label, field in (
            ("Название", self.name),
            ("Код услуги", self.kind),
            ("Базовая цена, ₽", self.price),
            ("Цена за см², ₽", self.area_price),
            ("Тип оборудования", self.equipment),
            ("Материалы", self.materials),
            ("Опции и наценки, ₽", self.options),
            ("Доступность", self.active),
        ):
            form.addRow(label, field)
        self.layout.addLayout(form)
        self.layout.addWidget(self.save_button)
        self.layout.addWidget(self.feedback)

        self.services.currentItemChanged.connect(self._select)
        self.refresh_button.clicked.connect(self.refresh)
        self.new_button.clicked.connect(self._new)
        self.save_button.clicked.connect(self._save)
        self.runner.busy_changed.connect(self._buttons)

    def refresh(self, selected_id: str | None = None) -> None:
        """Reload the global service list from the API."""
        selected = self.services.currentItem()
        if selected_id is None and selected is not None:
            selected_id = selected.data(Qt.ItemDataRole.UserRole)["id"]

        def loaded(services) -> None:
            selected_item = None
            with QSignalBlocker(self.services):
                self.services.clear()
                for service in services:
                    suffix = "" if service["is_active"] else " (выключена)"
                    item = QListWidgetItem(service["name"] + suffix, self.services)
                    item.setData(Qt.ItemDataRole.UserRole, service)
                    if service["id"] == selected_id:
                        selected_item = item
                self.services.setCurrentItem(selected_item)
            self._select(selected_item)
            self.message("")

        self.run(self.api.list_services, loaded)

    def _select(self, current: QListWidgetItem | None, _previous=None) -> None:
        service = current.data(Qt.ItemDataRole.UserRole) if current else {}
        self.name.setText(service.get("name", ""))
        self.kind.setText(service.get("service_type", ""))
        self.price.setText(str(service.get("base_price", "0.00")))
        self.area_price.setText(str(service.get("price_per_sq_cm", "0.0000")))
        self.equipment.setText(service.get("required_equipment_type", ""))
        self.materials.setPlainText("\n".join(service.get("allowed_materials", [])))
        options = service.get("allowed_options", {})
        if isinstance(options, list):
            options = {
                item.get("name", "") if isinstance(item, dict) else item: item.get("price", 0)
                if isinstance(item, dict)
                else 0
                for item in options
            }
        self.options.setPlainText("\n".join(f"{key} = {value}" for key, value in options.items()))
        self.active.setChecked(service.get("is_active", True))

    def _new(self) -> None:
        self.services.setCurrentItem(None)
        self._select(None)
        self.name.setFocus()

    def _save(self) -> None:
        options = {}
        for line in self.options.toPlainText().splitlines():
            if not line.strip():
                continue
            name, separator, amount = line.rpartition("=")
            label = name.strip()
            try:
                amount = Decimal(amount.strip().replace(",", "."))
                if (
                    not separator
                    or not label
                    or label in options
                    or not amount.is_finite()
                    or amount < 0
                ):
                    raise ValueError
            except (InvalidOperation, ValueError):
                self.message(
                    "Для каждой опции укажите уникальное название и цену: «Рамка = 75».", error=True
                )
                return
            options[label] = str(amount)
        payload = {
            "name": self.name.text().strip(),
            "service_type": self.kind.text().strip(),
            "base_price": self.price.text().strip().replace(",", "."),
            "price_per_sq_cm": self.area_price.text().strip().replace(",", "."),
            "required_equipment_type": self.equipment.text().strip(),
            "allowed_materials": [
                line.strip() for line in self.materials.toPlainText().splitlines() if line.strip()
            ],
            "allowed_options": options,
            "is_active": self.active.isChecked(),
        }
        current = self.services.currentItem()
        selected = current.data(Qt.ItemDataRole.UserRole)["id"] if current else None

        def save(confirmed: bool = False) -> None:
            self.run(
                lambda: (
                    self.api.update_service(selected, payload | {"confirm_reassign": confirmed})
                    if selected
                    else self.api.create_service(payload)
                ),
                lambda service: self.refresh(service["id"]),
                lambda error: (
                    self.error(error)
                    if confirmed
                    else self.confirm_catalog_impact(error, lambda: save(True))
                ),
            )

        save()

    def _buttons(self, busy: bool) -> None:
        for widget in (self.services, self.new_button, self.refresh_button, self.save_button):
            widget.setEnabled(not busy)
