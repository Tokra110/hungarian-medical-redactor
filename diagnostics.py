"""Persistent, privacy-sanitized diagnostic logging. No Qt imports here."""

from __future__ import annotations

import logging
import platform
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

import app_info
from log_privacy import sanitize_log

_HANDLER_MARKER = "_medical_redactor_diagnostic_handler"


class _SanitizingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return sanitize_log(super().format(record))


def configure_file_logging() -> Path | None:
    """Install one rotating root handler and never prevent app startup."""
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, _HANDLER_MARKER, False):
            root.removeHandler(handler)
            handler.close()

    log_path = app_info.log_path()
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            log_path,
            maxBytes=4 * 1024 * 1024,
            backupCount=2,
            encoding="utf-8",
        )
    except OSError:
        return None

    setattr(handler, _HANDLER_MARKER, True)
    handler.setLevel(logging.DEBUG)
    handler.setFormatter(
        _SanitizingFormatter(
            "%(asctime)s %(levelname)s %(name)s: %(message)s"
        )
    )
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    logging.captureWarnings(True)

    logger = logging.getLogger(__name__)
    logger.info("Application startup")
    logger.info(
        "Runtime: version=%s platform=%s python=%s frozen=%s executable=%s",
        app_info.VERSION,
        platform.platform(),
        platform.python_version(),
        app_info.is_frozen(),
        sys.executable,
    )
    return log_path
