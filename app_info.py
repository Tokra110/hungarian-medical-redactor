"""Facts about the app that more than one place needs.

The version, the names and the folders live here and nowhere else. No Qt and
no heavy imports: the pipeline, the window, the scripts and the build use it.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

VERSION = "1.1.1"  # the release tag must be "v" + this
APP_ID = "medical-redactor"  # program, package, desktop file and folder name
REPOSITORY = "Tokra110/hungarian-medical-redactor"
# Below %LOCALAPPDATA%. The installer and the verifier script use the same one.
WINDOWS_INSTALL_DIR = r"Programs\Medical Redactor"

ROOT = Path(__file__).resolve().parent
ICON_PATH = ROOT / "assets" / "icon.svg"
_LOG_FILE = f"{APP_ID}.log"


def is_windows() -> bool:
    return sys.platform == "win32"


def is_frozen() -> bool:
    """True in a built release, False when it runs from source."""
    return bool(getattr(sys, "frozen", False))


def install_dir() -> Path:
    """The folder of the installed program (built releases only)."""
    return Path(sys.executable).resolve().parent


def _local_app_data() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))


def _xdg(variable: str, *default: str) -> Path:
    return Path(os.environ.get(variable, str(Path.home().joinpath(*default))))


def user_data_dir() -> Path:
    """Downloaded models. On Windows only old versions used it."""
    if is_windows():
        base = _local_app_data()
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = _xdg("XDG_DATA_HOME", ".local", "share")
    return base / APP_ID


def log_path() -> Path:
    if is_windows():
        base = install_dir() if is_frozen() else _local_app_data() / APP_ID
        return base / "logs" / _LOG_FILE
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Logs" / APP_ID / _LOG_FILE
    return _xdg("XDG_STATE_HOME", ".local", "state") / APP_ID / _LOG_FILE


def display_log_path() -> str:
    """The log path in a form that a user can paste, without the user name."""
    if is_windows() and is_frozen():
        return rf"%LOCALAPPDATA%\{WINDOWS_INSTALL_DIR}\logs\{_LOG_FILE}"
    path = log_path()
    if path.is_relative_to(Path.home()):
        return str(Path("~") / path.relative_to(Path.home()))
    return str(path)


def settings_path() -> Path:
    return Path.home() / ".config" / APP_ID / "settings.json"
