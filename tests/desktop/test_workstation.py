"""Cross-layer verification of the workstation against the running backend."""

from pathlib import Path
from threading import get_ident

import pytest
from apps.core.models import Order, PhotoFile, Service, User
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QLabel, QMessageBox, QStyle, QStyleOptionButton

from desktop.api_client.rest_client import ApiError, RestApiClient
from desktop.hardware.dto import PrintResult
from desktop.main import STYLE, _run_sessions
from desktop.presenters.order_queue_presenter import OrderQueuePresenter
from desktop.views.common import ActionRunner
from desktop.views.login_dialog import LoginDialog
from desktop.views.main_window import MainWindow
from tests.support import PASSWORD

pytestmark = [pytest.mark.desktop, pytest.mark.django_db(transaction=True)]


def _window(qtbot, api, tmp_path):
    runner = ActionRunner()
    window = MainWindow(api, runner, tmp_path / "workstation")
    qtbot.addWidget(window)
    window.show()
    qtbot.waitUntil(lambda: not runner.busy, timeout=8000)
    return window, runner


def _client(live_server, user):
    api = RestApiClient(f"{live_server.url}/api/v1")
    api.login(user.email, PASSWORD)
    return api


def _assert_tab_labels_fit(window):
    window.resize(window.minimumSize())
    tab_bar = window.tabs.tabBar()
    assert not tab_bar.drawBase()
    assert tab_bar.elideMode() == Qt.TextElideMode.ElideNone
    assert all(
        tab_bar.tabRect(index).width() > tab_bar.fontMetrics().horizontalAdvance(tab_bar.tabText(index))
        for index in range(tab_bar.count())
    )


def test_staff_login_nonblocking_queue_and_restricted_client(
    qtbot, live_server, scenario, tmp_path
):
    api = RestApiClient(f"{live_server.url}/api/v1")
    runner = ActionRunner()
    login = LoginDialog(api, runner)
    qtbot.addWidget(login)
    login.show()
    login.login_field.setText(scenario.owner.email)
    login.password.setText(PASSWORD)
    qtbot.mouseClick(login.login_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: "только сотрудникам" in login.feedback.text(), timeout=8000)
    assert api.token == ""

    login.login_field.setText(scenario.manager_a.phone)
    login.password.setText(PASSWORD)
    qtbot.mouseClick(login.login_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: bool(api.token), timeout=8000)
    qtbot.waitUntil(lambda: not runner.busy, timeout=8000)
    assert api.user["salon_id"] == str(scenario.a.pk)

    window, runner = _window(qtbot, api, tmp_path)
    tabs = [window.tabs.tabText(i) for i in range(window.tabs.count())]
    assert tabs == ["Очередь заказов", "Фото на документы", "Мой салон"]
    _assert_tab_labels_fit(window)
    assert window.queue.timer.interval() == 5000
    assert not window.queue.reassign_button.isVisible()
    # The operation is deliberately simple but must run on a background native thread.
    main_thread = get_ident()
    seen = []
    assert runner.submit(get_ident, seen.append, pytest.fail)
    qtbot.waitUntil(lambda: bool(seen), timeout=3000)
    assert len(seen) == 1 and seen[0] != main_thread


def test_logout_clears_session_and_loads_the_next_role(qapp, qtbot, live_server, scenario, monkeypatch):
    api = RestApiClient(f"{live_server.url}/api/v1")
    employees = iter((scenario.admin, scenario.manager_a))
    titles = []

    def sign_in(dialog):
        assert not api.token and not api.user
        assert not dialog.login_field.text() and not dialog.password.text()
        api.login(next(employees).email, PASSWORD)
        return QDialog.DialogCode.Accepted

    def use_workstation():
        window, = (
            widget for widget in qapp.topLevelWidgets()
            if isinstance(widget, MainWindow) and widget.isVisible()
        )
        qtbot.waitUntil(window.logout_button.isEnabled)
        titles.append(window.windowTitle())
        if window.employees is not None:
            qtbot.mouseClick(window.logout_button, Qt.MouseButton.LeftButton)
        else:
            assert window.documents is not None
            window.close()
        return 0

    monkeypatch.setattr(LoginDialog, "exec", sign_in)
    monkeypatch.setattr(qapp, "exec", use_workstation)

    assert _run_sessions(qapp, api) == 0
    assert titles == ["YouPhoto · Администратор", "YouPhoto · Менеджер"]
    assert not api.token and not api.user


def test_new_employee_reports_input_errors_and_accepts_a_valid_password(
    qtbot, live_server, scenario, tmp_path,
):
    window, runner = _window(qtbot, _client(live_server, scenario.admin), tmp_path)
    employees = window.employees
    window.tabs.setCurrentWidget(employees)
    qtbot.waitUntil(lambda: not runner.busy)
    employees.accounts.setCurrentRow(0)
    assert employees.name.text()

    qtbot.mouseClick(employees.new_button, Qt.MouseButton.LeftButton)
    assert employees.accounts.currentItem() is None
    assert not employees.name.text() and not employees.email.text() and not employees.password.text()
    password_error = employees.findChild(QLabel, "employeeError_password")
    email_error = employees.findChild(QLabel, "employeeError_email")
    employees.name.setText("Новый менеджер")
    employees.email.setText("invalid-email")
    employees.phone.setText("+79990000007")
    employees.salon.setCurrentIndex(employees.salon.findData(str(scenario.a.pk)))
    employees.password.setText("short12")

    qtbot.mouseClick(employees.save_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: password_error.isVisible() and email_error.isVisible())
    assert "не менее 8 символов" in password_error.text()

    email = "new-workstation-employee@example.test"
    employees.email.setText(email)
    password = "A" * 128
    employees.password.setText(password + "A")
    qtbot.mouseClick(employees.save_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: "не более 128 символов" in password_error.text())
    assert email_error.isHidden()
    assert not User.objects.filter(email=email).exists()

    employees.password.setText(password)
    qtbot.mouseClick(employees.save_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not runner.busy and employees.accounts.currentItem() is not None)
    assert User.objects.get(email=email).check_password(password)
    assert password_error.isHidden()


def test_load_failure_is_shown_and_refresh_recovers(qtbot, tmp_path):
    class FlakyApi:
        def __init__(self) -> None:
            self.user = {"role": "MANAGER", "name": "Проверка", "salon_id": "a"}
            self.should_fail = True

        def list_orders(self, _filters):
            if self.should_fail:
                raise ApiError("NETWORK_ERROR", "Сервер недоступен. Повторите.")
            return []

    api = FlakyApi()
    window, runner = _window(qtbot, api, tmp_path)
    assert "Сервер недоступен" in window.queue.feedback.text()
    api.should_fail = False
    qtbot.mouseClick(window.queue.refresh_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not runner.busy, timeout=8000)
    assert "заказов нет" in window.queue.feedback.text()


def test_queue_hides_pickup_code_and_requires_accessible_photos(qtbot, tmp_path):
    class Api:
        def __init__(self) -> None:
            self.user = {"role": "MANAGER", "name": "Проверка", "salon_id": "pickup"}

        def list_orders(self, _filters):
            return []

    window, _ = _window(qtbot, Api(), tmp_path)
    order = {
        "id": "1",
        "order_number": "YP-1",
        "status": "PRINTING",
        "status_label": "В печати",
        "assigned_salon_id": "production",
        "pickup_salon_id": "pickup",
        "pickup_code": "123456",
        "total_price": "100.00",
        "items": [],
        "photos": [],
        "allowed_statuses": [],
    }
    queue = window.queue
    queue._show_order(order)
    assert "123456" not in queue.detail.text()
    assert queue.paid.isVisible() and not queue.paid.isEnabled()
    assert not queue.download_button.isEnabled() and not queue.print_button.isEnabled()

    queue._show_order({**order, "assigned_salon_id": "pickup"})
    assert not queue.print_button.isEnabled()
    queue._show_order({
        **order,
        "assigned_salon_id": "pickup",
        "photos": [{"download_url": "/photo"}],
    })
    assert queue.download_button.isEnabled() and queue.print_button.isEnabled()


def test_online_order_queue_authorizes_source_downloads_and_prints_original(
    live_server, scenario, online_order, local_storage, tmp_path,
):
    flow = online_order(width_cm=21, height_cm=30, quantity=3)
    order_id = str(flow.order.pk)
    allowed = _client(live_server, scenario.manager_a)
    denied = _client(live_server, scenario.manager_b)
    assert [row["id"] for row in allowed.list_orders({"q": flow.order.order_number})] == [order_id]
    assert denied.list_orders({"q": flow.order.order_number}) == []
    with pytest.raises(ApiError) as error:
        denied.get_order(order_id)
    assert error.value.status == 403
    expected = local_storage.get_file_bytes(PhotoFile.objects.get(pk=flow.photo["id"]).file_key)
    captured = []

    class Printer:
        def send_to_print(self, job):
            assert Path(job.file_path).read_bytes() == expected
            captured.append(job)
            return PrintResult(True, spooler_job_id=35)

    presenter = OrderQueuePresenter(allowed, Printer())
    first = presenter.download_order_photos(order_id, str(tmp_path))
    repeated = presenter.download_order_photos(order_id, str(tmp_path))
    assert first[0].read_bytes() == repeated[0].read_bytes() == expected
    assert first[0] != repeated[0]
    assert allowed.update_order_status(order_id, "IN_PROGRESS")["status"] == "IN_PROGRESS"
    assert allowed.update_order_status(order_id, "PRINTING")["status"] == "PRINTING"
    assert presenter.print_order(order_id, "Принтер") == [35]
    job = captured[0]
    assert (job.width_cm, job.height_cm, job.copies) == (21, 30, 3)
    assert not Path(job.file_path).exists()


def test_admin_reassigns_and_confirms_catalog_rerouting(
    qtbot,
    live_server,
    scenario,
    online_order,
    tmp_path,
    monkeypatch,
):
    flow = online_order()
    api = _client(live_server, scenario.admin)
    window, runner = _window(qtbot, api, tmp_path)
    assert window.documents is None
    assert window.employees is not None
    _assert_tab_labels_fit(window)
    order_id = flow.order.pk
    window.queue.table.selectRow(0)
    qtbot.waitUntil(lambda: window.queue.reassign_button.isEnabled(), timeout=8000)
    monkeypatch.setattr(
        "desktop.views.order_queue_tab.choose_item",
        lambda *args: next(label for label in args[3] if scenario.b.name in label),
    )
    qtbot.mouseClick(window.queue.reassign_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not runner.busy, timeout=8000)
    assert Order.objects.get(pk=order_id).assigned_salon_id == scenario.b.pk

    window.tabs.setCurrentWidget(window.catalog)
    qtbot.waitUntil(lambda: window.catalog.salon.findData(str(scenario.b.pk)) >= 0, timeout=8000)
    qtbot.waitUntil(lambda: not runner.busy, timeout=8000)
    window.catalog.salon.setCurrentIndex(window.catalog.salon.findData(str(scenario.b.pk)))
    qtbot.waitUntil(
        lambda: not runner.busy and window.catalog._catalog_id == str(scenario.b.pk),
        timeout=8000,
    )
    window.catalog.equipment.item(0, 4).setCheckState(Qt.CheckState.Unchecked)
    prompts = []

    def confirm(*_args):
        prompts.append(True)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", confirm)
    qtbot.mouseClick(window.catalog.save_catalog, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: bool(prompts) and not runner.busy, timeout=8000)
    assert prompts == [True]
    assert Order.objects.get(pk=order_id).assigned_salon_id == scenario.a.pk


def test_walk_in_ui_cancel_offline_printer_retry_and_handover(
    qtbot,
    live_server,
    scenario,
    tmp_path,
    monkeypatch,
):
    monkeypatch.setenv("YOUPHOTO_HARDWARE_MOCK", "true")
    service = Service.objects.create(
        name="Фото на документы",
        service_type="document_photo",
        base_price="100.00",
    )
    service.salons.add(scenario.a)
    cropped = tmp_path / "portrait.jpg"
    with Image.new("RGB", (900, 1200), "#376c3d") as source:
        source.save(cropped)
    api = _client(live_server, scenario.manager_a)
    window, runner = _window(qtbot, api, tmp_path)
    window.setStyleSheet(STYLE)
    window.resize(window.minimumSize())
    window.printer.mock_online = False
    tab = window.documents
    window.tabs.setCurrentWidget(tab)
    qtbot.waitUntil(lambda: tab.printers.count() == 1 and not runner.busy, timeout=8000)
    assert not tab.paid.visibleRegion().isEmpty() and not tab.paid.isEnabled()
    tab._import(str(cropped))
    qtbot.waitUntil(lambda: tab.presenter.photo is not None and not runner.busy, timeout=8000)
    imported = Path(tab.presenter.photo.local_file_path)
    qtbot.mouseClick(tab.reset_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: tab.presenter.photo is None and not runner.busy, timeout=8000)
    assert not Order.objects.exists() and not imported.exists() and cropped.exists()

    tab._import(str(cropped))
    qtbot.waitUntil(lambda: tab.quote_button.isEnabled(), timeout=8000)
    qtbot.mouseClick(tab.quote_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: tab.confirm_button.isEnabled(), timeout=8000)
    assert tab.price.text() == "100.00 ₽"
    qtbot.mouseClick(tab.confirm_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: "Принтер не готов" in tab.feedback.text(), timeout=8000)
    order = Order.objects.get()
    assert order.status == "PRINTING" and order.client_id is None
    assert order.assigned_salon_id == order.pickup_salon_id == scenario.a.pk
    assert "Код выдачи" not in tab.order_summary.text()
    window.printer.mock_online = True
    qtbot.mouseClick(tab.retry_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: "отправлено" in tab.feedback.text(), timeout=8000)
    assert Order.objects.count() == 1
    qtbot.mouseClick(tab.printed_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: tab.paid.isEnabled(), timeout=8000)
    assert f"Код выдачи: {order.pickup_code}" in tab.order_summary.text()
    assert not tab.complete_button.isEnabled()
    payment_option = QStyleOptionButton()
    tab.paid.initStyleOption(payment_option)
    indicator = tab.paid.style().subElementRect(
        QStyle.SubElement.SE_CheckBoxIndicator, payment_option, tab.paid
    )
    qtbot.mouseClick(tab.paid, Qt.MouseButton.LeftButton, pos=indicator.center())
    assert tab.paid.isChecked() and tab.complete_button.isEnabled()
    qtbot.mouseClick(tab.complete_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: "Заказ выдан" in tab.feedback.text(), timeout=8000)
    order.refresh_from_db()
    assert order.status == "COMPLETED" and order.completed_at
    assert "Код выдачи" not in tab.order_summary.text()
