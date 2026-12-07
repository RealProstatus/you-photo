"""Shared, wrapping comboboxes and selection dialogs for the workstation."""

from math import ceil

from PySide6.QtCore import QPointF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPalette, QPen, QTextLayout, QTextOption
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QListView,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionComboBox,
    QStylePainter,
    QWidget,
)

_LABEL_INSETS = 36
_ROW_SIDE_INSET = 12
_ROW_VERTICAL_PADDING = 6


def _wrapped_text(font: QFont, width: int, text: str) -> tuple[QTextLayout, float]:
    layout = QTextLayout(text, font)
    options = QTextOption()
    options.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    layout.setTextOption(options)
    height = 0.0
    layout.beginLayout()
    while (line := layout.createLine()).isValid():
        line.setLineWidth(max(1, width))
        line.setPosition(QPointF(0, height))
        height += line.height()
    layout.endLayout()
    return layout, height


class _ChoiceDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        """Reserve as many lines as the option needs at the popup's width."""
        view = self.parent()
        width = view.viewport().width() if view.isVisible() else view.width()
        _, height = _wrapped_text(option.font, width - 2 * _ROW_SIDE_INSET, index.data() or "")
        return QSize(width, ceil(height) + _ROW_VERTICAL_PADDING)

    def paint(self, painter, option, index):
        """Paint a readable row with a rounded hover and keyboard selection."""
        rect = option.rect
        selected = option.state & (QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_MouseOver)
        painter.save()
        if selected:
            painter.setBrush(QColor("#e1f0eb"))
            painter.setPen(QPen(QColor("#b2d3c7")))
            painter.drawRoundedRect(rect.adjusted(3, 1, -4, -2), 5, 5)
        painter.setPen(QColor("#172826"))
        text, height = _wrapped_text(
            option.font, rect.width() - 2 * _ROW_SIDE_INSET, index.data() or ""
        )
        origin = QPointF(rect.x() + _ROW_SIDE_INSET, rect.y() + (rect.height() - height) / 2)
        text.draw(painter, origin)
        painter.restore()


class ChoiceBox(QComboBox):
    """Keep the complete selection visible and wrap choices inside the screen."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(12)
        self.setMaxVisibleItems(8)
        view = QListView(self)
        view.setSpacing(0)
        view.setMouseTracking(True)
        view.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setView(view)
        self.setItemDelegate(_ChoiceDelegate(view))
        self.setStyleSheet("""
            QComboBox {
                combobox-popup: 0;
                padding: 5px 25px 5px 9px;
                background: #ffffff;
                border: 1px solid #9db8b0;
                border-radius: 8px;
            }
            QComboBox:hover, QComboBox:on { border-color: #3a7d6d; }
            QComboBox:focus { border-color: #216759; }
            QComboBox:disabled { background: #ecf1ee; }
            QComboBox::drop-down {
                border: 0;
                subcontrol-origin: border;
                subcontrol-position: center right;
                width: 23px;
            }
            QComboBoxPrivateContainer {
                border: 1px solid #9db8b0;
                border-radius: 9px;
                background: white;
            }
            QComboBox QListView {
                outline: 0;
                border: 0;
                border-radius: 8px;
                background: white;
            }
        """)
        self.currentTextChanged.connect(self._fit_label)

    def _fit_label(self) -> None:
        _, text_height = _wrapped_text(self.font(), self.width() - _LABEL_INSETS, self.currentText())
        height = max(34, round(text_height) + 14)
        if height != self.minimumHeight():
            self.setMinimumHeight(height)
        if self.toolTip() != self.currentText():
            self.setToolTip(self.currentText())

    def paintEvent(self, _event) -> None:
        """Draw the field and the current value without Qt's single-line elision."""
        self._fit_label()
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        option.currentText = ""
        option.subControls &= ~QStyle.SubControl.SC_ComboBoxArrow
        with QStylePainter(self) as painter:
            painter.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, option)
            painter.setPen(option.palette.color(QPalette.ColorRole.ButtonText))
            text, height = _wrapped_text(self.font(), self.width() - _LABEL_INSETS, self.currentText())
            text.draw(painter, QPointF(10, (self.height() - height) / 2))
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            color = QColor("#2b6558" if self.isEnabled() else "#788c86")
            pen = QPen(color)
            pen.setWidthF(1.5)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            x, y = self.width() - 13, self.height() / 2
            painter.drawLine(QPointF(x - 4, y - 2), QPointF(x, y + 2))
            painter.drawLine(QPointF(x, y + 2), QPointF(x + 4, y - 2))

    def showPopup(self) -> None:
        """Widen the menu for long entries, then wrap within its available width."""
        metrics = self.fontMetrics()
        widest = max((metrics.horizontalAdvance(self.itemText(i)) for i in range(self.count())),
                     default=0)
        width = min(self.screen().availableGeometry().width() - 24,
                    max(self.width(), min(450, widest + 48)))
        self.view().setFixedWidth(width)
        super().showPopup()
        view = self.view()
        if not view.isVisible():
            return
        view.doItemsLayout()
        popup = view.window()
        frame_height = popup.height() - view.viewport().height()
        visible_rows = min(self.count(), self.maxVisibleItems())
        rows_height = sum(view.sizeHintForRow(row) for row in range(visible_rows))
        screen = self.screen().availableGeometry()
        height = min(rows_height + frame_height, screen.height())
        if height != popup.height():
            popup.resize(popup.width(), height)
            top = max(screen.top(), min(popup.y(), screen.bottom() - height + 1))
            popup.move(popup.x(), top)


def choose_item(parent: QWidget, title: str, label: str, options: list[str]) -> str | None:
    """Ask for a printer or salon using the same readable selection control."""
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    dialog.setMinimumWidth(min(440, parent.screen().availableGeometry().width() - 24))
    layout = QFormLayout(dialog)
    choice = ChoiceBox(dialog)
    choice.addItems(options)
    caption = QLabel(label, dialog)
    caption.setBuddy(choice)
    layout.addRow(caption, choice)
    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
    )
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Выбрать")
    buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addRow(buttons)
    return choice.currentText() if dialog.exec() == QDialog.DialogCode.Accepted else None
