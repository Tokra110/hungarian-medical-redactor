"""The background tasks of the main window: a run, and the manual redaction.

Read `error` and `result` only after the `finished` signal.
"""

import logging

from PySide6.QtCore import Signal

from gui.background import BackgroundTask
from log_privacy import sanitize_log

_LOGGER = logging.getLogger(__name__)


class RedactionWorker(BackgroundTask):
    file_event = Signal(object)  # redactor.FileEvent
    log_line = Signal(str)
    progress_changed = Signal(int, int)

    def __init__(
        self,
        pdf_paths: list[str],
        output_dir: str | None,
        written: dict[str, str] | None = None,
    ):
        """`written`: the output files of earlier runs, see redactor.process_pdfs."""
        super().__init__()
        self._paths = list(pdf_paths)
        self._output_dir = output_dir
        self._written = {} if written is None else written
        self.error: str | None = None  # why the whole run ended early

    def run(self):
        from redactor import process_pdfs

        try:
            process_pdfs(
                self._paths,
                self._output_dir,
                stop_event=self._stop_event,
                log=self.log_line.emit,
                progress=self.progress_changed.emit,
                on_file_event=self.file_event.emit,
                written=self._written,
            )
        except Exception as e:
            _LOGGER.exception("Redaction worker failed")
            self.error = sanitize_log(str(e))


class ManualRedactionTask(BackgroundTask):
    """Replace one value in the exported files. With dry_run it only counts."""

    def __init__(
        self,
        folder: str,
        value: str,
        label: str,
        *,
        dry_run: bool,
        written: dict[str, str] | None = None,
    ):
        """`written`: the output files of the runs, see redactor.manual_redact_folder."""
        super().__init__()
        self._written = {} if written is None else written
        self.folder = folder
        self.value = value
        self.label = label
        self.dry_run = dry_run
        self.result = (0, 0)  # replacements, files
        self.error: str | None = None

    def run(self):
        from redactor import manual_redact_folder

        try:
            self.result = manual_redact_folder(
                self.folder,
                self.value,
                self.label,
                dry_run=self.dry_run,
                written=self._written,
            )
        except Exception as e:
            _LOGGER.exception("Manual redaction failed")
            self.error = sanitize_log(str(e))
