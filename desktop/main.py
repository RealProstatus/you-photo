"""Start the Windows employee app using the configured backend."""

import logging
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from dotenv import load_dotenv
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from desktop.api_client.rest_client import ApiError, RestApiClient
from desktop.views.common import ActionRunner
from desktop.views.login_dialog import LoginDialog
from desktop.views.main_window import MainWindow

STYLE = """
QWidget { background: #f5f7f6; color: #172826; }
QWidget#workspaceHeader { font-size: 19px; font-weight: 600; padding: 8px; }
QTabWidget#workspaceTabs::pane { border: 0; background: transparent; }
QTabWidget#workspaceTabs::tab-bar { alignment: left; }
QTabBar#workspaceTabBar { background: transparent; }
QTabBar#workspaceTabBar::tab {
    background: #e9f0ed;
    color: #233d36;
    border: 1px solid #cddcd6;
    border-radius: 8px;
    margin-right: 6px;
    padding: 7px 13px;
}
QTabBar#workspaceTabBar::tab:hover { background: #e0ede7; border-color: #9db8b0; }
QTabBar#workspaceTabBar::tab:selected {
    background: #d7eee5;
    color: #174f42;
    border-color: #82ad9e;
}
QTabBar#workspaceTabBar::tab:focus { border-color: #216759; }
QGroupBox { font-weight: 600; border: 1px solid #d5dfdc; border-radius: 7px; margin-top: 12px; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 3px; }
QPushButton { background: #e4efec; border: 1px solid #afc8c0; padding: 6px 12px; border-radius: 5px; }
QPushButton:hover { background: #d3e6e0; }
QPushButton:disabled { color: #687571; background: #edf0ef; border-color: #d9e0de; }
QPushButton#loginButton { background: #216759; color: white; font-weight: 600; }
QCheckBox#paidInSalon {
    background: #e9f2ee;
    color: #233d36;
    border: 1px solid #86a79b;
    border-radius: 6px;
    padding: 6px 9px;
    spacing: 9px;
    font-weight: 600;
}
QCheckBox#paidInSalon:checked { background: #d3eee2; border-color: #3a7d6d; }
QCheckBox#paidInSalon:focus { border-color: #216759; }
QCheckBox#paidInSalon:disabled { background: #eef3f1; color: #4d635c; border-color: #a4b9b1; }
QCheckBox#paidInSalon::indicator { width: 17px; height: 17px; }
QCheckBox#paidInSalon::indicator:unchecked {
    background: white;
    border: 1px solid #537d6e;
    border-radius: 3px;
}
QCheckBox#paidInSalon::indicator:unchecked:disabled { background: #f5f8f6; border-color: #849b92; }
QLineEdit, QComboBox, QSpinBox { background: white; padding: 5px; }
QTextEdit, QTableWidget, QListWidget { background: white; }
QHeaderView::section { background: #e4efec; padding: 5px; }
QLabel#feedback { padding: 3px; }
"""


def _run_sessions(app: QApplication, api: RestApiClient) -> int:
    while True:
        runner = ActionRunner()
        with TemporaryDirectory(prefix="youphoto-arm-") as scratch:
            try:
                if LoginDialog(api, runner).exec() != QDialog.DialogCode.Accepted:
                    return 0
                window = MainWindow(api, runner, Path(scratch))
                window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
                window.show()
                exit_code = app.exec()
            finally:
                runner.wait()
                api.logout()
        if not window.logout_requested:
            return exit_code


def main() -> int:
    """Initialize Qt, authenticate an employee and start their workstation."""
    app_directory = (
        Path(sys.executable).parent if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parents[1]
    )
    load_dotenv(app_directory / ".env")
    logging.basicConfig(level=logging.INFO)
    app = QApplication(sys.argv)
    app.setApplicationName("YouPhoto")
    app.setStyleSheet(STYLE)
    try:
        api = RestApiClient()
    except (ApiError, ValueError):
        QMessageBox.critical(None, "YouPhoto", "Проверьте адрес сервера HTTPS в настройках.")
        return 2
    return _run_sessions(app, api)


if __name__ == "__main__":
    raise SystemExit(main())
