"""Administrator-only employee account administration."""

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
)

from desktop.api_client.rest_client import RestApiClient
from desktop.views.choices import ChoiceBox
from desktop.views.common import ActionRunner, WorkspacePage

ROLE_LABELS = {"MANAGER": "Менеджер", "ADMIN": "Администратор"}


class EmployeesTab(WorkspacePage):
    """Create, edit, and block employees with administrator credentials."""

    def __init__(self, runner: ActionRunner, api: RestApiClient) -> None:
        super().__init__(runner)
        self.api = api
        self.accounts = QListWidget()
        self.accounts.setObjectName("employeeAccounts")
        self.accounts.setAccessibleName("Учётные записи сотрудников")
        self.name = QLineEdit()
        self.email = QLineEdit()
        self.phone = QLineEdit()
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("Оставьте пустым, чтобы не менять пароль")
        self.role = ChoiceBox()
        for value, label in ROLE_LABELS.items():
            self.role.addItem(label, value)
        self.salon = ChoiceBox()
        self.blocked = QCheckBox("Вход заблокирован")
        self.refresh_button = QPushButton("Обновить список")
        self.new_button = QPushButton("Новый сотрудник")
        self.save_button = QPushButton("Сохранить сотрудника")
        actions = QHBoxLayout()
        for button in (self.refresh_button, self.new_button):
            actions.addWidget(button)
        self.layout.addLayout(actions)
        self.layout.addWidget(self.accounts, 1)
        form = QFormLayout()
        for label, widget in (
            ("Имя", self.name),
            ("Электронная почта", self.email),
            ("Телефон", self.phone),
            ("Пароль", self.password),
            ("Роль", self.role),
            ("Салон", self.salon),
            ("Доступ", self.blocked),
        ):
            form.addRow(label, widget)
        self.layout.addLayout(form)
        self.layout.addWidget(self.save_button)
        self.layout.addWidget(self.feedback)

        self.accounts.currentItemChanged.connect(self._select)
        self.role.currentIndexChanged.connect(self._role_changed)
        self.refresh_button.clicked.connect(self.refresh)
        self.new_button.clicked.connect(self._new_employee)
        self.save_button.clicked.connect(self._save)
        self.runner.busy_changed.connect(self._buttons)

    def refresh(self, employee_id: str | None = None) -> None:
        """Reload employees and their available salons."""
        selected = self.accounts.currentItem()
        if employee_id is None and selected:
            employee_id = selected.data(Qt.ItemDataRole.UserRole)["id"]

        def loaded(result) -> None:
            employees, salons = result
            self.salon.clear()
            self.salon.addItem("Не выбран", None)
            for salon in salons:
                self.salon.addItem(salon["name"], salon["id"])
            selected_item = None
            with QSignalBlocker(self.accounts):
                self.accounts.clear()
                for employee in employees:
                    if employee["role"] not in ROLE_LABELS:
                        continue
                    suffix = " (заблокирован)" if employee["is_blocked"] else ""
                    item = QListWidgetItem(
                        f"{employee['name']} — {ROLE_LABELS[employee['role']]}{suffix}"
                    )
                    item.setData(Qt.ItemDataRole.UserRole, employee)
                    self.accounts.addItem(item)
                    if employee["id"] == employee_id:
                        selected_item = item
                self.accounts.setCurrentItem(selected_item)
            self._select(selected_item)
            self.message("")

        self.run(lambda: (self.api.list_users(), self.api.list_salons()), loaded)

    def _role_changed(self, _index: int = 0) -> None:
        self.salon.setEnabled(self.role.currentData() == "MANAGER")

    def _buttons(self, busy: bool) -> None:
        self.accounts.setEnabled(not busy)
        self.new_button.setEnabled(not busy)
        self.refresh_button.setEnabled(not busy)
        self.save_button.setEnabled(not busy)

    def _new_employee(self) -> None:
        self.accounts.setCurrentItem(None)
        self._select(None)
        self.name.setFocus()

    def _select(self, current: QListWidgetItem | None, _previous=None) -> None:
        employee = current.data(Qt.ItemDataRole.UserRole) if current else {}
        self.name.setText(employee.get("name", ""))
        self.email.setText(employee.get("email", ""))
        self.phone.setText(employee.get("phone") or "")
        self.password.clear()
        self.role.setCurrentIndex(self.role.findData(employee.get("role", "MANAGER")))
        self.salon.setCurrentIndex(max(0, self.salon.findData(employee.get("salon_id"))))
        self.blocked.setChecked(employee.get("is_blocked", False))
        self._role_changed()

    def _save(self) -> None:
        current = self.accounts.currentItem()
        employee = current.data(Qt.ItemDataRole.UserRole) if current else None
        role = self.role.currentData()
        payload = {
            "name": self.name.text().strip(),
            "email": self.email.text().strip(),
            "phone": self.phone.text().strip(),
            "role": role,
            "salon_id": self.salon.currentData() if role == "MANAGER" else None,
            "is_blocked": self.blocked.isChecked(),
        }
        if role == "MANAGER" and not payload["salon_id"]:
            self.message("Для менеджера выберите салон.", error=True)
            return
        if password := self.password.text():
            payload["password"] = password
        elif employee is None:
            self.message("Укажите пароль для нового сотрудника.", error=True)
            return
        self.run(
            lambda: (
                self.api.update_user(employee["id"], payload)
                if employee
                else self.api.create_user(payload)
            ),
            lambda result: self.refresh(result["id"]),
        )
