"""Order queue, production actions, and pickup for logged-in employees."""

from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
)

from desktop.presenters.order_queue_presenter import OrderQueuePresenter
from desktop.views.choices import ChoiceBox, choose_item
from desktop.views.common import ActionRunner, WorkspacePage, plain_label

STATUS_CHOICES = {
    "NEW": "Новый",
    "PENDING_ROUTING": "Ожидает распределения",
    "ASSIGNED_TO_SALON": "Передан в салон",
    "IN_PROGRESS": "В работе",
    "PRINTING": "В печати",
    "FINISHING": "Оформление",
    "NEEDS_CLARIFICATION": "Требует уточнения",
    "IN_TRANSIT": "Передается в салон выдачи",
    "READY_FOR_PICKUP": "Готов к выдаче",
    "COMPLETED": "Завершен",
}


class OrderQueueTab(WorkspacePage):
    """Role-aware controls for the order lifecycle and off-thread photo operations."""

    def __init__(
        self,
        runner: ActionRunner,
        presenter: OrderQueuePresenter,
        *,
        role: str,
        salon_id: str | None,
    ) -> None:
        super().__init__(runner)
        self.presenter = presenter
        self.role = role
        self.salon_id = str(salon_id or "")
        self._order: dict | None = None
        self._salons_loaded = False

        self.search = QLineEdit()
        self.search.setObjectName("orderSearch")
        self.search.setPlaceholderText("Номер заказа")
        self.search.setAccessibleName("Поиск по номеру заказа")
        self.status_filter = ChoiceBox()
        self.status_filter.setAccessibleName("Фильтр по статусу")
        self.status_filter.addItem("Все статусы", "")
        for value, label in STATUS_CHOICES.items():
            self.status_filter.addItem(label, value)
        self.salon_filter = ChoiceBox()
        self.salon_filter.setAccessibleName("Фильтр по салону")
        self.salon_filter.addItem("Все салоны", "")
        self.salon_filter.setVisible(role == "ADMIN")
        self.refresh_button = QPushButton("Обновить")
        filters = QHBoxLayout()
        for widget in (self.search, self.status_filter, self.salon_filter, self.refresh_button):
            filters.addWidget(widget)

        self.table = QTableWidget(0, 3)
        self.table.setObjectName("orderQueue")
        self.table.setHorizontalHeaderLabels(["Заказ", "Статус", "Стоимость"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.verticalHeader().hide()
        self.detail = plain_label("Выберите заказ в очереди.", wrap=True)
        self.detail.setObjectName("orderDetails")
        self.items = QTextEdit()
        self.items.setReadOnly(True)
        self.items.setAccessibleName("Позиции и история заказа")
        self.items.setMaximumHeight(160)

        self.transition = ChoiceBox()
        self.comment = QLineEdit()
        self.comment.setPlaceholderText("Причина брака или уточнения")
        self.status_button = QPushButton("Изменить статус")
        self.download_button = QPushButton("Скачать фотографии")
        self.print_button = QPushButton("Печать")
        self.reassign_button = QPushButton("Переназначить")
        self.reassign_button.setVisible(role == "ADMIN")
        self.code = QLineEdit()
        self.code.setMaxLength(12)
        self.paid = QCheckBox("Оплачено в салоне")
        self.paid.setObjectName("paidInSalon")
        self.pickup_button = QPushButton("Подтвердить выдачу")
        self.reminder_button = QPushButton("Напомнить о выдаче")

        card = QGroupBox("Карточка заказа")
        card_layout = QVBoxLayout(card)
        for widget in (self.detail, self.items):
            card_layout.addWidget(widget)
        status_layout = QFormLayout()
        status_layout.addRow("Новый статус", self.transition)
        status_layout.addRow("Комментарий", self.comment)
        card_layout.addLayout(status_layout)
        card_layout.addWidget(self.status_button)
        tools = QHBoxLayout()
        for widget in (self.download_button, self.print_button, self.reassign_button):
            tools.addWidget(widget)
        card_layout.addLayout(tools)
        pickup = QFormLayout()
        pickup.addRow("Код выдачи", self.code)
        pickup.addRow("", self.paid)
        card_layout.addLayout(pickup)
        card_layout.addWidget(self.pickup_button)
        card_layout.addWidget(self.reminder_button)
        card_layout.addStretch()

        content = QSplitter()
        content.addWidget(self.table)
        content.addWidget(card)
        content.setStretchFactor(0, 3)
        content.setStretchFactor(1, 2)
        self.layout.addLayout(filters)
        self.layout.addWidget(content, 1)
        self.layout.addWidget(self.feedback)

        self.refresh_button.clicked.connect(self.refresh)
        self.search.returnPressed.connect(self.refresh)
        self.status_filter.currentIndexChanged.connect(self.refresh)
        self.salon_filter.currentIndexChanged.connect(self.refresh)
        self.table.itemSelectionChanged.connect(self._select_order)
        self.status_button.clicked.connect(self._change_status)
        self.download_button.clicked.connect(self._download)
        self.print_button.clicked.connect(self._print)
        self.reassign_button.clicked.connect(self._reassign)
        self.pickup_button.clicked.connect(self._pickup)
        self.reminder_button.clicked.connect(self._remind)
        self.runner.busy_changed.connect(self._enable_actions)
        self.timer = QTimer(self)
        self.timer.setInterval(5000)
        self.timer.timeout.connect(self._poll)
        self.timer.start()
        self._enable_actions()

    def _poll(self) -> None:
        if self.isVisible():
            self.refresh()

    def _selected_id(self) -> str | None:
        item = self.table.item(self.table.currentRow(), 0)
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def refresh(self) -> None:
        """Find matching orders and refresh the currently selected card."""
        filters = {
            "q": self.search.text().strip(),
            "status": self.status_filter.currentData(),
            "salon_id": self.salon_filter.currentData(),
        }
        filters = {key: value for key, value in filters.items() if value}
        selected = self._selected_id()
        load_salons = self.role == "ADMIN" and not self._salons_loaded
        api = self.presenter.api

        def fetch() -> tuple[list[dict], list[dict] | None, dict | None]:
            orders = self.presenter.refresh_queue(filters)
            salons = api.list_salons() if load_salons else None
            detail = api.get_order(selected) if any(o["id"] == selected for o in orders) else None
            return orders, salons, detail

        def render(result) -> None:
            orders, salons, detail = result
            if salons is not None:
                self._salons_loaded = True
                with QSignalBlocker(self.salon_filter):
                    for salon in salons:
                        self.salon_filter.addItem(salon["name"], salon["id"])
            with QSignalBlocker(self.table):
                self.table.clearSelection()
                self.table.setCurrentCell(-1, -1)
                self.table.setRowCount(len(orders))
                for row, order in enumerate(orders):
                    for col, value in enumerate(
                        (
                            order["order_number"],
                            order["status_label"],
                            f"{order['total_price']} ₽",
                        )
                    ):
                        item = QTableWidgetItem(value)
                        if col == 0:
                            item.setData(Qt.ItemDataRole.UserRole, order["id"])
                        self.table.setItem(row, col, item)
                    if order["id"] == selected:
                        self.table.selectRow(row)
            self._show_order(detail)
            if not orders:
                self.message("По заданным условиям заказов нет.")
            # A background refresh must not erase the result of an employee's last action.
            if orders and self.feedback.text() == "По заданным условиям заказов нет.":
                self.message("")

        self.runner.submit(fetch, render, self.error)

    def _select_order(self) -> None:
        selected = self._selected_id()
        self._show_order(None)
        if selected:
            self.run(lambda: self.presenter.api.get_order(selected), self._card_loaded)

    def _card_loaded(self, order: dict) -> None:
        if self._selected_id() == order["id"]:
            self._show_order(order)
            self.message("")

    def _show_order(self, order: dict | None) -> None:
        old_order = self._order
        last_transition = self.transition.currentData()
        self._order = order
        self.transition.clear()
        if not old_order or not order or old_order["id"] != order["id"]:
            self.comment.clear()
            self.code.clear()
            self.paid.setChecked(False)
        if order:
            rows = [
                f"{item.get('service_name', 'Фото')} · {item['width_cm']} × {item['height_cm']} см"
                f" · {item['quantity']} шт."
                for item in order["items"]
            ]
            for event in order.get("history", []):
                label = event.get("status_label") or STATUS_CHOICES.get(event.get("new_status"), "")
                comment = event.get("comment", "")
                rows.append(f"{event.get('changed_at', '')} {label} {comment}".strip())
            text = (
                f"{order['order_number']} · {order['status_label']}\n"
                f"Исполнитель: {order.get('assigned_salon_name') or 'не назначен'}\n"
                f"Выдача: {order.get('pickup_salon_name') or '—'} · {order['total_price']} ₽"
            )
            if order.get("clarification_comment"):
                text += f"\nУточнение: {order['clarification_comment']}"
            self.detail.setText(text)
            self.items.setPlainText("\n".join(rows))
            for state in order["allowed_statuses"]:
                if state in STATUS_CHOICES and state != "COMPLETED":
                    self.transition.addItem(STATUS_CHOICES[state], state)
            if last_transition:
                previous = self.transition.findData(last_transition)
                if previous != -1:
                    self.transition.setCurrentIndex(previous)
        else:
            self.detail.setText("Выберите заказ в очереди.")
            self.items.clear()
        self._enable_actions()

    def _enable_actions(self, _busy: bool = False) -> None:
        available = not self.runner.busy
        order = self._order or {}
        self.table.setEnabled(available)
        self.status_button.setEnabled(available and self.transition.count() > 0)
        has_downloads = any(photo.get("download_url") for photo in order.get("photos", []))
        self.download_button.setEnabled(available and has_downloads)
        self.print_button.setEnabled(
            available
            and has_downloads
            and order.get("status") == "PRINTING"
            and (self.role == "ADMIN" or self.salon_id == order.get("assigned_salon_id"))
        )
        self.reassign_button.setEnabled(
            available and order.get("status") in {"PENDING_ROUTING", "ASSIGNED_TO_SALON"},
        )
        pickup_here = (
            available
            and order.get("status") == "READY_FOR_PICKUP"
            and (self.role == "ADMIN" or self.salon_id == order.get("pickup_salon_id"))
        )
        self.pickup_button.setEnabled(pickup_here)
        self.reminder_button.setEnabled(pickup_here and order.get("order_type") == "ONLINE")
        self.code.setEnabled(pickup_here)
        self.paid.setEnabled(pickup_here)

    def _saved(self, order: dict, message: str = "Заказ обновлён.") -> None:
        self._show_order(order)
        self.message(message)
        self.refresh()

    def _change_status(self) -> None:
        order_id, status, comment = (
            self._order["id"],
            self.transition.currentData(),
            self.comment.text().strip(),
        )
        if status in {"NEEDS_CLARIFICATION", "PENDING_ROUTING"} and not comment:
            self.message("Укажите причину изменения статуса.", error=True)
            return
        self.run(
            lambda: self.presenter.api.update_order_status(order_id, status, comment),
            lambda order: (self.comment.clear(), self._saved(order)),
        )

    def _download(self) -> None:
        order_id = self._order["id"]
        directory = QFileDialog.getExistingDirectory(self, "Куда сохранить фотографии")
        if directory:
            self.run(
                lambda: self.presenter.download_order_photos(order_id, directory),
                lambda photos: self.message(f"Скачано фотографий: {len(photos)}."),
            )

    def _print(self) -> None:
        order_id = self._order["id"]

        def choose(printers) -> None:
            names = [printer.name for printer in printers if printer.is_online]
            if not names:
                self.message("Нет готовых принтеров. Проверьте подключение и бумагу.", error=True)
                return
            name = choose_item(self, "Печать", "Принтер", names)
            if name is not None:
                self.run(
                    lambda: self.presenter.print_order(order_id, name),
                    lambda ids: self.message(f"Отправлено заданий на печать: {len(ids)}."),
                )
            else:
                self.message("")

        self.run(self.presenter.printer.list_available_printers, choose)

    def _reassign(self) -> None:
        order_id = self._order["id"]
        comment = self.comment.text().strip()

        def choose(salons) -> None:
            by_label = {
                f"{salon['name']} — {salon['address']}": salon["id"]
                for salon in salons
                if salon.get("is_active", True)
            }
            if not by_label:
                self.message("Нет активных салонов для назначения.", error=True)
                return
            label = choose_item(
                self,
                "Переназначение заказа",
                "Салон-исполнитель",
                list(by_label),
            )
            if label is not None:
                self.run(
                    lambda: self.presenter.api.reassign_order(order_id, by_label[label], comment),
                    self._saved,
                )
            else:
                self.message("")

        self.run(self.presenter.api.list_salons, choose)

    def _pickup(self) -> None:
        code = self.code.text().strip()
        if not code or not self.paid.isChecked():
            self.message("Введите код выдачи и подтвердите оплату в салоне.", error=True)
            return
        order_id = self._order["id"]
        self.run(
            lambda: self.presenter.api.complete_pickup(order_id, code, paid=True),
            lambda order: self._saved(order, "Заказ выдан."),
        )

    def _remind(self) -> None:
        order_id = self._order["id"]
        self.run(
            lambda: self.presenter.api.pickup_reminder(order_id),
            lambda result: self.message(
                "Напоминание о выдаче отправлено."
                if result["sent"]
                else "Напоминание не отправлено. Проверьте привязку Telegram и повторите."
            ),
        )
