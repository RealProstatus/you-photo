"""Document photo tools for a manager working at a salon."""

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QPushButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from desktop.hardware.dto import DocumentStandard, ImportedPhoto, PrintResult
from desktop.presenters.document_photo_presenter import DocumentPhotoPresenter
from desktop.views.choices import ChoiceBox
from desktop.views.common import ActionRunner, WorkspacePage, plain_label


class CropCanvas(QWidget):
    """Draw a resizable manual document crop on an orientation-aware image."""

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumSize(320, 320)
        self.setAccessibleName("Рамка ручного кадрирования")
        self._image = QImage()
        self._original_size = (0, 0)
        self._center = QPointF(0.5, 0.5)
        self._fraction = 1.0
        self._ratio = DocumentStandard.RF_PASSPORT_35x45.size_px
        self._drag_origin: QPointF | None = None

    def show_photo(self, photo: ImportedPhoto, preview: bytes) -> None:
        """Set the preview while retaining exact original pixel coordinates."""
        self._image = QImage.fromData(preview)
        self._original_size = (photo.width_px, photo.height_px)
        self._center = QPointF(0.5, 0.5)
        self.update()

    def clear(self) -> None:
        """Discard the displayed image."""
        self._image = QImage()
        self._original_size = (0, 0)
        self.update()

    def set_standard(self, standard: DocumentStandard) -> None:
        """Constrain the editable frame to the selected document aspect ratio."""
        self._ratio = standard.size_px
        self.update()

    def set_fraction(self, value: int) -> None:
        """Set the selected area to a fraction of the largest usable frame."""
        self._fraction = value / 100
        self.update()

    def selected_box(self) -> tuple[int, int, int, int]:
        """Return the chosen rectangle in original oriented pixel coordinates."""
        width, height = self._original_size
        ratio = self._ratio[0] / self._ratio[1]
        frame_width = max(1, int(min(width, height * ratio) * self._fraction))
        frame_height = min(height, max(1, round(frame_width / ratio)))
        left = min(max(0, round(self._center.x() * width - frame_width / 2)), width - frame_width)
        top = min(
            max(0, round(self._center.y() * height - frame_height / 2)), height - frame_height
        )
        return left, top, left + frame_width, top + frame_height

    def _image_rect(self) -> QRectF:
        if self._image.isNull():
            return QRectF()
        width, height = self._image.width(), self._image.height()
        scale = min(self.width() / width, self.height() / height)
        return QRectF(
            (self.width() - width * scale) / 2,
            (self.height() - height * scale) / 2,
            width * scale,
            height * scale,
        )

    def paintEvent(self, _event) -> None:
        """Paint the live image, manual selection border, and thirds grid."""
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), QColor("#1b272a"))
            if self._image.isNull():
                painter.setPen(QColor("#e4efee"))
                painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Импортируйте снимок")
                return
            image_rect = self._image_rect()
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawImage(image_rect, self._image, QRectF(self._image.rect()))
            width, height = self._original_size
            left, top, right, bottom = self.selected_box()
            frame = QRectF(
                image_rect.x() + left * image_rect.width() / width,
                image_rect.y() + top * image_rect.height() / height,
                (right - left) * image_rect.width() / width,
                (bottom - top) * image_rect.height() / height,
            )
            shade = QPainterPath()
            shade.addRect(image_rect)
            shade.addRect(frame)
            painter.fillPath(shade, QColor(0, 0, 0, 145))
            painter.setPen(QPen(QColor("#fff6e2"), 2))
            painter.drawRect(frame)
            painter.setPen(QPen(QColor(255, 246, 226, 130), 1))
            for third in (1, 2):
                x = frame.left() + frame.width() * third / 3
                y = frame.top() + frame.height() * third / 3
                painter.drawLine(QPointF(x, frame.top()), QPointF(x, frame.bottom()))
                painter.drawLine(QPointF(frame.left(), y), QPointF(frame.right(), y))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """Start repositioning the frame."""
        if not self._image.isNull() and event.button() == Qt.MouseButton.LeftButton:
            self._drag_origin = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        """Translate the crop based on the pointer's movement within the preview."""
        if self._drag_origin is None:
            return
        delta = event.position() - self._drag_origin
        rect = self._image_rect()
        if rect.isEmpty():
            return
        left, top, right, bottom = self.selected_box()
        width, height = self._original_size
        half_w = (right - left) / (2 * width)
        half_h = (bottom - top) / (2 * height)
        current_x = (left + right) / (2 * width)
        current_y = (top + bottom) / (2 * height)
        self._center = QPointF(
            min(1 - half_w, max(half_w, current_x + delta.x() / rect.width())),
            min(1 - half_h, max(half_h, current_y + delta.y() / rect.height())),
        )
        self._drag_origin = event.position()
        self.update()

    def mouseReleaseEvent(self, _event: QMouseEvent) -> None:
        """Finish repositioning the frame."""
        self._drag_origin = None
        self.unsetCursor()


class DocumentPhotoTab(WorkspacePage):
    """Capture, manually crop, and print an in-salon photo without a client account."""

    def __init__(self, runner: ActionRunner, presenter: DocumentPhotoPresenter) -> None:
        super().__init__(runner)
        self.presenter = presenter
        self._quoted_for: tuple[DocumentStandard, int] | None = None
        self.canvas = CropCanvas()
        self.standard = ChoiceBox()
        self.standard.setObjectName("documentStandard")
        for standard in DocumentStandard:
            self.standard.addItem(standard.label, str(standard))
        self.copies = QSpinBox()
        self.copies.setRange(1, 12)
        self.printers = ChoiceBox()
        self.printers.setAccessibleName("Принтер")
        self.price = plain_label("—")
        self.price.setObjectName("documentPrice")
        self.zoom = QSlider(Qt.Orientation.Horizontal)
        self.zoom.setRange(20, 100)
        self.zoom.setValue(100)
        self.zoom.setAccessibleName("Размер рамки кадрирования")
        self.camera_button = QPushButton("Импорт с USB")
        self.file_button = QPushButton("Открыть файл")
        self.export_button = QPushButton("Сохранить для обработки")
        self.printers_button = QPushButton("Найти принтеры")
        self.quote_button = QPushButton("Рассчитать цену")
        self.confirm_button = QPushButton("Оформить заказ и отправить на печать")
        self.retry_button = QPushButton("Повторить печать")
        self.printed_button = QPushButton("Напечатано")
        self.complete_button = QPushButton("Выдать сейчас")
        self.reset_button = QPushButton("Отменить черновик")
        self.paid = QCheckBox("Оплачено в салоне")
        self.paid.setObjectName("paidInSalon")
        self.order_summary = plain_label(wrap=True)
        self.order_summary.setObjectName("documentOrderSummary")

        sides = QHBoxLayout()
        preview = QVBoxLayout()
        preview.addWidget(self.canvas, 1)
        preview.addWidget(plain_label("Перетащите рамку на снимке и настройте её размер."))
        preview.addWidget(self.zoom)
        sides.addLayout(preview, 3)
        choices = QVBoxLayout()
        for widget in (self.camera_button, self.file_button, self.export_button):
            choices.addWidget(widget)
        form = QFormLayout()
        form.addRow("&Документ", self.standard)
        form.addRow("&Копии", self.copies)
        form.addRow("&Принтер", self.printers)
        form.addRow("Стоимость", self.price)
        choices.addLayout(form)
        for widget in (
            self.printers_button,
            self.quote_button,
            self.confirm_button,
            self.order_summary,
            self.retry_button,
            self.printed_button,
            self.paid,
            self.complete_button,
            self.reset_button,
        ):
            choices.addWidget(widget)
        choices.addStretch()
        sides.addLayout(choices, 2)
        self.layout.addLayout(sides, 1)
        self.layout.addWidget(self.feedback)

        self.standard.currentIndexChanged.connect(self._settings_changed)
        self.copies.valueChanged.connect(self._settings_changed)
        self.zoom.valueChanged.connect(self.canvas.set_fraction)
        self.printers.currentIndexChanged.connect(self._buttons)
        self.paid.toggled.connect(self._buttons)
        self.camera_button.clicked.connect(lambda: self._import())
        self.file_button.clicked.connect(self._open_file)
        self.export_button.clicked.connect(self._export)
        self.printers_button.clicked.connect(self.refresh_printers)
        self.quote_button.clicked.connect(self._quote)
        self.confirm_button.clicked.connect(self._confirm)
        self.retry_button.clicked.connect(self._retry)
        self.printed_button.clicked.connect(self._mark_printed)
        self.complete_button.clicked.connect(self._complete)
        self.reset_button.clicked.connect(self._reset)
        self.runner.busy_changed.connect(self._buttons)
        self._buttons()

    def _selection(self) -> tuple[DocumentStandard, int]:
        return DocumentStandard(self.standard.currentData()), self.copies.value()

    def _settings_changed(self, _value: int = 0) -> None:
        self.canvas.set_standard(self._selection()[0])
        self._quoted_for = None
        self.price.setText("—")
        self._buttons()

    def _buttons(self, _value: int = 0) -> None:
        ready = not self.runner.busy
        new = self.presenter.order is None
        draft = self.presenter.photo is not None
        status = (self.presenter.order or {}).get("status")
        for button in (self.camera_button, self.file_button, self.standard, self.copies, self.zoom):
            button.setEnabled(ready and new)
        self.export_button.setEnabled(ready and draft)
        self.printers_button.setEnabled(ready)
        self.printers.setEnabled(ready)
        self.quote_button.setEnabled(ready and new and draft)
        self.confirm_button.setEnabled(
            ready
            and new
            and draft
            and self._quoted_for == self._selection()
            and bool(self.printers.currentText()),
        )
        self.retry_button.setEnabled(
            ready and status == "PRINTING" and bool(self.printers.currentText()),
        )
        self.printed_button.setEnabled(ready and status == "PRINTING")
        self.paid.setEnabled(ready and status == "READY_FOR_PICKUP")
        self.complete_button.setEnabled(
            ready and status == "READY_FOR_PICKUP" and self.paid.isChecked()
        )
        self.reset_button.setEnabled(ready and (draft or not new))
        self.reset_button.setText("Следующий клиент" if not new else "Отменить черновик")

    def refresh_printers(self) -> None:
        """Update the local list of configured printers."""

        def loaded(printers) -> None:
            self.printers.clear()
            for printer in printers:
                status = "" if printer.is_online else " (не готов)"
                self.printers.addItem(printer.name + status, printer.name)
                if printer.is_default:
                    self.printers.setCurrentIndex(self.printers.count() - 1)
            self.message("" if printers else "Принтеры не найдены. Проверьте драйверы Windows.")
            self._buttons()

        self.run(self.presenter.printer.list_available_printers, loaded)

    def _open_file(self) -> None:
        source, _ = QFileDialog.getOpenFileName(
            self,
            "Открыть фотографию",
            "",
            "Изображения (*.jpg *.jpeg *.png *.heic *.heif *.tiff *.tif)",
        )
        if source:
            self._import(source)

    def _import(self, path: str | None = None) -> None:
        def loaded(result) -> None:
            photo, preview = result
            self.canvas.show_photo(photo, preview)
            self.zoom.setValue(100)
            self._settings_changed()
            self.message("Снимок готов к ручному кадрированию.")

        self.run(lambda: self.presenter.import_photo(path), loaded)

    def _export(self) -> None:
        suffix = Path(self.presenter.photo.local_file_path).suffix
        name, _ = QFileDialog.getSaveFileName(self, "Сохранить снимок", "снимок" + suffix)
        if name:
            self.run(
                lambda: self.presenter.export_for_editing(name),
                lambda _: self.message(
                    "Снимок сохранён. Готовый файл можно импортировать обратно."
                ),
            )

    def _quote(self) -> None:
        selection = self._selection()

        def priced(amount: str) -> None:
            self._quoted_for = selection
            self.price.setText(f"{amount} ₽")
            self.message("Проверьте рамку и подтвердите оформление.")
            self._buttons()

        self.run(lambda: self.presenter.quote(*selection), priced)

    def _confirm(self) -> None:
        standard, copies = self._selection()
        crop = self.canvas.selected_box()
        printer = self.printers.currentData()
        self.run(
            lambda: self.presenter.confirm_and_print(standard, copies, crop, printer),
            lambda result: self._printed(result[1]),
        )

    def _retry(self) -> None:
        printer = self.printers.currentData()
        self.run(lambda: self.presenter.retry_print(printer), self._printed)

    def _printed(self, result: PrintResult) -> None:
        self._show_order()
        if result.is_success:
            self.message(f"Задание №{result.spooler_job_id} отправлено. Проверьте отпечаток.")
        else:
            self.message(result.error_message, error=True)

    def _show_order(self) -> None:
        order = self.presenter.order
        summary = ""
        if order:
            summary = f"{order['order_number']} · {order['status_label']}"
            if order["status"] == "READY_FOR_PICKUP" and self.presenter.deferred_pickup_code:
                summary += f"\nКод выдачи: {self.presenter.deferred_pickup_code}"
        self.order_summary.setText(summary)
        self._buttons()

    def _mark_printed(self) -> None:
        def complete(_order) -> None:
            self._show_order()
            self.message(
                "Заказ готов к выдаче. Для отложенной выдачи передайте клиенту номер и код."
            )

        self.run(self.presenter.confirm_printed, complete)

    def _complete(self) -> None:
        def complete(_order) -> None:
            self._show_order()
            self.message("Заказ выдан.")

        self.run(self.presenter.complete_now, complete)

    def _reset(self) -> None:
        def reset(_result) -> None:
            self.canvas.clear()
            self.paid.setChecked(False)
            self._settings_changed()
            self._show_order()
            self.message("")

        self.run(self.presenter.reset, reset)
