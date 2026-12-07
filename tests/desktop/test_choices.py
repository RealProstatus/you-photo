"""Keep long workstation choices readable and usable with the keyboard."""

import pytest
from PySide6.QtCore import Qt

from desktop.views.choices import ChoiceBox

pytestmark = pytest.mark.desktop


def test_long_selection_and_popup_wrap_within_the_screen(qtbot):
    choice = ChoiceBox()
    qtbot.addWidget(choice)
    long_name = "Учебный салон — " + "ДлинноеНазваниеМоделиПринтера" * 4
    choice.addItems(["Первый салон", long_name, "Салон выдачи"])
    choice.resize(245, 35)
    choice.show()
    short_height = choice.minimumHeight()
    choice.setCurrentIndex(1)
    qtbot.waitUntil(lambda: choice.minimumHeight() > short_height)
    assert choice.toolTip() == long_name and choice.currentText() == long_name

    choice.setCurrentIndex(0)
    choice.showPopup()
    qtbot.waitUntil(choice.view().isVisible)
    assert choice.view().width() <= choice.screen().availableGeometry().width()
    assert choice.view().sizeHintForRow(0) <= choice.fontMetrics().height() + 7
    assert choice.view().sizeHintForRow(1) > choice.view().sizeHintForRow(0)
    last = choice.model().index(2, 0)
    assert choice.view().visualRect(last).bottom() <= choice.view().viewport().rect().bottom()
    qtbot.keyClick(choice.view(), Qt.Key.Key_Down)
    qtbot.keyClick(choice.view(), Qt.Key.Key_Return)
    assert choice.currentText() == long_name
