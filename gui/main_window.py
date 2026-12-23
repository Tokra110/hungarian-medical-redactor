"""Main window: queue-first UI. Drag PDFs in, watch per-file results.

The code that builds a widget sets no text: `_retranslate()` sets them all, at
the start and after a language switch, so the switch cannot forget one.
"""

from pathlib import Path
from typing import Callable

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt
from PySide6.QtGui import QAction, QActionGroup, QIcon
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QTableView,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

import app_info
from gui import background, i18n, parts, settings, theme
from gui.background import BackgroundTask
from gui.i18n import t, tn
from gui.models_dialog import ModelsDialog, all_models_ready
from gui.queue_model import COLUMN_COUNT, QueueModel, table_tooltip
from gui.worker import ManualRedactionTask, RedactionWorker
from log_privacy import sanitize_log
from redactor import CUSTOM_TYPE, FIRST_PERSON, PDF_PATTERNS, PLACEHOLDER_MAP
from redactor import FileEvent, Stage, placeholder

_STAGE_ACTIVITY = {
    Stage.CONVERTING: "activity_converting",
    Stage.REDACTING: "activity_redacting",
}


def _type_word(label: str) -> str:
    return t(f"type_{label}")


class CollapsibleSection(QWidget):
    """A toggle strip that smoothly expands/collapses its content."""

    def __init__(self, content: QWidget, expanded_height: int | None = None, parent=None):
        super().__init__(parent)
        self._expanded_height = expanded_height
        layout = QVBoxLayout(self)
        layout.setContentsMargins(*theme.PAD_NONE)
        layout.setSpacing(theme.GAP_XS)

        self._toggle = QToolButton()
        self._toggle.setObjectName("sectionToggle")
        self._toggle.setCheckable(True)
        self._toggle.setChecked(False)
        self._toggle.setArrowType(Qt.RightArrow)
        self._toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self._toggle.setCursor(Qt.PointingHandCursor)
        self._toggle.toggled.connect(self._on_toggled)

        self._content = content
        self._content.setMinimumHeight(0)
        self._content.setMaximumHeight(0)

        self._anim = QPropertyAnimation(self._content, b"maximumHeight", self)
        self._anim.setDuration(theme.ANIMATION_MS)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.finished.connect(self._after_anim)

        layout.addWidget(self._toggle)
        layout.addWidget(self._content)

    def set_labels(self, title: str, hint: str):
        self._toggle.setText(f"{title}  ·  {hint}")

    def _on_toggled(self, checked: bool):
        self._toggle.setArrowType(Qt.DownArrow if checked else Qt.RightArrow)
        expanded = self._expanded_height or self._content.sizeHint().height()
        self._anim.stop()
        if not checked:
            self._content.setMinimumHeight(0)
        self._anim.setStartValue(min(self._content.height(), expanded) if not checked else 0)
        self._anim.setEndValue(expanded if checked else 0)
        self._anim.start()

    def _after_anim(self):
        if self._toggle.isChecked():
            self._content.setMaximumHeight(self._expanded_height or 16777215)
            if self._expanded_height:
                self._content.setMinimumHeight(self._expanded_height)


class MainWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("rootWindow")
        self.resize(*theme.WINDOW_SIZE)
        self.setAcceptDrops(True)

        self.queue = QueueModel(self)
        self.task: RedactionWorker | ManualRedactionTask | None = None
        # Output file -> its PDF, so that no later run overwrites the output of
        # another file. A run fills it in.
        self._written: dict[str, str] = {}
        self._closing = False  # the user closed the window
        self._activity: tuple[str, dict] | None = None  # text key and its values
        # Label, field, text key of the label, and what gives the tooltip.
        self._form_rows: list[tuple[QLabel, QWidget, str, Callable[[], str]]] = []

        i18n.set_language(settings.get_language())
        self._output_mode, self._output_dir = settings.get_output()

        self._build_ui()
        # Each control that must not work during a task, in one list.
        self._off_when_busy = [
            self.start_btn, self.clear_btn, self.remove_action, self.manual_run_btn,
        ]  # fmt: skip
        self._set_busy(False)
        self._retranslate()

    # --- UI construction ---

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(*theme.PAD_NONE)
        outer.setSpacing(theme.GAP_NONE)

        band = QFrame()
        band.setObjectName("headerBand")
        band_layout = QHBoxLayout(band)
        band_layout.setContentsMargins(*theme.PAD_HEADER)
        band_layout.setSpacing(theme.GAP_L)
        icon_label = QLabel()
        icon = QIcon(str(app_info.ICON_PATH))
        icon_label.setPixmap(icon.pixmap(theme.HEADER_ICON, theme.HEADER_ICON))
        band_layout.addWidget(icon_label)
        self.app_title = QLabel()
        self.app_title.setObjectName("appTitle")
        band_layout.addWidget(self.app_title)
        band_layout.addStretch()
        band_layout.addWidget(self._build_lang_toggle())
        self.model_chip = QPushButton()
        self.model_chip.setCursor(Qt.PointingHandCursor)
        self.model_chip.clicked.connect(self._open_models_dialog)
        band_layout.addWidget(self.model_chip)
        outer.addWidget(band)

        content = QWidget()
        root = QVBoxLayout(content)
        root.setContentsMargins(*theme.PAD_PAGE)
        root.setSpacing(theme.GAP_L)
        outer.addWidget(content, stretch=1)

        self.missing_banner = QLabel()
        self.missing_banner.setObjectName("missingBanner")
        self.missing_banner.setWordWrap(True)
        self.missing_banner.setVisible(False)
        root.addWidget(self.missing_banner)

        queue_card, card_outer = parts.card(padding=theme.PAD_NONE, spacing=theme.GAP_NONE)

        body = QWidget()
        queue_layout = QVBoxLayout(body)
        queue_layout.setContentsMargins(*theme.PAD_CARD)
        queue_layout.setSpacing(theme.GAP)

        self.queue_title = QLabel()
        self.count_label = parts.muted_label()
        head = parts.title_row(self.queue_title)
        head.addStretch()
        head.addWidget(self.count_label)
        queue_layout.addLayout(head)

        toolbar = QHBoxLayout()
        self.add_files_btn = QPushButton()
        self.add_files_btn.clicked.connect(self._add_files)
        self.add_folder_btn = QPushButton()
        self.add_folder_btn.clicked.connect(self._add_folder)
        self.clear_btn = QPushButton()
        self.clear_btn.clicked.connect(self._clear_queue)
        self.drop_hint = parts.muted_label()
        toolbar.addWidget(self.add_files_btn)
        toolbar.addWidget(self.add_folder_btn)
        toolbar.addWidget(self.clear_btn)
        toolbar.addStretch()
        toolbar.addWidget(self.drop_hint)
        queue_layout.addLayout(toolbar)

        self.table = QTableView()
        self.table.setModel(self.queue)
        self.table.setSelectionBehavior(QTableView.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(theme.ROW_HEIGHT)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.Stretch)
        for col in range(1, COLUMN_COUNT):
            hdr.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._table_menu)
        self.row_menu = QMenu(self)
        self.remove_action = QAction(self.row_menu)
        self.remove_action.triggered.connect(self._remove_selected_rows)
        self.row_menu.addAction(self.remove_action)
        queue_layout.addWidget(self.table, stretch=1)
        card_outer.addWidget(body, stretch=1)

        footer_frame = QFrame()
        footer_frame.setObjectName("cardFooter")
        footer_layout = QVBoxLayout(footer_frame)
        footer_layout.setContentsMargins(*theme.PAD_CARD_FOOTER)
        footer_layout.setSpacing(theme.GAP_S)

        footer = QHBoxLayout()
        self.start_btn = QPushButton()
        self.start_btn.setObjectName("startButton")
        self.start_btn.clicked.connect(self._start)
        self.stop_btn = QPushButton()
        self.stop_btn.clicked.connect(self._stop)
        self.output_btn = QToolButton()
        self.output_btn.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(self.output_btn)
        output_group = QActionGroup(self)  # exclusive: one check mark
        self.output_beside_action = QAction(output_group)
        self.output_beside_action.triggered.connect(self._set_output_beside)
        self.output_choose_action = QAction(output_group)
        self.output_choose_action.triggered.connect(self._choose_output_folder)
        for action in output_group.actions():
            action.setCheckable(True)
            menu.addAction(action)
        self.output_btn.setMenu(menu)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(theme.PROGRESS_HEIGHT)
        self.progress_label = parts.muted_label()
        footer.addWidget(self.start_btn)
        footer.addWidget(self.stop_btn)
        footer.addWidget(self.output_btn)
        footer.addWidget(self.progress, stretch=1)
        footer.addWidget(self.progress_label)
        footer_layout.addLayout(footer)

        self.activity_label = parts.muted_label()
        self.activity_label.setWordWrap(True)  # the detail of an error can be long
        footer_layout.addWidget(self.activity_label)
        card_outer.addWidget(footer_frame)
        root.addWidget(queue_card, stretch=1)

        root.addWidget(self._build_manual_card())

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_section = CollapsibleSection(self.log_view, expanded_height=theme.LOG_HEIGHT)
        root.addWidget(self.log_section)

    def _build_lang_toggle(self) -> QWidget:
        """Segmented HU | EN switch that flips the whole UI language."""
        wrap = QFrame()
        wrap.setObjectName("langToggle")
        row = QHBoxLayout(wrap)
        row.setContentsMargins(*theme.PAD_TOGGLE)
        row.setSpacing(theme.GAP_NONE)
        self._lang_group = QButtonGroup(self)
        self._lang_group.setExclusive(True)
        for lang in i18n.LANGUAGES:
            btn = QToolButton()
            btn.setObjectName("langOption")
            btn.setText(lang.upper())  # the same in both languages
            btn.setCheckable(True)
            btn.setChecked(lang == i18n.get_language())
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _=False, code=lang: self._set_language(code))
            self._lang_group.addButton(btn)
            row.addWidget(btn)
        return wrap

    def _build_manual_card(self) -> QWidget:
        card, layout = parts.card("tintedCard")

        self.manual_title = QLabel()
        self.manual_hint = parts.muted_label()
        head = parts.title_row(self.manual_title, self.manual_hint)
        head.addStretch()
        layout.addLayout(head)

        grid = QGridLayout()
        grid.setHorizontalSpacing(theme.GAP)
        grid.setVerticalSpacing(theme.GAP_S)

        self.manual_value = QLineEdit()
        self._add_form_row(
            grid, 0, 0, self.manual_value, "manual_value_label",
            lambda: t("manual_value_tip", example=t("manual_example")),
        )  # fmt: skip
        self.manual_type = QComboBox()
        for label in (*PLACEHOLDER_MAP, CUSTOM_TYPE):
            self.manual_type.addItem("", label)
        self._add_form_row(
            grid, 0, 2, self.manual_type, "manual_type_label", self._manual_type_tip
        )
        self.manual_dir = QLineEdit(self._output_dir)
        self._add_form_row(
            grid, 1, 0, self.manual_dir, "manual_folder_label", lambda: t("manual_folder_tip")
        )
        self.browse_btn = QPushButton()
        self.browse_btn.clicked.connect(self._browse_manual_dir)
        grid.addWidget(self.browse_btn, 1, 2)
        self.manual_run_btn = QPushButton()
        self.manual_run_btn.clicked.connect(self._manual_redact)
        grid.addWidget(self.manual_run_btn, 1, 3)

        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        return card

    def _add_form_row(
        self,
        grid: QGridLayout,
        row: int,
        column: int,
        field: QWidget,
        label_key: str,
        tip: Callable[[], str],
    ):
        label = QLabel()
        grid.addWidget(label, row, column)
        grid.addWidget(field, row, column + 1)
        self._form_rows.append((label, field, label_key, tip))

    def _manual_type_tip(self) -> str:
        labels = [self.manual_type.itemData(i) for i in range(self.manual_type.count())]
        lines = [f"• {_type_word(label)}: {placeholder(label)}" for label in labels]
        return t("manual_type_tip", types="\n".join(lines))

    # --- model status chip ---

    def _refresh_model_chip(self):
        ready = all_models_ready()
        self.model_chip.setText(t("chip_ready") if ready else t("chip_missing"))
        parts.set_state_chip(self.model_chip, ready)
        self.missing_banner.setVisible(not ready)

    def _open_models_dialog(self):
        ModelsDialog(self).exec()
        self._refresh_model_chip()

    # --- language ---

    def _set_language(self, lang: str):
        if lang == i18n.get_language():
            return
        i18n.set_language(lang)
        settings.set_language(lang)
        self._retranslate()

    def _retranslate(self):
        """The one place that gives the widgets their texts and tooltips."""
        self.setWindowTitle(t("app_title"))
        self.app_title.setText(t("app_title"))
        self.app_title.setToolTip(t("version_tip", version=app_info.VERSION))
        for btn in self._lang_group.buttons():
            btn.setToolTip(t("lang_tooltip"))
        self.model_chip.setToolTip(t("chip_tooltip"))
        self.missing_banner.setText(t("banner_missing"))

        self.queue_title.setText(t("queue_title"))
        self.add_files_btn.setText(t("add_files"))
        self.add_folder_btn.setText(t("add_folder"))
        self.add_folder_btn.setToolTip(t("add_folder_tooltip"))
        self.clear_btn.setText(t("clear"))
        self.clear_btn.setToolTip(t("clear_tooltip"))
        self.drop_hint.setText(t("drop_hint"))
        self.table.setToolTip(table_tooltip())
        self.remove_action.setText(t("remove_from_queue"))

        self.start_btn.setText(t("start"))
        types = ", ".join(_type_word(label) for label in PLACEHOLDER_MAP)
        self.start_btn.setToolTip(t("start_tooltip", types=types, person=FIRST_PERSON))
        self.stop_btn.setText(t("stop"))
        self.stop_btn.setToolTip(t("stop_tooltip"))
        self.output_beside_action.setText(t("output_beside"))
        self.output_choose_action.setText(t("output_choose"))

        self.manual_title.setText(t("manual_title"))
        self.manual_title.setToolTip(t("manual_section_tip"))
        self.manual_hint.setText(t("manual_hint"))
        self.manual_hint.setToolTip(t("manual_section_tip"))
        for i in range(self.manual_type.count()):
            self.manual_type.setItemText(i, _type_word(self.manual_type.itemData(i)))
        for label, field, label_key, tip in self._form_rows:
            label.setText(t(label_key))
            label.setToolTip(tip())
            field.setToolTip(tip())
        self.manual_value.setPlaceholderText(t("manual_example"))
        self.manual_dir.setPlaceholderText(t("exported_folder"))
        self.browse_btn.setText(t("browse"))
        self.manual_run_btn.setText(t("manual_run"))
        self.manual_run_btn.setToolTip(t("manual_run_tooltip"))

        self.log_section.set_labels(t("log_title"), t("log_hint"))

        self.queue.retranslate()
        self._refresh_model_chip()
        self._refresh_count_label()
        self._refresh_output_button()
        self._refresh_activity()

    # --- answers to the user ---

    def _show_activity(self, key: str | None, **params):
        """The line under the progress bar. None empties it."""
        self._activity = (key, params) if key else None
        self._refresh_activity()

    def _refresh_activity(self):
        text = " "  # keeps the height of the empty line
        if self._activity:
            key, params = self._activity
            text = t(key, **params)
        self.activity_label.setText(text)

    def _notify(self, key: str, **params):
        """The one way to answer a click: in the window, and in its log."""
        # "Stopping" and "close once more to quit" stay until the end.
        if self.task is None or not self.task.stopping:
            self._show_activity(key, **params)
        self.log_view.appendPlainText(sanitize_log(t(key, **params)))

    def _append_log(self, msg: str):
        """A line of the run. The pipeline has translated it already."""
        self.log_view.appendPlainText(sanitize_log(msg))

    # --- queue building ---

    def _add_files(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            t("add_files"),
            settings.get_last_dir(),
            t("dlg_pdf_filter", patterns=PDF_PATTERNS),
        )
        if paths:
            settings.remember_dir(str(Path(paths[0]).parent))
            self._enqueue(paths)

    def _add_folder(self):
        folder = QFileDialog.getExistingDirectory(
            self, t("dlg_add_folder"), settings.get_last_dir()
        )
        if folder:
            settings.remember_dir(folder)
            self._enqueue([folder])

    def _enqueue(self, paths: list[str]):
        """Files and folders: the queue takes the PDF files."""
        added = self.queue.add_paths(paths)
        self._refresh_count_label()
        if added == 0:
            self._notify("notice_no_new")

    def _clear_queue(self):
        self.queue.clear()
        self._refresh_count_label()

    def _refresh_count_label(self):
        n = self.queue.row_count_total()
        self.count_label.setText(t("count_empty") if n == 0 else tn("count_files", n))

    def _selected_rows(self) -> list[int]:
        return [index.row() for index in self.table.selectionModel().selectedRows()]

    def _table_menu(self, pos):
        if self._selected_rows():
            self.row_menu.popup(self.table.viewport().mapToGlobal(pos))

    def _remove_selected_rows(self):
        self.queue.remove_rows(self._selected_rows())
        self._refresh_count_label()

    # --- drag and drop ---

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        self._enqueue([url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()])
        event.acceptProposedAction()

    # --- output selection ---

    def _target_folder(self) -> str | None:
        """The chosen output folder, or None for "beside the originals"."""
        if self._output_mode == settings.OUTPUT_FOLDER and self._output_dir:
            return self._output_dir
        return None

    def _set_output_beside(self):
        self._output_mode = settings.OUTPUT_BESIDE
        settings.set_output(self._output_mode)
        self._refresh_output_button()

    def _choose_output_folder(self):
        folder = QFileDialog.getExistingDirectory(
            self, t("dlg_output_folder"), settings.get_last_dir()
        )
        if folder:
            self._output_mode = settings.OUTPUT_FOLDER
            self._output_dir = folder
            settings.set_output(self._output_mode, folder)
            if not self.manual_dir.text():
                self.manual_dir.setText(folder)
        # Also after a cancel: the click has moved the check mark already.
        self._refresh_output_button()

    def _refresh_output_button(self):
        beside, choose = t("output_beside"), t("output_choose")
        explain = t("output_tooltip", beside=beside, choose=choose)
        folder = self._target_folder()
        if folder:
            self.output_btn.setText(t("output_btn", where=Path(folder).name or folder))
            self.output_btn.setToolTip(f"{folder}\n\n{explain}")
        else:
            # The menu entry, now in the middle of a sentence.
            self.output_btn.setText(t("output_btn", where=beside[0].lower() + beside[1:]))
            self.output_btn.setToolTip(explain)
        self.output_choose_action.setChecked(folder is not None)
        self.output_beside_action.setChecked(folder is None)

    # --- background work: one task at a time ---

    def _set_busy(self, busy: bool):
        for control in self._off_when_busy:
            control.setEnabled(not busy)
        # A manual redaction has no point where it could stop.
        self.stop_btn.setEnabled(busy and isinstance(self.task, RedactionWorker))

    def _launch(self, task: BackgroundTask, on_ended: Callable[[], None]):
        self.task = task
        task.finished.connect(on_ended)
        self._set_busy(True)
        task.launch()

    def _end_task(self) -> BackgroundTask:
        task, self.task = self.task, None
        self._set_busy(False)
        self._show_activity(None)
        return task

    def closeEvent(self, event):
        if self.task is None:
            self._closing = True
            event.accept()
            return
        event.ignore()
        if self._closing:
            background.quit_now()
            return
        self._closing = True
        self._stop()
        self._show_activity("activity_closing")

    # --- run control ---

    def _start(self):
        if not all_models_ready():
            self._notify("notice_models_missing")
            return
        paths = self.queue.pending_paths()
        if not paths:
            self._notify("notice_nothing")
            return

        worker = RedactionWorker(paths, self._target_folder(), self._written)
        worker.file_event.connect(self._on_file_event)
        worker.log_line.connect(self._append_log)
        worker.progress_changed.connect(self._on_progress)

        self._on_progress(0, len(paths))
        self._show_activity(None)
        self.log_view.clear()
        self._launch(worker, self._on_run_ended)

    def _stop(self):
        self.task.stop()
        self.stop_btn.setEnabled(False)
        self._show_activity("activity_stopping")

    def _on_file_event(self, event: FileEvent):
        self.queue.apply_event(event)
        activity = _STAGE_ACTIVITY.get(event.stage)
        # "Stopping" and "closing" stay until the end.
        if activity and self.task and not self.task.stopping:
            self._show_activity(activity, name=Path(event.path).name)

    def _on_progress(self, current: int, total: int):
        self.progress.setMaximum(total)
        self.progress.setValue(current)
        self.progress_label.setText(f"{current} / {total}")

    def _on_run_ended(self):
        task = self._end_task()
        if self._closing:
            self.close()
        elif task.error is not None:
            self._notify("run_fatal", detail=task.error)

    # --- manual redact ---

    def _browse_manual_dir(self):
        folder = QFileDialog.getExistingDirectory(
            self, t("exported_folder"), settings.get_last_dir()
        )
        if folder:
            self.manual_dir.setText(folder)
            settings.remember_dir(folder)

    def _manual_redact(self):
        value = self.manual_value.text().strip()
        folder = self.manual_dir.text().strip()
        if not value:
            self._notify("notice_enter_value")
            return
        if not folder or not Path(folder).is_dir():
            self._notify("notice_pick_folder")
            return
        label = self.manual_type.currentData()
        self._launch_manual(ManualRedactionTask(folder, value, label, dry_run=True))

    def _launch_manual(self, task: ManualRedactionTask):
        self._show_activity("activity_manual")
        self._launch(task, self._on_manual_ended)

    def _on_manual_ended(self):
        task = self._end_task()
        count, files = task.result
        if self._closing:
            self.close()
        elif task.error is not None:
            self._notify("notice_manual_failed", detail=task.error)
        elif count == 0:
            self._notify("notice_manual_none")
        elif task.dry_run:
            if parts.confirm(
                self,
                t("manual_title"),
                t("manual_confirm", count=count, files=files),
                t("manual_replace"),
                t("cancel"),
            ):
                self._launch_manual(
                    ManualRedactionTask(
                        task.folder,
                        task.value,
                        task.label,
                        dry_run=False,
                        written=self._written,
                    )
                )
        else:
            self._notify("notice_manual_done", count=count, files=files)
            # The user can have typed the next value in the meantime.
            if self.manual_value.text().strip() == task.value:
                self.manual_value.clear()
