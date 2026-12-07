"""Workstation sign-in dialog."""

from PySide6.QtWidgets import QDialog, QFormLayout, QLineEdit, QPushButton, QVBoxLayout

from desktop.api_client.rest_client import ApiError, RestApiClient
from desktop.views.common import ActionRunner, plain_label


class LoginDialog(QDialog):
    """Authenticate an employee without making the dialog unresponsive."""

    def __init__(self, api: RestApiClient, runner: ActionRunner) -> None:
        super().__init__()
        self.api = api
        self.runner = runner
        self.setWindowTitle("YouPhoto · Вход сотрудника")
        self.setMinimumWidth(460)
        self.login_field = QLineEdit()
        self.login_field.setObjectName("employeeLogin")
        self.password = QLineEdit()
        self.password.setObjectName("employeePassword")
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.login_button = QPushButton("Войти")
        self.login_button.setObjectName("loginButton")
        self.login_button.setDefault(True)
        self.feedback = plain_label(wrap=True)
        self.feedback.setAccessibleName("Результат входа")
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.addRow("&Телефон или почта", self.login_field)
        form.addRow("&Пароль", self.password)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.feedback)
        layout.addWidget(self.login_button)
        self.login_button.clicked.connect(self.sign_in)

    def sign_in(self) -> None:
        """Submit credentials and accept the dialog only for an employee."""
        login = self.login_field.text().strip()
        password = self.password.text()
        if not login or not password:
            self.feedback.setText("Укажите телефон или почту и пароль.")
            return
        if self.runner.submit(
            lambda: self.api.login(login, password),
            self._signed_in,
            self._sign_in_failed,
        ):
            self.login_button.setEnabled(False)
            self.feedback.setText("Проверяем данные…")

    def _signed_in(self, _user: dict) -> None:
        self.password.clear()
        self.accept()

    def _sign_in_failed(self, error: Exception) -> None:
        self.login_button.setEnabled(True)
        self.feedback.setText(str(error) if isinstance(error, ApiError) else "Не удалось войти.")
        self.password.setFocus()
