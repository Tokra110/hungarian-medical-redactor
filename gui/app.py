"""The one place that makes the application object."""

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from app_info import APP_ID, ICON_PATH, VERSION
from gui.i18n import text_in
from gui.theme import APP_QSS


def create_app(argv: list[str]) -> QApplication:
    # Before the application object: Qt gives this name to the Linux desktop when it
    # makes the object, and a second name later is refused with a message.
    QApplication.setDesktopFileName(APP_ID)
    # Qt allows one application object in a process, so a second call takes the first.
    app = QApplication.instance() or QApplication(argv)
    # The name stays Hungarian: a change of the language must not rename the program.
    app.setApplicationName(text_in("hu", "app_title"))
    app.setApplicationVersion(VERSION)
    app.setWindowIcon(QIcon(str(ICON_PATH)))
    app.setStyleSheet(APP_QSS)
    return app
