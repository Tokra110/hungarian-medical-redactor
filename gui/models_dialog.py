"""Model artifact status + download dialog.

Each model row shows Installed / Download / an in-flight progress bar.
Downloads run in a background task around medical_redactor_onnx.download, which
streams to a .part file and sha256-verifies before install, so a failed or
cancelled download never leaves a broken artifact. One download at a time.
"""

import logging
from dataclasses import dataclass

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QDialog,
    QGridLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

from gui import parts, theme
from gui.background import BackgroundTask
from gui.i18n import t
from medical_redactor_onnx.download import (
    DownloadCancelled,
    DownloadError,
    ModelSpec,
    download_model,
    load_model_specs,
    missing_files,
)
from medical_redactor_onnx.paths import get_model_dir

_LOGGER = logging.getLogger(__name__)


def _megabytes(size: int) -> int:
    """The one rounding for the size label, the bar and its end value."""
    return round(size / 1_000_000)


@dataclass
class ModelStatus:
    spec: ModelSpec
    missing: list[str]

    @property
    def name(self) -> str:
        return self.spec.name

    @property
    def size_mb(self) -> int:
        return _megabytes(self.spec.total_bytes)

    @property
    def ready(self) -> bool:
        return not self.missing


def model_statuses() -> list[ModelStatus]:
    return [ModelStatus(spec, missing_files(spec)) for spec in load_model_specs()]


def all_models_ready() -> bool:
    return all(s.ready for s in model_statuses())


class _DownloadWorker(BackgroundTask):
    progress = Signal(int, int)  # done_bytes, total_bytes
    succeeded = Signal()
    cancelled = Signal()
    failed = Signal(object)  # DownloadError

    def __init__(self, spec: ModelSpec):
        super().__init__()
        self._spec = spec

    def run(self):
        try:
            download_model(
                self._spec,
                progress=self.progress.emit,
                should_cancel=self._stop_event.is_set,
            )
        except DownloadCancelled:
            self.cancelled.emit()
        except DownloadError as e:
            _LOGGER.error("Model download failed: %s", e)
            self.failed.emit(e)
        except Exception as e:
            # Without an answer the row would show a download that never ends.
            _LOGGER.exception("Model download failed")
            detail = str(e) or type(e).__name__
            self.failed.emit(DownloadError("err_download", file=self._spec.name, detail=detail))
        else:
            self.succeeded.emit()


class _ModelRow:
    """Widgets for one model in the dialog grid."""

    def __init__(self, status: ModelStatus, grid: QGridLayout, row: int):
        self.status = status
        self.name_label = QLabel(status.spec.title)
        self.size_label = parts.muted_label(t("size_mb", mb=status.size_mb))
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, max(status.size_mb, 1))
        self.progress_bar.setTextVisible(False)  # no colour is readable on both of its parts
        self.progress_label = parts.muted_label()
        self.installed_chip = QLabel(t("installed"))
        parts.set_state_chip(self.installed_chip, True)
        self.button = QPushButton(t("download"))

        grid.addWidget(self.name_label, row, 0)
        grid.addWidget(self.size_label, row, 1)
        grid.addWidget(self.progress_bar, row, 2)
        grid.addWidget(self.progress_label, row, 3)
        grid.addWidget(self.installed_chip, row, 4)
        grid.addWidget(self.button, row, 4)
        self.show_idle()

    def show_progress(self, done_bytes: int):
        done = _megabytes(done_bytes)
        self.progress_bar.setValue(done)
        self.progress_label.setText(t("progress_mb", done=done, total=self.progress_bar.maximum()))

    def show_idle(self):
        self.progress_bar.hide()
        self.progress_label.hide()
        self.installed_chip.setVisible(self.status.ready)
        self.button.setVisible(not self.status.ready)
        self.button.setText(t("download"))

    def show_downloading(self):
        self.installed_chip.hide()
        self.show_progress(0)
        self.progress_bar.show()
        self.progress_label.show()
        self.button.setText(t("cancel"))
        self.button.show()


class ModelsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(t("models_title"))
        self.setMinimumWidth(theme.DIALOG_MIN_WIDTH)
        self._worker: _DownloadWorker | None = None
        self._active_row: _ModelRow | None = None

        layout = QVBoxLayout(self)
        grid = QGridLayout()
        grid.setHorizontalSpacing(theme.GAP_XL)
        grid.setColumnStretch(2, 1)
        self._rows = []
        for i, status in enumerate(model_statuses()):
            row = _ModelRow(status, grid, i)
            row.button.clicked.connect(lambda _=False, r=row: self._on_button(r))
            self._rows.append(row)
        layout.addLayout(grid)

        layout.addWidget(parts.muted_label(t("model_folder", dir=get_model_dir())))

        close = QPushButton(t("close"))
        close.clicked.connect(self.accept)
        layout.addWidget(close)

    # --- download control ---

    def _on_button(self, row: _ModelRow):
        if row is self._active_row:
            self._worker.stop()
            row.button.setEnabled(False)  # until the worker acknowledges
            return
        self._start_download(row)

    def _start_download(self, row: _ModelRow):
        self._active_row = row
        row.show_downloading()
        for other in self._rows:
            if other is not row:
                other.button.setEnabled(False)

        self._worker = _DownloadWorker(row.status.spec)
        self._worker.progress.connect(self._on_progress)
        self._worker.succeeded.connect(self._finish_download)
        self._worker.cancelled.connect(self._finish_download)
        self._worker.failed.connect(self._on_failed)
        self._worker.launch()

    def _on_progress(self, done_bytes: int, _total_bytes: int):
        if self._active_row:
            self._active_row.show_progress(done_bytes)

    def _on_failed(self, error: DownloadError):
        if self._worker is None:
            return
        name = self._active_row.status.name
        self._finish_download()
        text = error.user_text()
        if error.key == "err_no_source":
            # The user can still put the files there by hand.
            text += "\n" + t("model_folder", dir=get_model_dir() / name)
        parts.warn(self, t("dl_failed_title"), text)

    def _finish_download(self):
        if self._worker is None:
            return
        self._active_row = None
        self._worker = None
        statuses = {s.name: s for s in model_statuses()}
        for row in self._rows:
            row.status = statuses[row.status.name]
            row.button.setEnabled(True)
            row.show_idle()

    def done(self, result):
        # Covers both the Close button (accept) and the titlebar X (reject).
        if self._worker is not None:
            self._worker.stop()
            for signal, slot in (
                (self._worker.progress, self._on_progress),
                (self._worker.succeeded, self._finish_download),
                (self._worker.cancelled, self._finish_download),
                (self._worker.failed, self._on_failed),
            ):
                signal.disconnect(slot)
            # A signal that is already on its way still arrives: the slots
            # do nothing without a worker and an active row.
            self._worker = None
            self._active_row = None
        super().done(result)
