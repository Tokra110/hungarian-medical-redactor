"""How the main window behaves: runs, manual redaction, files, language, close."""

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import redactor
from redactor import CUSTOM_TYPE, PLACEHOLDER_MAP, FileEvent, Stage

ROOT = Path(__file__).resolve().parents[1]
VALUE = "Teszt Elek"


@pytest.fixture
def window(qapp, tmp_path, monkeypatch):
    from gui import background, i18n, main_window, settings

    monkeypatch.setattr(settings, "CONFIG_PATH", tmp_path / "config" / "settings.json")
    monkeypatch.setattr(i18n, "_lang", "en")
    monkeypatch.setattr(main_window, "all_models_ready", lambda: True)
    monkeypatch.setattr(background, "quit_now", lambda *_: pytest.fail("quit"))
    window = main_window.MainWindow()
    yield window
    _wait_until(qapp, lambda: window.task is None)
    window.close()


def _wait_until(qapp, condition):
    end = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < end, "timeout"
        qapp.processEvents()


def _pdf(folder: Path, name: str = "lelet.pdf") -> Path:
    folder.mkdir(exist_ok=True)
    path = folder / name
    path.write_bytes(b"%PDF-1.4\n")
    return path


class SlowPipeline:
    """Stands in for redactor.process_pdfs. It works until the test lets it end."""

    def __init__(self):
        self.started, self.release = threading.Event(), threading.Event()
        self.stopped = False

    def __call__(self, paths, _output_dir, *, stop_event, on_file_event, **_):
        on_file_event(FileEvent(paths[0], Stage.CONVERTING))
        self.started.set()
        self.release.wait(10)
        self.stopped = stop_event.is_set()
        on_file_event(FileEvent(paths[0], Stage.REDACTING))
        on_file_event(FileEvent(paths[0], Stage.DONE, counts={"NAME": 1}))


@pytest.fixture
def slow_run(window, qapp, tmp_path, monkeypatch):
    pipeline = SlowPipeline()
    monkeypatch.setattr(redactor, "process_pdfs", pipeline)
    window._enqueue([str(_pdf(tmp_path / "in"))])
    window.start_btn.click()
    assert pipeline.started.wait(10)
    _wait_until(qapp, lambda: "lelet.pdf" in window.activity_label.text())
    yield pipeline
    pipeline.release.set()


# --- run and busy state ---


def test_run_switches_the_controls_and_shows_the_end(window, qapp, slow_run):
    for control in window._off_when_busy:
        assert not control.isEnabled()
    assert window.stop_btn.isEnabled()

    slow_run.release.set()
    _wait_until(qapp, lambda: window.task is None)
    for control in window._off_when_busy:
        assert control.isEnabled()
    assert not window.stop_btn.isEnabled()
    assert window.activity_label.text() == " "
    assert window.queue.data(window.queue.index(0, 2)) == "1"


def test_stop_stays_visible_until_the_end(window, qapp, slow_run):
    from gui.i18n import t

    window.stop_btn.click()
    assert not window.stop_btn.isEnabled()
    slow_run.release.set()
    texts = set()
    while window.task is not None:
        texts.add(window.activity_label.text())
        qapp.processEvents()
    assert texts == {t("activity_stopping")}
    assert slow_run.stopped


def test_fatal_error_is_shown_without_private_paths(window, qapp, tmp_path, monkeypatch):
    def broken(*_args, **_kwargs):
        raise RuntimeError("cannot write /srv/Minta Mária/out")

    monkeypatch.setattr(redactor, "process_pdfs", broken)
    window._enqueue([str(_pdf(tmp_path / "in"))])
    window.start_btn.click()
    _wait_until(qapp, lambda: window.task is None)

    text = window.activity_label.text()
    assert text.startswith("Processing stopped because of an error: cannot write")
    assert "Mária" not in text
    assert text in window.log_view.toPlainText()


@pytest.mark.parametrize("ready, key", [(False, "notice_models_missing"), (True, "notice_nothing")])
def test_start_answers_in_the_window(window, monkeypatch, ready, key):
    from gui import main_window
    from gui.i18n import t

    monkeypatch.setattr(main_window, "all_models_ready", lambda: ready)
    window.start_btn.click()
    assert window.activity_label.text() == t(key)
    assert t(key) in window.log_view.toPlainText()


# --- close ---


def test_close_during_a_run_waits_for_the_file(window, qapp, slow_run):
    from gui.i18n import t

    window.show()
    window.close()
    assert window.isVisible()
    assert window.activity_label.text() == t("activity_closing")

    slow_run.release.set()
    _wait_until(qapp, lambda: not window.isVisible())
    assert slow_run.stopped and window.task is None


def test_second_close_quits_at_once(window, slow_run, monkeypatch):
    from gui import background

    quits = []
    monkeypatch.setattr(background, "quit_now", lambda: quits.append(True))
    window.close()
    assert quits == []
    window.close()
    assert quits == [True]


def test_an_answer_does_not_hide_how_to_quit(window, qapp, slow_run, tmp_path):
    from gui.i18n import t

    window.stop_btn.click()
    window.dropEvent(_Drop(tmp_path))  # a folder without a PDF
    assert window.activity_label.text() == t("activity_stopping")
    assert t("notice_no_new") in window.log_view.toPlainText()
    window.close()
    window.dropEvent(_Drop(tmp_path))
    assert window.activity_label.text() == t("activity_closing")


def test_waiting_for_the_tasks_has_an_end(qapp):
    from gui.background import BackgroundTask

    release = threading.Event()

    class Hanging(BackgroundTask):
        def run(self):
            release.wait(10)

    task = Hanging()
    task.launch()
    begin = time.monotonic()
    assert not BackgroundTask.stop_and_wait_for_all(0.2)
    assert time.monotonic() - begin < 2
    assert task.stopping
    release.set()
    assert BackgroundTask.stop_and_wait_for_all(5)


_HANG_SCRIPT = """
import sys, time
import gui.background, gui.settings
from pathlib import Path
gui.settings.CONFIG_PATH = Path(sys.argv[1]) / "settings.json"
gui.background.BackgroundTask.stop_and_wait_for_all.__func__.__defaults__ = (0.2,)


class Hanging(gui.background.BackgroundTask):
    def run(self):
        time.sleep(30)


import diagnostics
diagnostics.configure_file_logging = lambda: None
import main
from PySide6.QtCore import QTimer


class Window(main.MainWindow):
    def show(self):
        super().show()
        Hanging().launch()
        QTimer.singleShot(50, self.close)


main.MainWindow = Window
sys.exit(main.run())
"""


def test_program_ends_when_a_task_hangs(tmp_path):
    begin = time.monotonic()
    done = _run_script(_HANG_SCRIPT, tmp_path)
    assert done.returncode == 0, done.stderr
    assert time.monotonic() - begin < 20
    assert "Destroyed while thread" not in done.stderr
    assert "Traceback" not in done.stderr, done.stderr


def _run_script(script, tmp_path, *args):
    env = {
        **os.environ,
        "QT_QPA_PLATFORM": "offscreen",
        "PYTHONPATH": str(ROOT),
        "PYTHONDONTWRITEBYTECODE": "1",
        "MEDICAL_REDACTOR_MODEL_DIR": str(tmp_path / "models"),
    }
    return subprocess.run(
        [sys.executable, "-c", script, *args, str(tmp_path)],
        env=env, capture_output=True, text=True, timeout=50,
    )  # fmt: skip


_CLOSE_SCRIPT = """
import sys, time
from pathlib import Path

folder = Path(sys.argv[2])
import gui.settings
gui.settings.CONFIG_PATH = folder / "settings.json"
import redactor
from redactor import FileEvent, Stage
from gui import main_window, models_dialog
from gui.app import create_app
from gui.background import BackgroundTask
from PySide6.QtCore import QTimer

app = create_app([])
window = main_window.MainWindow()
window.show()


def close_twice():
    window.close()
    window.close()


def slow_pipeline(paths, output_dir, *, stop_event, on_file_event, **_):
    on_file_event(FileEvent(paths[0], Stage.CONVERTING))
    time.sleep(0.6)
    on_file_event(FileEvent(paths[0], Stage.DONE, counts={"NAME": 1}))


def slow_download(spec, progress, should_cancel):
    time.sleep(0.6)
    raise models_dialog.DownloadCancelled()


if sys.argv[1] == "download":
    models_dialog.download_model = slow_download
    dialog = models_dialog.ModelsDialog(window)
    dialog.open()
    dialog._rows[0].button.click()
    QTimer.singleShot(100, dialog.reject)
    QTimer.singleShot(150, window.close)
else:
    main_window.all_models_ready = lambda: True
    redactor.process_pdfs = slow_pipeline
    pdf = folder / "lelet.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    window._enqueue([str(pdf)])
    window.start_btn.click()
    QTimer.singleShot(100, close_twice if sys.argv[1] == "twice" else window.close)
code = app.exec()
BackgroundTask.stop_and_wait_for_all()
print("normal end")
sys.exit(code)
"""


@pytest.mark.parametrize("case", ["run", "twice", "download"])
def test_program_ends_cleanly_when_closed_during_work(tmp_path, case):
    """Qt aborts the program when a running thread is deleted."""
    done = _run_script(_CLOSE_SCRIPT, tmp_path, case)
    assert done.returncode == 0, done.stderr
    assert "Destroyed while thread" not in done.stderr
    assert "Traceback" not in done.stderr, done.stderr
    assert ("normal end" in done.stdout) == (case != "twice")


# --- two runs ---


def test_second_run_keeps_the_output_of_another_file(window, qapp, tmp_path, monkeypatch):
    """Two PDF files want the same output name, and the first one fails at first."""
    from conftest import EmptyNerPipeline, FakeConverter

    first, second = _pdf(tmp_path / "one"), _pdf(tmp_path / "two")
    broken = {str(first)}

    class Converter:
        def convert(self, path):
            if str(path) in broken:
                raise RuntimeError("invented failure")
            return FakeConverter(f"Lelet: {Path(path).parent.name}").convert(path)

    monkeypatch.setattr(redactor, "build_docling_converter", Converter)
    monkeypatch.setattr(redactor, "load_ner_model", EmptyNerPipeline)
    window._output_mode, window._output_dir = "folder", str(tmp_path / "out")
    window._enqueue([str(first), str(second)])
    window.start_btn.click()
    _wait_until(qapp, lambda: window.task is None)
    assert window.queue.pending_paths() == [str(first)]

    broken.clear()
    window.start_btn.click()
    _wait_until(qapp, lambda: window.task is None)
    assert window.queue.pending_paths() == []
    texts = [path.read_text(encoding="utf-8") for path in (tmp_path / "out").glob("*.md")]
    assert sorted(texts) == ["Lelet: one", "Lelet: two"]


# --- files ---


class _Drop:
    def __init__(self, *paths):
        from PySide6.QtCore import QMimeData, QUrl

        self._data = QMimeData()
        self._data.setUrls([QUrl.fromLocalFile(str(path)) for path in paths])

    def mimeData(self):
        return self._data

    def acceptProposedAction(self):
        pass


def test_folder_and_drop_take_a_pdf_in_capitals(window, tmp_path, monkeypatch):
    from gui import main_window

    first, second = _pdf(tmp_path / "one", "A.PDF"), _pdf(tmp_path / "two", "B.PDF")
    monkeypatch.setattr(
        main_window.QFileDialog, "getExistingDirectory", lambda *_: str(first.parent)
    )
    window.add_folder_btn.click()
    window.dropEvent(_Drop(second.parent))
    assert window.queue.pending_paths() == [str(first), str(second)]
    assert window.count_label.text() == "2 files"


def test_folder_without_a_pdf_gives_an_answer(window, tmp_path):
    from gui.i18n import t

    window.dropEvent(_Drop(tmp_path))
    assert window.activity_label.text() == t("notice_no_new")


def test_file_dialog_uses_the_pdf_patterns(window, monkeypatch):
    from gui import main_window

    asked = []
    monkeypatch.setattr(
        main_window.QFileDialog, "getOpenFileNames", lambda *args: asked.append(args) or ([], "")
    )
    window.add_files_btn.click()
    assert redactor.PDF_PATTERNS in asked[0][-1]


def test_selected_row_is_removed_from_the_menu(window, tmp_path):
    window._enqueue([str(_pdf(tmp_path / "in", name)) for name in ("a.pdf", "b.pdf")])
    window.table.selectRow(0)
    window.remove_action.trigger()
    assert [Path(path).name for path in window.queue.pending_paths()] == ["b.pdf"]


# --- output ---


def test_output_menu_marks_the_present_choice(window, tmp_path, monkeypatch):
    from gui import main_window, settings

    answers = ["", str(tmp_path / "Kimenet")]
    monkeypatch.setattr(
        main_window.QFileDialog, "getExistingDirectory", lambda *_: answers.pop(0)
    )
    beside, choose = window.output_beside_action, window.output_choose_action
    assert (beside.isChecked(), choose.isChecked()) == (True, False)
    choose.trigger()  # cancelled
    assert (beside.isChecked(), choose.isChecked()) == (True, False)
    choose.trigger()
    assert (beside.isChecked(), choose.isChecked()) == (False, True)
    assert window.output_btn.text() == "Output: Kimenet"
    assert settings.get_output() == (settings.OUTPUT_FOLDER, str(tmp_path / "Kimenet"))
    beside.trigger()
    assert (beside.isChecked(), choose.isChecked()) == (True, False)
    assert settings.get_output()[0] == settings.OUTPUT_BESIDE


# --- manual redaction ---


@pytest.fixture
def exported(tmp_path):
    folder = tmp_path / "out"
    folder.mkdir()
    (folder / "lelet.md").write_text(f"Beteg: {VALUE}\n{VALUE}\n", encoding="utf-8")
    return folder


def _manual(window, qapp, folder, value=VALUE):
    window.manual_value.setText(value)
    window.manual_dir.setText(str(folder))
    window.manual_run_btn.click()
    if window.task is not None:
        assert not window.start_btn.isEnabled() and not window.stop_btn.isEnabled()
    _wait_until(qapp, lambda: window.task is None)


@pytest.mark.parametrize("lang", ["hu", "en"])
@pytest.mark.parametrize("answer", [True, False])
def test_manual_redaction_asks_first(window, qapp, exported, monkeypatch, lang, answer):
    from gui import parts
    from gui.i18n import t

    window._set_language(lang)
    asked = []
    monkeypatch.setattr(parts, "confirm", lambda _p, *texts: asked.append(texts) or answer)
    before = (exported / "lelet.md").read_text(encoding="utf-8")
    _manual(window, qapp, exported)

    assert asked == [
        (t("manual_title"), t("manual_confirm", count=2, files=1), t("manual_replace"), t("cancel"))
    ]
    after = (exported / "lelet.md").read_text(encoding="utf-8")
    if answer:
        assert VALUE not in after and redactor.placeholder("NAME") in after
        assert window.activity_label.text() == t("notice_manual_done", count=2, files=1)
        assert window.manual_value.text() == ""
    else:
        assert after == before
        assert window.activity_label.text() == " "
        assert window.manual_value.text() == VALUE


def test_next_value_stays_in_the_field(window, qapp, exported, monkeypatch):
    from gui import parts

    def confirm(*_):
        window.manual_value.setText("Minta Mária")
        return True

    monkeypatch.setattr(parts, "confirm", confirm)
    _manual(window, qapp, exported)
    assert window.manual_value.text() == "Minta Mária"


def test_manual_redaction_without_a_hit_does_not_ask(window, qapp, exported, monkeypatch):
    from gui import parts
    from gui.i18n import t

    monkeypatch.setattr(parts, "confirm", lambda *_: pytest.fail("asked"))
    _manual(window, qapp, exported, "Balogh Ilona")
    assert window.activity_label.text() == t("notice_manual_none")


def test_manual_redaction_shows_an_error(window, qapp, exported, monkeypatch):
    def broken(*_args, **_kwargs):
        raise OSError("disk is full")

    monkeypatch.setattr(redactor, "manual_redact_folder", broken)
    _manual(window, qapp, exported)
    assert window.activity_label.text() == "Manual redaction failed: disk is full"
    assert window.start_btn.isEnabled()


def test_manual_redaction_needs_a_value_and_a_folder(window, qapp, exported):
    from gui.i18n import t

    _manual(window, qapp, exported, " ")
    assert window.activity_label.text() == t("notice_enter_value")
    _manual(window, qapp, exported / "missing")
    assert window.activity_label.text() == t("notice_pick_folder")


def test_type_list_has_every_type_and_keeps_the_choice(window):
    from gui.i18n import t

    box = window.manual_type
    labels = [*PLACEHOLDER_MAP, CUSTOM_TYPE]
    assert [box.itemData(i) for i in range(box.count())] == labels
    for label in labels:
        assert f"• {t(f'type_{label}')}: {redactor.placeholder(label)}" in box.toolTip()
    box.setCurrentIndex(box.findData("PHONE"))
    window._set_language("hu")
    assert box.currentData() == "PHONE"
    assert box.currentText() == "telefonszám"


# --- language ---


def _visible_texts(window) -> dict[str, str]:
    """Every text and tooltip of the window, with the place where it stands."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QAbstractButton, QComboBox, QLabel, QLineEdit, QWidget

    texts = {"window": window.windowTitle()}
    for i, widget in enumerate(window.findChildren(QWidget)):
        place = f"{type(widget).__name__} {i}"
        texts[f"{place} tip"] = widget.toolTip()
        if isinstance(widget, (QAbstractButton, QLabel)):
            texts[place] = widget.text()
        elif isinstance(widget, QLineEdit):
            texts[place] = widget.placeholderText()
        elif isinstance(widget, QComboBox):
            texts |= {f"{place} item {n}": widget.itemText(n) for n in range(widget.count())}
    for i, action in enumerate(window.findChildren(QAction)):
        texts[f"action {i}"] = action.text()
    model = window.queue
    for col in range(model.columnCount()):
        texts[f"column {col}"] = model.headerData(col, Qt.Horizontal)
        texts[f"cell {col}"] = model.data(model.index(0, col))
    return {place: text for place, text in texts.items() if any(c.isalpha() for c in text)}


def test_language_switch_changes_every_text(window, tmp_path):
    window._enqueue([str(_pdf(tmp_path / "in"))])
    window._notify("notice_nothing")
    english = _visible_texts(window)
    window._set_language("hu")
    hungarian = _visible_texts(window)

    assert len(english) > 50 and english.keys() == hungarian.keys()
    same = {text for place, text in english.items() if hungarian[place] == text}
    # A file name, the example name, the language codes and TAJ.
    assert same == {"lelet.pdf", "Kiss Pál", "HU", "EN", "TAJ"}


def test_version_is_in_the_header(window):
    import app_info

    assert app_info.VERSION in window.app_title.toolTip()
