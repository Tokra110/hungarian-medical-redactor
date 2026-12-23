"""Guards: the window takes its texts, states, types and tasks from one source."""

import ast
import re

import pytest

from one_source import ROOT, app_files, docstrings, report, tree, where
from gui.queue_model import COLUMN_COUNT
from redactor import CUSTOM_TYPE, PLACEHOLDER_MAP, Stage

RULES = ROOT / "redactor.py"
I18N = ROOT / "gui" / "i18n.py"
THEME = ROOT / "gui" / "theme.py"
QUEUE_MODEL = ROOT / "gui" / "queue_model.py"
BACKGROUND = ROOT / "gui" / "background.py"
WINDOW = ROOT / "gui" / "main_window.py"
WORKER = ROOT / "gui" / "worker.py"
GUI = [path for path in app_files() if path.parent == ROOT / "gui"]

_TRANSLATORS = {"t", "tn", "text_in", "DownloadError"}  # they take a key
# Calls whose arguments a user can read.
_TEXT_CALLS = {
    "setText", "setToolTip", "setPlaceholderText", "setWindowTitle", "setTitle", "setFormat",
    "setStatusTip", "setWhatsThis", "setItemText", "setPlainText", "setHtml", "appendPlainText",
    "appendHtml", "insertPlainText", "addItem", "addItems", "addAction", "addMenu", "addButton",
    "setInformativeText", "setDetailedText", "emit", "set_labels", "_append_log",
    "QLabel", "QPushButton", "QToolButton", "QAction", "QMenu", "QCheckBox", "QRadioButton",
    "QGroupBox", "QLineEdit", "QPlainTextEdit", "QMessageBox", "muted_label", "warn", "confirm",
    "warning", "question", "information", "critical",
    "getOpenFileName", "getOpenFileNames", "getExistingDirectory", "getSaveFileName",
}  # fmt: skip


def _name(node) -> str:
    return getattr(node, "attr", None) or getattr(node, "id", "")


def _calls(module):
    return [node for node in ast.walk(module) if isinstance(node, ast.Call)]


def _is_logger(call: ast.Call) -> bool:
    return isinstance(call.func, ast.Attribute) and "logg" in _name(call.func.value).lower()


def _typed(node, skip=lambda call: False):
    """The strings with letters under a node, without what the translators take."""
    if isinstance(node, ast.Call) and (_name(node.func) in _TRANSLATORS or skip(node)):
        return
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        # "%v" is the number that Qt fills in.
        if re.search(r"[^\W\d_]", re.sub(r"%[vmp]", "", node.value)):
            yield node
    for child in ast.iter_child_nodes(node):
        yield from _typed(child, skip)


def text_problems(path, module) -> list[str]:
    found = {}
    for call in _calls(module):
        if _name(call.func) in _TEXT_CALLS and not _is_logger(call):
            for part in [*call.args, *(kw.value for kw in call.keywords)]:
                for node in _typed(part):
                    found[node.lineno, node.value] = True
    # A sentence can also reach a widget through a variable.
    if path.parent.name == "gui" and path not in (I18N, THEME):
        skip = docstrings(module)
        for node in _typed(module, _is_logger):
            if id(node) not in skip and re.search(r"[^\W\d_] +[^\W\d_]|[^\W\d_a-zA-Z]", node.value):
                found[node.lineno, node.value] = True
    return [f"{where(path, line)}: {text!r}" for line, text in found]


def literal_problems(path, module, words) -> list[str]:
    return [
        f"{where(path, node.lineno)}: {node.value!r}"
        for node in ast.walk(module)
        if isinstance(node, ast.Constant) and node.value in words
    ]


def thread_problems(path, module) -> list[str]:
    threads = {"QThread", "Thread", "QThreadPool", "QRunnable", "ThreadPoolExecutor", "Timer"}
    problems = []
    for node in ast.walk(module):
        names = {_name(node)}
        if isinstance(node, ast.ImportFrom):
            names = {alias.name for alias in node.names}
        problems += [f"{where(path, node.lineno)}: {name}" for name in names & threads]
        if path.parent == ROOT / "gui" and isinstance(node, ast.Call):
            owner = _name(getattr(node.func, "value", None))
            if _name(node.func) == "start" and owner != "_anim":
                problems.append(f"{where(path, node.lineno)}: {owner}.start()")
    return problems


# Functions of the window that set a text of their own, each with the reason.
_SET_TEXTS = {
    "set_labels": "_retranslate() calls it",
    "_build_lang_toggle": "HU and EN are the same in both languages",
    "_on_progress": "numbers",
    "_choose_output_folder": "the path of a folder",
    "_browse_manual_dir": "the path of a folder",
}
_BUILDERS = {"QLabel", "QPushButton", "QToolButton", "QAction", "QMenu", "muted_label"}


def place_problems(path, module) -> list[str]:
    """Texts that a language switch does not reach."""
    setters = {
        "setText", "setToolTip", "setPlaceholderText", "setWindowTitle", "setItemText",
        "setTitle", "setFormat",
    }  # fmt: skip
    problems = []
    for function, call in _by_function(module):
        if function in ("_retranslate", "_notify", *_SET_TEXTS) or function.startswith("_refresh_"):
            continue
        name = _name(call.func)
        translated = any(
            isinstance(node, ast.Call) and _name(node.func) in _TRANSLATORS
            for part in call.args
            for node in ast.walk(part)
        )
        if name in setters or (name in _BUILDERS and translated):
            problems.append(f"{where(path, call.lineno)}: {name}() in {function}()")
    return problems


def column_problems(path, module) -> list[str]:
    problems = []
    for node in ast.walk(module):
        if isinstance(node, ast.Constant) and type(node.value) is int:
            if node.value == COLUMN_COUNT:
                problems.append(f"{where(path, node.lineno)}: {node.value}")
        elif isinstance(node, ast.Call) and _name(node.func) == "range":
            if len(node.args) > 1 and isinstance(node.args[1], ast.Constant):
                problems.append(f"{where(path, node.lineno)}: {ast.unparse(node)}")
    return problems


def _by_function(module):
    """(name of the function around it, call) of every call."""
    for function in ast.walk(module):
        if isinstance(function, ast.FunctionDef):
            for call in _calls(function):
                yield function.name, call


def answer_problems(path, module) -> list[str]:
    allowed = {
        "appendPlainText": ("_notify", "_append_log"),
        "setText": ("_refresh_activity",),
        "_append_log": (),  # only the signal of a run calls it
    }
    problems = []
    for function, call in _by_function(module):
        name = _name(call.func)
        owner = _name(getattr(call.func, "value", None))
        if name == "setText" and owner != "activity_label":
            continue
        if name in allowed and function not in allowed[name]:
            problems.append(f"{where(path, call.lineno)}: {owner}.{name}() in {function}()")
    return problems


def manual_problems(path, module) -> list[str]:
    problems = []
    if path not in (WORKER, RULES):
        problems += [
            f"{where(path, call.lineno)}: manual_redact_folder()"
            for call in _calls(module)
            if _name(call.func) == "manual_redact_folder"
        ]
    asked = {
        id(inner)
        for branch in ast.walk(module)
        if isinstance(branch, ast.If)
        and isinstance(branch.test, ast.Call)
        and _name(branch.test.func) == "confirm"
        for statement in branch.body
        for inner in ast.walk(statement)
    }
    for call in _calls(module):
        if _name(call.func) == "ManualRedactionTask" and id(call) not in asked:
            dry = [kw.value for kw in call.keywords if kw.arg == "dry_run"]
            if not (dry and isinstance(dry[0], ast.Constant) and dry[0].value is True):
                problems.append(f"{where(path, call.lineno)}: real run without parts.confirm()")
    return problems


def event_problems(path, module) -> list[str]:
    problems = []
    for node in ast.walk(module):
        if isinstance(node, ast.ClassDef) and path != RULES and "FileEvent" in node.name:
            problems.append(f"{where(path, node.lineno)}: class {node.name}")
        elif isinstance(node, (ast.FunctionDef, ast.Lambda)):
            names = {arg.arg for arg in node.args.args}
            if {"stage", "counts"} <= names or {"path", "stage"} <= names:
                problems.append(f"{where(path, node.lineno)}: parts of the event as parameters")
        elif isinstance(node, ast.Assign) and "file_event" in map(_name, node.targets):
            if not (isinstance(node.value, ast.Call) and len(node.value.args) == 1):
                problems.append(f"{where(path, node.lineno)}: file_event with more than one value")
    return problems


def stage_problems(path, module):
    return literal_problems(path, module, {stage.value for stage in Stage})


def type_problems(path, module):
    return literal_problems(path, module, {*PLACEHOLDER_MAP, CUSTOM_TYPE})


def _all(check, files) -> list[str]:
    return [problem for path in files for problem in check(path, tree(path))]


def test_no_typed_text_reaches_the_user():
    """W3: every text of the window comes from gui/i18n.py."""
    report(_all(text_problems, [*GUI, ROOT / "main.py"]), 't("key") with a text in gui/i18n.py')


def test_the_language_switch_reaches_every_text():
    """W3: the code that builds the window sets no text."""
    report(place_problems(WINDOW, tree(WINDOW)), "_retranslate() or a _refresh_ function")


def test_the_number_of_columns_is_counted():
    """D7: the table of the columns gives their number."""
    report(_all(column_problems, [WINDOW, QUEUE_MODEL]), "gui.queue_model.COLUMN_COUNT")


def test_stage_names_are_only_in_the_enum():
    """D6: the states of a file are typed once."""
    module = tree(RULES)
    enum = next(n for n in module.body if isinstance(n, ast.ClassDef) and n.name == "Stage")
    module.body.remove(enum)
    others = [path for path in app_files() if path != RULES]
    report([*stage_problems(RULES, module), *_all(stage_problems, others)], "redactor.Stage")


def test_type_labels_are_only_in_the_rules():
    """D7: the types of personal data are typed in redactor.py, and grouped in the queue."""
    # gui/i18n.py has "TAJ" as a word for the user.
    others = [path for path in app_files() if path not in (RULES, QUEUE_MODEL, I18N)]
    problems = _all(type_problems, others)
    # In the queue model a label stands only in a set of a column.
    module = tree(QUEUE_MODEL)
    grouped = {id(item) for n in ast.walk(module) if isinstance(n, ast.Set) for item in n.elts}
    problems += [
        f"{where(QUEUE_MODEL, node.lineno)}: {node.value!r}"
        for node in ast.walk(module)
        if isinstance(node, ast.Constant)
        and node.value in {*PLACEHOLDER_MAP, CUSTOM_TYPE}
        and id(node) not in grouped
    ]
    report(problems, "redactor.PLACEHOLDER_MAP and redactor.CUSTOM_TYPE")


def test_work_beside_the_window_is_a_background_task():
    """B2: a thread that Qt can delete while it runs ends the whole program."""
    report(
        _all(thread_problems, [path for path in app_files() if path != BACKGROUND]),
        "a subclass of gui.background.BackgroundTask and its launch()",
    )


# Controls that a task does not switch off, each with the reason.
_WORKS_ALWAYS = {
    "add_files_btn": "a new file waits for the next run",
    "add_folder_btn": "a new file waits for the next run",
    "output_btn": "a run has its own copy of the output folder",
    "output_beside_action": "a run has its own copy of the output folder",
    "output_choose_action": "a run has its own copy of the output folder",
    "browse_btn": "it only fills in a field, and a task has its own copy",
    "model_chip": "it only shows the models or downloads missing ones",
}


def test_every_button_has_a_busy_rule(qapp, tmp_path, monkeypatch):
    """B3: _set_busy() knows each button and menu entry, or it is listed with a reason."""
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QAbstractButton

    from gui import settings
    from gui.main_window import MainWindow

    monkeypatch.setattr(settings, "CONFIG_PATH", tmp_path / "settings.json")
    monkeypatch.setenv("MEDICAL_REDACTOR_MODEL_DIR", str(tmp_path))
    window = MainWindow()
    known = [*window._off_when_busy, window.stop_btn]
    known += [getattr(window, name) for name in _WORKS_ALWAYS]
    # The language switch and the fold of the log change only the look.
    looks = ("langOption", "sectionToggle")
    names = {id(value): name for name, value in vars(window).items()}
    controls = [*window.findChildren(QAbstractButton), *window.findChildren(QAction)]
    problems = [
        f"gui/main_window.py: {names.get(id(control)) or control.text() or control}"
        for control in controls
        if control not in known
        and control.objectName() not in looks
        and not control.objectName().startswith("qt_")
        and control.metaObject().className() != "QTableCornerButton"
        # The entry that Qt makes for a menu itself.
        and not (isinstance(control, QAction) and control.menu())
    ]
    report(problems, "_off_when_busy, or _WORKS_ALWAYS in this test with a reason")


def test_only_set_busy_switches_controls():
    """B3: no second place decides what works during a task."""
    path = WINDOW
    problems = [
        f"{where(path, call.lineno)}: setEnabled() in {function}()"
        for function, call in _by_function(tree(path))
        # _stop() switches off only itself, for a second click.
        if _name(call.func) == "setEnabled" and function not in ("_set_busy", "_stop")
    ]
    report(problems, "MainWindow._set_busy()")


def test_answers_have_one_way():
    """B4, W4: an answer is shown in the window and written to its log."""
    report(_all(answer_problems, GUI), "MainWindow._notify(key), or _show_activity(key) in a run")


def test_manual_redaction_has_one_way_and_asks():
    """B1: files change only in the task, after the question."""
    report(_all(manual_problems, app_files()), "ManualRedactionTask, after parts.confirm()")


def test_file_event_has_one_shape():
    """D1: the event of the pipeline goes to the window as one object."""
    others = [path for path in app_files() if path != RULES]
    report(_all(event_problems, others), "redactor.FileEvent")


@pytest.mark.parametrize(
    "check, copy",
    [
        (text_problems, 'self.start_btn.setText("Start")'),
        (text_problems, 'self.log_line.emit(f"FATAL ERROR: {e}")'),
        (text_problems, 'text = "Choose a folder"\nlabel.setText(text)'),
        (text_problems, 'label.setText("név" if ready else t("missing"))'),
        (stage_problems, 'if row.status in ("queued", "failed"): pass'),
        (type_problems, 'box.addItems(["NAME", "TAJ"])'),
        (thread_problems, "class Worker(QThread): pass"),
        (thread_problems, "self.worker = QThread()"),
        (thread_problems, "self.worker.start()"),
        (thread_problems, "from threading import Thread"),
        (thread_problems, "class X(QtCore.QThread): pass"),
        (place_problems, 'def _build_ui(self): self.start_btn.setText(t("start"))'),
        (place_problems, 'def _build_ui(self): self.queue_title = QLabel(t("queue_title"))'),
        (column_problems, "for col in range(1, 7): pass"),
        (column_problems, "for col in range(1, 9): pass"),
        (answer_problems, 'def _start(self): self._append_log(t("notice_nothing"))'),
        (answer_problems, 'def _start(self): self.activity_label.setText(t("start"))'),
        (answer_problems, 'def _start(self): self.log_view.appendPlainText(t("start"))'),
        (manual_problems, "manual_redact_folder(folder, value, label)"),
        (manual_problems, "ManualRedactionTask(folder, value, label, dry_run=False)"),
        (event_problems, "class FileEventRow: pass"),
        (event_problems, "file_event = Signal(str, str, object, str)"),
        (event_problems, "def apply_event(self, path, stage, counts, error): pass"),
    ],
)
def test_guard_sees_a_copy(check, copy):
    """The guards above fail when an old copy comes back."""
    assert check(ROOT / "gui" / "copy.py", ast.parse(copy))
