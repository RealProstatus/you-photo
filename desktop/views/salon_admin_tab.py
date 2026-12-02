"""Staff-facing salon, assignment, and equipment catalog controls."""

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
)

from desktop.api_client.rest_client import RestApiClient
from desktop.views.choices import ChoiceBox
from desktop.views.common import ActionRunner, WorkspacePage, plain_label


class SalonAdminTab(WorkspacePage):
    """Allow managers to maintain their own catalog and admins to manage salons."""

    def __init__(
        self,
        runner: ActionRunner,
        api: RestApiClient,
        *,
        role: str,
        salon_id: str | None,
    ) -> None:
        super().__init__(runner)
        self.api = api
        self.role = role
        self.salon_id = str(salon_id or "")
        self._catalog_id = ""
        self.salon = ChoiceBox()
        self.salon.setAccessibleName("Выбранный салон")
        self.refresh_button = QPushButton("Обновить справочник")
        self.new_salon = QPushButton("Новый салон")
        self.remove_salon = QPushButton("Удалить салон")
        self.salon_name = QLineEdit()
        self.address = QLineEdit()
        self.delivery = QLineEdit("0.00")
        self.active = QCheckBox("Принимает заказы и выдаёт в салоне")
        self.salon_save = QPushButton("Сохранить салон")
        self.services = QListWidget()
        self.services.setObjectName("salonServices")
        self.services.setAccessibleName("Услуги выбранного салона")
        self.services.setMaximumHeight(120)
        self.equipment = QTableWidget(0, 5)
        self.equipment.setObjectName("salonEquipment")
        self.equipment.setHorizontalHeaderLabels(
            [
                "Оборудование",
                "Тип",
                "Макс. ширина, см",
                "Макс. высота, см",
                "Исправно",
            ]
        )
        self.equipment.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.add_equipment = QPushButton("Добавить оборудование")
        self.remove_equipment = QPushButton("Убрать выбранное")
        self.save_catalog = QPushButton("Сохранить услуги и оборудование")

        header = QHBoxLayout()
        for widget in (self.salon, self.refresh_button, self.new_salon, self.remove_salon):
            header.addWidget(widget)
        self.layout.addLayout(header)
        salon_details = QFormLayout()
        salon_details.addRow("Название", self.salon_name)
        salon_details.addRow("Адрес", self.address)
        salon_details.addRow("Стоимость доставки, ₽", self.delivery)
        salon_details.addRow("", self.active)
        salon_details.addRow("", self.salon_save)
        if role == "ADMIN":
            self.layout.addLayout(salon_details)
        else:
            for widget in (
                self.new_salon,
                self.remove_salon,
                self.salon_name,
                self.address,
                self.delivery,
                self.active,
                self.salon_save,
            ):
                widget.hide()
        self.layout.addWidget(plain_label("Услуги салона"))
        self.layout.addWidget(self.services)
        self.layout.addWidget(plain_label("Оборудование салона"))
        self.layout.addWidget(self.equipment, 1)
        changes = QHBoxLayout()
        for widget in (self.add_equipment, self.remove_equipment, self.save_catalog):
            changes.addWidget(widget)
        self.layout.addLayout(changes)
        self.layout.addWidget(self.feedback)

        self.salon.currentIndexChanged.connect(self._selection_changed)
        self.refresh_button.clicked.connect(self.refresh)
        self.new_salon.clicked.connect(self._new_salon)
        self.remove_salon.clicked.connect(self._remove_salon)
        self.salon_save.clicked.connect(self._save_salon)
        self.add_equipment.clicked.connect(lambda: self._add_equipment({}))
        self.remove_equipment.clicked.connect(self._remove_equipment)
        self.save_catalog.clicked.connect(self._save_catalog)
        self.runner.busy_changed.connect(self._buttons)
        self._buttons()

    def refresh(self, selected: str | None = None) -> None:
        """Refresh the list of assignable salons and current catalog."""
        selected = selected or self.salon.currentData() or self.salon_id

        def loaded(salons) -> None:
            with QSignalBlocker(self.salon):
                self.salon.clear()
                for salon in salons:
                    suffix = "" if salon["is_active"] else " (скрыт)"
                    self.salon.addItem(salon["name"] + suffix, salon["id"])
                index = self.salon.findData(selected)
                if index >= 0:
                    self.salon.setCurrentIndex(index)
            self._selection_changed()

        def get_salons() -> list[dict]:
            return [
                salon
                for salon in self.api.list_salons()
                if self.role == "ADMIN" or salon["id"] == self.salon_id
            ]

        self.run(get_salons, loaded)

    def _selection_changed(self) -> None:
        salon_id = self.salon.currentData()
        if salon_id:
            self.run(
                lambda: (self.api.get_catalog(salon_id), self.api.list_services()),
                lambda result: self._render(salon_id, *result),
            )
        else:
            self._new_salon()

    def _render(self, salon_id: str, catalog: dict, services: list[dict]) -> None:
        self._catalog_id = salon_id
        self._salon_fields(catalog)
        self.services.clear()
        selected = {str(service) for service in catalog["service_ids"]}
        for service in services:
            item = QListWidgetItem(service["name"], self.services)
            item.setData(Qt.ItemDataRole.UserRole, service["id"])
            item.setCheckState(
                Qt.CheckState.Checked if service["id"] in selected else Qt.CheckState.Unchecked
            )
        self.equipment.setRowCount(0)
        for record in catalog["equipment"]:
            self._add_equipment(record)
        self.message("")
        self._buttons()

    def _salon_fields(self, salon: dict) -> None:
        self.salon_name.setText(salon.get("name", ""))
        self.address.setText(salon.get("address", ""))
        self.delivery.setText(str(salon.get("delivery_cost", "0.00")))
        self.active.setChecked(salon.get("is_active", True))

    def _new_salon(self) -> None:
        with QSignalBlocker(self.salon):
            self.salon.setCurrentIndex(-1)
        self._catalog_id = ""
        self._salon_fields({})
        self.services.clear()
        self.equipment.setRowCount(0)
        self.message(
            "Укажите название, адрес и стоимость доставки."
            if self.role == "ADMIN"
            else "Для вашей учётной записи нет доступного салона.",
        )
        self._buttons()

    def _save_salon(self) -> None:
        payload = {
            "name": self.salon_name.text().strip(),
            "address": self.address.text().strip(),
            "is_active": self.active.isChecked(),
            "delivery_cost": self.delivery.text().strip().replace(",", "."),
        }
        salon_id = self._catalog_id

        def save(confirmed: bool = False) -> None:
            self.run(
                lambda: (
                    self.api.update_salon(salon_id, payload | {"confirm_reassign": confirmed})
                    if salon_id
                    else self.api.create_salon(payload)
                ),
                lambda salon: self.refresh(salon["id"]),
                lambda error: (
                    self.error(error)
                    if confirmed
                    else self.confirm_catalog_impact(error, lambda: save(True))
                ),
            )

        save()

    def _remove_salon(self) -> None:
        salon_id = self._catalog_id
        accepted = QMessageBox.question(
            self,
            "Удаление салона",
            "Удалить выбранный салон? Салон с заказами удалить нельзя.",
        )
        if accepted == QMessageBox.StandardButton.Yes:
            self.run(lambda: self.api.delete_salon(salon_id), lambda _: self.refresh())

    def _add_equipment(self, record: dict) -> None:
        row = self.equipment.rowCount()
        self.equipment.insertRow(row)
        for column, key in enumerate(("name", "equipment_type", "max_width_cm", "max_height_cm")):
            item = QTableWidgetItem(str(record.get(key, "")))
            if column == 0:
                item.setData(Qt.ItemDataRole.UserRole, record.get("id"))
            self.equipment.setItem(row, column, item)
        status = QTableWidgetItem()
        status.setFlags(status.flags() & ~Qt.ItemFlag.ItemIsEditable)
        status.setCheckState(
            Qt.CheckState.Checked if record.get("is_operational", True) else Qt.CheckState.Unchecked
        )
        self.equipment.setItem(row, 4, status)

    def _remove_equipment(self) -> None:
        if self.equipment.currentRow() >= 0:
            self.equipment.removeRow(self.equipment.currentRow())

    def _save_catalog(self) -> None:
        equipment = []
        for row in range(self.equipment.rowCount()):
            record = {
                key: self.equipment.item(row, column).text().strip()
                for column, key in enumerate(
                    ("name", "equipment_type", "max_width_cm", "max_height_cm")
                )
            }
            if not all(record.values()):
                self.message("Для оборудования заполните название, тип и оба размера.", error=True)
                return
            record["max_width_cm"] = record["max_width_cm"].replace(",", ".")
            record["max_height_cm"] = record["max_height_cm"].replace(",", ".")
            record["is_operational"] = (
                self.equipment.item(row, 4).checkState() == Qt.CheckState.Checked
            )
            if equipment_id := self.equipment.item(row, 0).data(Qt.ItemDataRole.UserRole):
                record["id"] = equipment_id
            equipment.append(record)
        ids = [
            item.data(Qt.ItemDataRole.UserRole)
            for row in range(self.services.count())
            if (item := self.services.item(row)).checkState() == Qt.CheckState.Checked
        ]
        salon_id = self._catalog_id
        payload = {"equipment": equipment, "service_ids": ids, "confirm_reassign": False}

        def saved(_result) -> None:
            self._selection_changed()

        def save(confirmed: bool = False) -> None:
            self.run(
                lambda: self.api.manage_salon_catalog(
                    salon_id, payload | {"confirm_reassign": confirmed}
                ),
                saved,
                lambda error: (
                    self.error(error)
                    if confirmed
                    else self.confirm_catalog_impact(error, lambda: save(True))
                ),
            )

        save()

    def _buttons(self, _busy: bool = False) -> None:
        enabled = not self.runner.busy
        self.salon.setEnabled(enabled)
        self.refresh_button.setEnabled(enabled)
        self.new_salon.setEnabled(enabled)
        self.salon_save.setEnabled(enabled)
        for widget in (
            self.remove_salon,
            self.add_equipment,
            self.remove_equipment,
            self.save_catalog,
        ):
            widget.setEnabled(enabled and bool(self._catalog_id))
