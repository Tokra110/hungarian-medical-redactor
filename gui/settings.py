"""App settings on disk. The names of the keys stay in this file. No Qt here."""

import json
import logging
from pathlib import Path

import app_info

_LOGGER = logging.getLogger(__name__)

CONFIG_PATH = app_info.settings_path()

OUTPUT_BESIDE = "beside"
OUTPUT_FOLDER = "folder"


def _load() -> dict:
    try:
        cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (ValueError, OSError):  # no file yet, or a damaged one
        return {}
    return cfg if isinstance(cfg, dict) else {}


def _text(cfg: dict, key: str, default: str | None = "") -> str | None:
    """A text value. A value of another type counts as missing."""
    value = cfg.get(key)
    return value if isinstance(value, str) else default


def _update(**changes) -> None:
    cfg = _load()
    cfg.update(changes)
    try:
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    except OSError:
        # A setting that is not saved must not stop what the user is doing.
        _LOGGER.exception("The settings could not be saved")


def get_language() -> str | None:
    return _text(_load(), "language", None)


def set_language(lang: str) -> None:
    _update(language=lang)


def get_output() -> tuple[str, str]:
    """(mode, folder). The folder can be set while the mode is "beside"."""
    cfg = _load()
    folder = _text(cfg, "output_dir")
    # Old versions wrote only "save_beside".
    old_folder_mode = not cfg.get("save_beside", True) and folder
    mode = _text(cfg, "output_mode", OUTPUT_FOLDER if old_folder_mode else OUTPUT_BESIDE)
    return mode, folder


def set_output(mode: str, folder: str | None = None) -> None:
    """A chosen folder is also the place where the next file dialog opens."""
    changes = {"output_mode": mode}
    if folder is not None:
        changes.update(output_dir=folder, last_dir=folder)
    _update(**changes)


def get_last_dir() -> str:
    d = _text(_load(), "last_dir")
    return d if d and Path(d).is_dir() else str(Path.home())


def remember_dir(path: str) -> None:
    _update(last_dir=path)
