"""Guards: the lines of a run have one source, and they carry no private name."""

import ast
import logging
import re
import threading
from types import SimpleNamespace

import pytest
from conftest import EmptyNerPipeline, FakeConversion
from one_source import ROOT, app_files, report, strings, tree, where

import log_privacy
import redactor
from diagnostics import _SanitizingFormatter
from gui import i18n
from log_privacy import sanitize_log

USE = "a run_* text in gui/i18n.py, shown with _say(log, key) of redactor.py"
TEXTS = i18n._STRINGS


@pytest.fixture(autouse=True)
def clean_start(monkeypatch):
    """No remembered names, and a language that differs from that of the log file."""
    monkeypatch.setattr(log_privacy, "_remembered", {})
    monkeypatch.setattr(log_privacy, "_rules", ())
    monkeypatch.setattr(i18n, "_lang", "hu")


# --- Only keys, no typed text ---


def _call_name(node) -> str:
    if not isinstance(node, ast.Call):
        return ""
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        owner = node.func.value
        owner = getattr(owner, "attr", getattr(owner, "id", ""))
        return f"{owner}.{node.func.attr}" if node.func.attr == "emit" else node.func.attr
    return ""


def _is_key(node) -> bool:
    """A key that exists, or a choice between two of them."""
    if isinstance(node, ast.IfExp):
        return _is_key(node.body) and _is_key(node.orelse)
    return isinstance(node, ast.Constant) and node.value in TEXTS


def _has_words(node) -> bool:
    return any(
        isinstance(part, ast.JoinedStr)
        or (isinstance(part, ast.Constant) and isinstance(part.value, str)
            and re.search(r"[^\W\d_]", part.value))
        for part in ast.walk(node)
    )


def _line_problem(call: ast.Call) -> str | None:
    """What is wrong with a call that shows a line, None when all is right."""
    name = _call_name(call)
    values = [keyword.value for keyword in call.keywords]
    if name == "_say":
        if len(call.args) < 2 or not _is_key(call.args[1]):
            return "no key of gui/i18n.py"
        return "typed text" if any(map(_has_words, call.args[2:] + values)) else None
    if name in ("log", "log_line.emit", "_append_log"):
        if len(call.args) != 1 or values:
            return "not one translated text"
        text = call.args[0]
        if _call_name(text) == "user_text":
            return None
        if _call_name(text) not in ("t", "tn") or not text.args:
            return "not a text of gui/i18n.py"
        keys = [text.args[0]]
        if _call_name(text) == "tn" and isinstance(keys[0], ast.Constant):
            keys = [ast.Constant(f"{keys[0].value}{end}") for end in ("_one", "_many")]
        if not all(map(_is_key, keys)):
            return "no key of gui/i18n.py"
        params = text.args[1:] + [keyword.value for keyword in text.keywords]
        return "typed text" if any(map(_has_words, params)) else None
    return None


def _typed_lines(module: ast.Module) -> list[tuple[int, str]]:
    # _say itself passes on a text that it has built from its key.
    own = {
        id(node)
        for function in ast.walk(module)
        if isinstance(function, ast.FunctionDef) and function.name == "_say"
        for node in ast.walk(function)
    }
    return [
        (node.lineno, problem)
        for node in ast.walk(module)
        if isinstance(node, ast.Call) and id(node) not in own
        and (problem := _line_problem(node))
    ]


def test_no_line_of_the_log_is_typed_in_the_code():
    """W3, W12, C4: each line that the window's log shows is a text of gui/i18n.py."""
    report(
        [
            f"{where(path, line)}: {problem}"
            for path in app_files()
            for line, problem in _typed_lines(tree(path))
        ],
        USE,
    )


@pytest.mark.parametrize(
    "copy",
    [
        'log("Models ready.")',
        'log(f"Converting {name}...")',
        "log(message)",
        'log(t("run_no_such_key"))',
        'self.log_line.emit(f"FATAL ERROR: {e}")',
        '_say(log, "Models ready.")',
        '_say(log, f"run_{name}")',
        '_say(log, "run_failed", file=name, detail=f"error {e}")',
        '_say(log, "run_failed", file=name, detail="error")',
    ],
)
def test_the_guard_sees_a_typed_line(copy):
    """W3, W12: proof that the guard above fails when a copy comes back."""
    assert _typed_lines(ast.parse(copy))


def test_the_guard_accepts_the_right_form():
    """W3, W12: the guard above does not fail on the one right way."""
    good = '_say(log, "run_saved", file=x)\nself.log_line.emit(t("run_fatal", detail=x))'
    assert not _typed_lines(ast.parse(good))


def test_every_run_text_is_used_and_exists():
    """W3, W12: no run_* text without a use, and no use without a text."""
    used = {
        text: where(path, line)
        for path in app_files()
        if path != ROOT / "gui" / "i18n.py"
        for line, text in strings(path)
        if re.fullmatch(r"run_[a-z_]+", text)
    }
    texts = {key for key in TEXTS if key.startswith("run_")}
    problems = [f"gui/i18n.py: nothing uses {key}" for key in sorted(texts - set(used))]
    problems += [f"{used[key]}: no text for {key}" for key in sorted(set(used) - texts)]
    report(problems, USE)


# What a direct log call may pass on. Everything else can carry a private name.
SAFE_LOG_VALUES = {
    "redactor.py": {
        "len(pdf_bytes)", "pdf_bytes[:8]", "len(probe)", "type(source).__name__",
    },
    # An error of our own, which names the model file and nothing of the user.
    "gui/models_dialog.py": {"e"},
}


def _direct_log_problems(module: ast.Module, safe=frozenset()) -> list[tuple[int, str]]:
    own = {
        id(node)
        for function in ast.walk(module)
        if isinstance(function, ast.FunctionDef) and function.name == "_say"
        for node in ast.walk(function)
    }
    problems = []
    for node in ast.walk(module):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        if id(node) in own or not re.search(r"(?i)logg(er|ing)$", ast.unparse(node.func.value)):
            continue
        level = node.func.attr
        if level not in ("debug", "info", "warning", "error", "critical", "exception", "log"):
            continue
        text, *values = node.args[1:] if level == "log" else node.args
        values += [k.value for k in node.keywords if k.arg not in ("exc_info", "stacklevel")]
        if not (isinstance(text, ast.Constant) and isinstance(text.value, str)):
            problems.append((node.lineno, f"no fixed text: {ast.unparse(text)}"))
        for value in values:
            if level == "exception" or ast.unparse(value) not in safe:
                problems.append((node.lineno, f"{level}() gets {ast.unparse(value)}"))
    return problems


def test_no_direct_log_call_passes_on_a_name():
    """C4, C5: a log call beside _say has a fixed text and only values that are safe."""
    problems = []
    for path in app_files():
        name = path.relative_to(ROOT).as_posix()
        if name == "redactor.py" or name.startswith("gui/"):
            safe = SAFE_LOG_VALUES.get(name, frozenset())
            problems += [
                f"{where(path, line)}: {problem}"
                for line, problem in _direct_log_problems(tree(path), safe)
            ]
    report(problems, USE)


@pytest.mark.parametrize(
    "copy",
    [
        '_LOGGER.info("open %s", m)',
        '_LOGGER.info("open %s", path.name)',
        '_LOGGER.info(f"open {path}")',
        '_LOGGER.exception("PDF processing failed: %s", pdf.name)',
        '_LOGGER.log(logging.INFO, "open %s", pdf)',
        'logging.getLogger("x").info("a"); logging.warning("open %s", pdf)',
    ],
)
def test_the_guard_sees_a_name_in_a_log_call(copy):
    """C4, C5: proof that the guard above fails when such a call comes back."""
    assert _direct_log_problems(ast.parse(copy))


# --- A whole run ---

# Invented. No piece of it may be in a log, in any case.
NAME_PIECES = ("teszt", "elek", "minta", "mária", "kertész", "emese", "balogh", "ilona")
MARKDOWN = "Beteg neve: Teszt Elek\nTAJ: 123 456 789\n"


def _run(tmp_path, monkeypatch, case: str, on_windows=False, beside=False, files=3):
    """Lines of the window, and (level, line) of the log file, both as a user gets them."""
    folder = tmp_path / "Balogh Ilona papírjai"
    folder.mkdir()
    pdfs = [folder / f"Teszt Elek {i} Minta Mária.pdf" for i in range(1, files + 1)]
    for pdf in pdfs:
        pdf.write_bytes(b"%PDF-1.4\n")
    stop = threading.Event()

    class Converter:
        def convert(self, source):
            # Docling and other libraries write the name of the file too.
            name = getattr(source, "name", source)
            logging.getLogger("docling").info("Finished converting document %s in 3 sec", name)
            if case == "failure":
                raise RuntimeError(f"Cannot read {pdfs[0]} ({pdfs[0].stem}) in {folder.name}")
            if case == "partial":
                from docling.datamodel.base_models import ConversionStatus

                error = SimpleNamespace(error_message=f"Page 2: {pdfs[0].name} is damaged")
                return FakeConversion(MARKDOWN, ConversionStatus.PARTIAL_SUCCESS, [error])
            if case == "stop":
                stop.set()
            return FakeConversion(MARKDOWN)

    monkeypatch.setattr(redactor, "build_docling_converter", Converter)
    monkeypatch.setattr(redactor, "load_ner_model", EmptyNerPipeline)
    monkeypatch.setattr(redactor, "_is_windows", lambda: on_windows)

    in_file: list[tuple[str, int, str]] = []
    formatter = _SanitizingFormatter("%(message)s")

    class Collector(logging.Handler):
        def emit(self, record):
            in_file.append((record.name, record.levelno, formatter.format(record)))

    collector = Collector()
    root = logging.getLogger()
    level = root.level
    root.addHandler(collector)
    root.setLevel(logging.DEBUG)
    in_window: list[str] = []
    events = []
    try:
        redactor.process_pdfs(
            [str(pdf) for pdf in pdfs],
            None if beside else str(tmp_path / "Kertész Emese"),
            stop_event=stop,
            log=in_window.append,
            on_file_event=events.append,
        )
    finally:
        root.removeHandler(collector)
        root.setLevel(level)
    return SimpleNamespace(
        raw=in_window,
        window=[sanitize_log(line) for line in in_window],
        file=in_file,
        events=events,
    )


def _name_leaks(lines) -> list[str]:
    return [
        f"{line!r} has {piece!r}"
        for line in lines
        for piece in NAME_PIECES
        if piece in line.casefold()
    ]


CASES = ("success", "partial", "failure", "stop")


@pytest.mark.parametrize("on_windows", [False, True])
@pytest.mark.parametrize("beside", [False, True])
@pytest.mark.parametrize("case", CASES)
def test_no_name_reaches_a_log(tmp_path, monkeypatch, case, beside, on_windows):
    """C4, C5: file, folder and error text of a run show no name, in window and log file."""
    run = _run(tmp_path, monkeypatch, case, on_windows, beside)
    assert run.window and run.file
    leaks = _name_leaks(run.window + [text for _name, _level, text in run.file])
    report(leaks, "log_privacy.mask_file, remember_private and sanitize_log")


def test_the_privacy_guard_sees_a_raw_name(tmp_path, monkeypatch):
    """C5: proof that the guard above fails when a name is not remembered or masked."""
    monkeypatch.setattr(redactor, "remember_private", lambda *paths: None)
    monkeypatch.setattr(redactor, "_shown_file", lambda path, place="": path.stem
                        if hasattr(path, "stem") else str(path).rpartition("/")[2][:-4])
    run = _run(tmp_path, monkeypatch, "success")
    assert _name_leaks(run.window)
    assert _name_leaks(text for _name, _level, text in run.file)


def _keys_of(lines, lang: str) -> list[str]:
    """The run_* key of each line, found by the fixed words of its text."""
    patterns = {
        key: re.compile(
            "".join(
                ".*" if part.startswith("{") else re.escape(part)
                for part in re.split(r"(\{\w+\})", entry[lang])
            ),
            re.DOTALL,
        )
        for key, entry in TEXTS.items()
        if key.startswith("run_")
    }
    found = []
    for line in lines:
        # The longest text wins: run_done also fits the start of run_done_incomplete.
        keys = [key for key, pattern in patterns.items() if pattern.fullmatch(line)]
        assert keys, f"no run_* text gives {line!r}"
        found.append(max(keys, key=lambda key: len(TEXTS[key][lang])))
    return found


@pytest.mark.parametrize("case", CASES)
def test_the_log_file_has_every_line_of_the_window(tmp_path, monkeypatch, case):
    """C4: the log file gets each line of the window, in English and in the same order."""
    run = _run(tmp_path, monkeypatch, case)
    ours = [text for name, _level, text in run.file if name == "redactor"]
    technical = ("Starting Docling", "Docling conversion", "PDF processing failed")
    ours = [text for text in ours if not text.startswith(technical)]
    assert _keys_of(run.window, "hu") == _keys_of(ours, "en")


@pytest.mark.parametrize("case", CASES)
def test_our_lines_keep_their_words(tmp_path, monkeypatch, case):
    """C4: the names are masked before, so the cleaning takes no words of our lines."""
    run = _run(tmp_path, monkeypatch, case)
    # The path of the log file is the one line that the cleaning may shorten.
    assert run.window[1:] == run.raw[1:]
    assert any("XYZ.pdf (1/3): átalakítás…" in line for line in run.window)


def test_a_failed_file_is_named_by_its_place(tmp_path, monkeypatch):
    """C4: masked names look the same, so the line says which file it was."""
    run = _run(tmp_path, monkeypatch, "failure")
    failed = [line for line in run.window if "HIBA" in line]
    assert [f"({i}/3)" in line for i, line in enumerate(failed, 1)] == [True] * 3
    levels = [level for _name, level, text in run.file if text.startswith("  ERROR")]
    assert levels == [logging.ERROR] * 3
    # The row of the queue is on the user's screen only, so it has the full text.
    assert "Teszt Elek" in run.events[-1].error


def test_one_file_needs_no_place(tmp_path, monkeypatch):
    """C4: no "(1/1)" when there is only one file."""
    run = _run(tmp_path, monkeypatch, "success", files=1)
    assert "XYZ.pdf: átalakítás…" in run.window
    assert "  Mentve: XYZ.md" in run.window


def test_a_stopped_run_says_it_once(tmp_path, monkeypatch):
    """C4: one line about the stop, and no line that says that all is done."""
    run = _run(tmp_path, monkeypatch, "stop")
    assert run.window[-1] == i18n.t("run_stopped", finished=1)
    assert len([line for line in run.window if "Leállítva" in line]) == 1


def test_types_are_named_in_the_language_of_the_reader(tmp_path, monkeypatch):
    """D7: the counts use the type_* texts, not the names of the code."""
    run = _run(tmp_path, monkeypatch, "success", files=1)
    name, taj = (i18n.text_in("hu", f"type_{label}") for label in ("NAME", "TAJ"))
    assert f"  Típusok: {name}: 1, {taj}: 1" in run.window
    assert "  Types: name: 1, TAJ number: 1" in [text for _name, _level, text in run.file]


def test_manual_redaction_remembers_what_it_touches(tmp_path):
    """C5: the typed value and the files of a manual redaction are masked from then on."""
    folder = tmp_path / "Balogh Ilona"
    folder.mkdir()
    (folder / "Minta Mária.md").write_text("Teszt Elek", encoding="utf-8")
    redactor.manual_redact_folder(str(folder), "Teszt Elek")
    text = "Teszt Elek, Minta Mária, Balogh Ilona"
    assert not _name_leaks([sanitize_log(text)]), sanitize_log(text)
