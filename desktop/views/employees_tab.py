"""Administrator-only employee account administration."""

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from desktop.api_client.rest_client import ApiError, RestApiClient
from desktop.views.choices import ChoiceBox
from desktop.views.common import ActionRunner, WorkspacePage, plain_label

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
        self.password.setPlaceholderText("От 8 до 128 символов")
        self.role = ChoiceBox()
        for value, label in ROLE_LABELS.items():
            self.role.addItem(label, value)
        self.salon = ChoiceBox()
        self.blocked = QCheckBox("Вход заблокирован")
        self.refresh_button = QPushButton("Обновить список")
        self.new_button = QPushButton("Новый сотрудник")
        self.save_button = QPushButton("Сохранить сотрудника")
        actions = QHBoxLayout()
        actions.addWidget(self.refresh_button)
        actions.addWidget(self.new_button)
        self.layout.addLayout(actions)
        self.layout.addWidget(self.accounts, 1)
        form_widget = QWidget()
        form_widget.setMaximumWidth(640)
        form = QFormLayout(form_widget)
        form.setContentsMargins(0, 0, 0, 0)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self._field_errors = {}
        for key, label, widget in (
            ("name", "Имя", self.name),
            ("email", "Электронная почта", self.email),
            ("phone", "Телефон", self.phone),
            ("password", "Пароль", self.password),
            ("role", "Роль", self.role),
            ("salon_id", "Салон", self.salon),
        ):
            caption = QLabel(label)
            caption.setBuddy(widget)
            field = QVBoxLayout()
            field.setSpacing(2)
            field.addWidget(widget)
            error = plain_label(wrap=True)
            error.setObjectName(f"employeeError_{key}")
            error.setAccessibleName(f"Ошибка поля «{label}»")
            error.setStyleSheet("color: #a52b23;")
            error.hide()
            field.addWidget(error)
            self._field_errors[key] = (widget, error)
            form.addRow(caption, field)
        form.addRow("Доступ", self.blocked)
        self.layout.addWidget(form_widget)
        self.layout.addWidget(self.save_button)
        self.layout.addWidget(self.feedback)

        self.accounts.currentItemChanged.connect(self._select)
        self.role.currentIndexChanged.connect(self._role_changed)
        self.refresh_button.clicked.connect(lambda: self.refresh())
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

        self.run(lambda: (self.api.list_users(), self.api.list_salons()), loaded)

    def _role_changed(self, _index: int = 0) -> None:
        self.salon.setEnabled(self.role.currentData() == "MANAGER")

    def _buttons(self, busy: bool) -> None:
        for widget in (self.accounts, self.refresh_button, self.new_button, self.save_button):
            widget.setEnabled(not busy)

    def _new_employee(self) -> None:
        with QSignalBlocker(self.accounts):
            self.accounts.setCurrentRow(-1)
            self.accounts.clearSelection()
        self._select(None)
        self.name.setFocus()

    def _select(self, current: QListWidgetItem | None, _previous=None) -> None:
        self._clear_errors()
        self.message("")
        employee = current.data(Qt.ItemDataRole.UserRole) if current else {}
        self.name.setText(employee.get("name", ""))
        self.email.setText(employee.get("email", ""))
        self.phone.setText(employee.get("phone") or "")
        self.password.clear()
        self.password.setPlaceholderText(
            "Оставьте пустым, чтобы не менять пароль" if current else "От 8 до 128 символов"
        )
        self.role.setCurrentIndex(self.role.findData(employee.get("role", "MANAGER")))
        self.salon.setCurrentIndex(max(0, self.salon.findData(employee.get("salon_id"))))
        self.blocked.setChecked(employee.get("is_blocked", False))
        self._role_changed()

    def _clear_errors(self) -> None:
        for widget, label in self._field_errors.values():
            widget.setAccessibleDescription("")
            label.clear()
            label.hide()

    def _save_failed(self, error: Exception) -> None:
        if not isinstance(error, ApiError) or not isinstance(error.details, dict):
            self.error(error)
            return
        first_invalid = None
        for key, (widget, label) in self._field_errors.items():
            messages = error.details.get(key)
            if not messages:
                continue
            text = "\n".join(map(str, messages)) if isinstance(messages, list) else str(messages)
            widget.setAccessibleDescription(text)
            label.setText(text)
            label.show()
            if first_invalid is None:
                first_invalid = widget
        if first_invalid is None:
            self.error(error)
        else:
            self.message("Проверьте отмеченные поля.", error=True)
            first_invalid.setFocus()

    def _save(self) -> None:
        self._clear_errors()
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
        password = self.password.text()
        if password or employee is None:
            payload["password"] = password
        self.run(
            lambda: (
                self.api.update_user(employee["id"], payload)
                if employee
                else self.api.create_user(payload)
            ),
            lambda result: self.refresh(result["id"]),
            self._save_failed,
        )
