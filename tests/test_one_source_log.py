"""Guards: names and folders of the app, settings keys, and the cleaning of the log."""

import ast
import re
import unicodedata
from pathlib import Path

import pytest

import app_info
import log_privacy
from log_privacy import mask_file, remember_private, sanitize_log
from one_source import ROOT, app_files, report, strings, tree, where

LOG_FILES = ("redactor.py", "diagnostics.py", "log_privacy.py", "app_info.py")
SETTINGS_KEYS = {"last_dir", "output_mode", "output_dir", "language", "save_beside"}


@pytest.fixture(autouse=True)
def private_names(monkeypatch):
    """Each test starts with no remembered names and an invented home folder."""
    monkeypatch.setattr(log_privacy, "_remembered", {})
    monkeypatch.setattr(log_privacy, "_rules", ())
    monkeypatch.setattr(Path, "home", lambda: Path("/home/teszt"))


def _name(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


# One source


def folder_problems(files) -> list[str]:
    own_folder = re.compile(r"(^|[\\/])medical-redactor($|[\\/]|\.(log|json|exe)$)")
    base = re.compile(r"LOCALAPPDATA|XDG_|(^|[\\/])\.config($|[\\/])")
    return [
        f"{where(path, line)}: {text!r}"
        for path in files
        if _name(path) != "app_info.py"
        for line, text in strings(path)
        if own_folder.search(text) or base.search(text)
    ]


def key_problems(files) -> list[str]:
    return [
        f"{where(path, line)}: settings key {text!r}"
        for path in files
        if _name(path) != "gui/settings.py"
        for line, text in strings(path)
        if text in SETTINGS_KEYS
    ]


def cleaner_problems(files) -> list[str]:
    problems = []
    log_words = {"msg", "message", "log", "log_line", "log_text", "record"}
    for path in files:
        if _name(path) == "log_privacy.py":
            continue
        problems += [
            f"{where(path, line)}: mask {text!r}"
            for line, text in strings(path)
            if re.search(r"\bXYZ\b", text)
        ]
        for node in ast.walk(tree(path)):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if re.search(r"(sanitize|clean|mask)_?(log|file|path|msg)", node.name):
                    problems.append(f"{where(path, node.lineno)}: def {node.name}")
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                parts = [part for arg in node.args for part in ast.walk(arg)]
                names = {part.id for part in parts if isinstance(part, ast.Name)}
                stars = any(isinstance(p, ast.Constant) and "**" in str(p.value) for p in parts)
                if node.func.attr in ("sub", "subn") and (stars or names & log_words):
                    problems.append(f"{where(path, node.lineno)}: re.sub on log text")
    return problems


def logger_problems(files) -> list[str]:
    problems = []
    for path in files:
        name = _name(path)
        app_code = name in LOG_FILES or name.startswith(("gui/", "medical_redactor_onnx/"))
        for node in ast.walk(tree(path)):
            if not isinstance(node, ast.Call):
                continue
            called = ast.unparse(node.func).rsplit(".", 1)[-1]
            args = [ast.unparse(arg) for arg in node.args]
            place = where(path, node.lineno)
            if name != "diagnostics.py" and (
                called in ("basicConfig", "addHandler") or called.endswith("FileHandler")
            ):
                problems.append(f"{place}: {called}")
            if app_code and called == "getLogger" and args != ["__name__"]:
                if name != "diagnostics.py" or args:  # the root logger is set up there
                    problems.append(f"{place}: getLogger({', '.join(args)})")
            if app_code and called == "print":
                problems.append(f"{place}: print")
    return problems


def test_app_folders_have_one_source():
    """D10: user folders and the folder name of the app come from app_info."""
    report(folder_problems(app_files()), "app_info (APP_ID, log_path, user_data_dir, ...)")


def test_settings_keys_have_one_source():
    """D2, B7: only gui/settings.py knows how the settings file looks."""
    report(key_problems(app_files()), "the get_ and set_ functions of gui/settings.py")


def test_log_cleaning_has_one_source():
    """C5: only log_privacy.py cleans log text and masks file names."""
    report(cleaner_problems(app_files()), "log_privacy.sanitize_log or mask_file")


def test_logging_setup_has_one_source():
    """C5: diagnostics.py sets up the log, and the app code never prints."""
    report(logger_problems(app_files()), "logging.getLogger(__name__), set up in diagnostics.py")


@pytest.mark.parametrize(
    "check, copy",
    [
        (folder_problems, 'x = Path.home() / ".config" / "app"'),
        (folder_problems, 'x = os.environ.get("XDG_STATE_HOME")'),
        (folder_problems, 'x = os.environ.get("LOCALAPPDATA")'),
        (folder_problems, 'x = base / "medical-redactor" / "models"'),
        (folder_problems, 'x = base / "medical-redactor.log"'),
        (key_problems, 'x = cfg.get("last_dir", "")'),
        (key_problems, 'x = cfg["save_beside"]'),
        (cleaner_problems, 'x = re.sub(r"[^/]+\\.pdf", "file", msg)'),
        (cleaner_problems, 'x = "XYZ.pdf"'),
        (cleaner_problems, 'x = re.sub("/.*", "***", s)'),
        (cleaner_problems, "def sanitize_log(text): return text"),
        (logger_problems, 'logging.basicConfig(level="INFO")'),
        (logger_problems, 'x = logging.getLogger("other")'),
        (logger_problems, 'print("done")'),
    ],
)
def test_guards_see_a_copy_that_comes_back(check, copy, tmp_path, monkeypatch):
    """D10, D2, B7, C5: each guard finds the old copy in a scratch file."""
    import one_source

    path = tmp_path / "gui" / "copy.py"
    path.parent.mkdir()
    path.write_text(copy, encoding="utf-8")
    monkeypatch.setattr(one_source, "ROOT", tmp_path)
    monkeypatch.setitem(globals(), "ROOT", tmp_path)

    problems = check([path])
    assert problems and "copy.py:1" in problems[0]
    with pytest.raises(AssertionError, match="Use instead"):
        report(problems, "the one source")


# The cleaner

PRIVATE = re.compile(
    r"teszt|elek|minta|m[aá]ria|kert[eé]sz|emese|balogh|ilona|brien|budai", re.IGNORECASE
)

# (message, pieces that must stay)
MESSAGES = [
    ("PDF preflight: pages=3 file=Teszt Elek lelet.pdf", ["pages=3", "file=XYZ.pdf"]),
    ("Output: /home/teszt/Teszt Elek leletei", ["Output: ~/***"]),
    ("Output: /mnt/adat/Teszt Elek leletei", ["Output: /***/***"]),
    ("Output:/mnt/adat/Teszt Elek leletei/", ["Output:/***"]),
    ("Processing document Teszt Elek.pdf", ["XYZ.pdf"]),
    ("Finished converting document Minta Mária 2.pdf in 3.21 sec.", ["XYZ.pdf in 3.21 sec."]),
    ("Input document Teszt Elek (2).pdf is not valid.", ["XYZ.pdf is not valid."]),
    ("Saved: Teszt, Elek.md", ["Saved: XYZ.md"]),
    ("Kertész Emese.PDF: átalakítás…", ["XYZ.pdf: átalakítás…"]),
    ("  HIBA, Balogh Ilona.pdf: nem olvasható", ["XYZ.pdf: nem olvasható"]),
    ("Kész: 'Teszt Elek.pdf' -> \"Minta Mária.md\"", ["'XYZ.pdf' -> \"XYZ.md\""]),
    ("Skipped (Teszt Elek.pdf), next", ["Skipped (XYZ.pdf), next"]),
    ("Merged XYZ.pdf and Teszt Elek.pdf", ["Merged XYZ.pdf", "XYZ.pdf"]),
    (unicodedata.normalize("NFD", "Open Kertész Mária.pdf failed"), ["XYZ.pdf failed"]),
    (
        "[Errno 2] No such file or directory: '/home/teszt/Minta Mária/Teszt Elek.pdf'",
        ["[Errno 2] No such file or directory: '~/***/XYZ.pdf'"],
    ),
    (
        r"[Errno 2] No such file: 'C:\\Users\\teszt\\Minta Mária\\Teszt Elek.pdf'",
        ["No such file: 'C:", "XYZ.pdf'"],
    ),
    (r"Could not open C:\Users\teszt\Teszt Elek\lelet.PDF", [r"Could not open C:\***\XYZ.pdf"]),
    (r"Cannot read C:\Teszt Elek\b c\file.txt", [r"Cannot read C:\***\file.txt"]),
    (r"Cannot read C:/Teszt Elek/file.txt", ["Cannot read C:/***/file.txt"]),
    (r"Folder \\szerver\Teszt Elek\Minta", [r"Folder \\***\***"]),
    ("Folder //szerver/Teszt Elek/Minta", ["Folder //***/***"]),
    ("Open file:///srv/Teszt%20Elek/Minta%20M%C3%A1ria.pdf", ["XYZ.pdf"]),
    ("Denied: /srv/O'Brien Elek/adat", ["Denied: /***/***"]),
    ("Denied: '/srv/O'Brien Elek/adat' again", ["Denied: '/***/***' again"]),
    ("Relative ./Teszt Elek/adat", ["Relative ./***/***"]),
    ("Relative Teszt Elek/lelet.pdf", ["XYZ.pdf"]),
    ("Backup /srv/Teszt Elek adatai.txt written", ["/***/***.txt written"]),
    ("Copied /srv/x.py to /srv/Teszt Elek/Minta", ["Copied /***"]),
    ("/srv/Teszt Elek/lib/warn.py:12: UserWarning: old", ["/***/warn.py:12: UserWarning: old"]),
    ("PosixPath('/srv/Teszt Elek/model.onnx')", ["PosixPath('/***/model.onnx')"]),
    (
        'Traceback (most recent call last):\n'
        '  File "/srv/Teszt Elek/app/redactor.py", line 12, in convert\n'
        '    raise OSError(path)\n'
        '  File "C:\\Minta Mária\\gui\\worker.py", line 3, in run\n'
        'OSError: /srv/Balogh Ilona/Teszt Elek.pdf',
        [
            'File "/***/redactor.py", line 12, in convert\n    raise OSError(path)\n',
            'File "C:\\***\\worker.py", line 3, in run\n',
            "OSError: /***/XYZ.pdf",
        ],
    ),
]


@pytest.mark.parametrize("message, kept", MESSAGES)
def test_names_that_nobody_remembered_are_masked(message, kept):
    """C5: the fallback rules leave no invented name and keep the technical text."""
    cleaned = sanitize_log(message)
    assert not PRIVATE.search(cleaned), cleaned
    for piece in kept:
        assert piece in cleaned, cleaned
    assert sanitize_log(cleaned) == cleaned


@pytest.mark.parametrize(
    "message",
    [
        "Merged XYZ.pdf with the words before it",
        "Loading https://example.com/a/b/model.onnx now",
        "yes and/or no, 3/4 done on 2027/01/05, 5 mg/l",
        "md5 checksum of model.onnx: 12ab",
        "Reading order moved 3 blocks\r\n  next line\n",
        r"Log: %LOCALAPPDATA%\Programs\Medical Redactor\logs\medical-redactor.log",
        "",
    ],
)
def test_harmless_text_stays_as_it_is(message):
    """C5: the cleaner does not spoil normal messages."""
    assert sanitize_log(message) == message


FILES = [
    "/home/teszt/Dokumentumok/Minta Mária/Teszt Elek lelet.pdf",
    "/mnt/adat/Budai Kertész/Balogh Ilona (2).PDF",
    "/srv/leletek/Teszt, Elek: labor.pdf",
    "/srv/O'Brien Elek/Kertész_Emese=2026.pdf",
    unicodedata.normalize("NFD", "/srv/Kertész Emese/Minta Mária.pdf"),
    r"C:\Users\teszt\Balogh Ilona\Teszt Elek.pdf",
    r"\\szerver\Minta Mária\Teszt.Elek.pdf",
]

SHAPES = [
    "{path}",
    "Processing document {name}",
    "Finished converting document {name} in 3.2 sec.",
    "No pipeline could be initialized for {path}.",
    "PDF preflight: pages=2 file={name} size=3",
    "[Errno 13] Permission denied: {path!r}",
    "Saved: {stem}.md",
    "Saved: {stem} (2).md next to {name}",
    "The document {stem} has no pages",
    "Folder {folder} is full, {parent} too",
    "Both {name} and {path} failed: {stem}",
    "Open file://{url}",
]


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("path", FILES)
@pytest.mark.parametrize("change", ["as is", "upper", "lower", "NFC", "NFD"])
def test_nothing_of_a_remembered_name_survives(path, shape, change):
    """C5: every file name in every kind of message, after remember_private."""
    from urllib.parse import quote

    remember_private(path)
    pure = log_privacy._pure_path(path)
    message = shape.format(
        path=path, name=pure.name, stem=pure.stem, folder=pure.parent.name,
        parent=pure.parent, url=quote(path.replace("\\", "/")),
    )
    if change in ("upper", "lower"):
        message = getattr(message, change)()
    elif change != "as is":
        message = unicodedata.normalize(change, message)
    cleaned = sanitize_log(message)
    assert not PRIVATE.search(unicodedata.normalize("NFC", cleaned)), cleaned


def test_remember_leaves_common_and_short_names_alone():
    """C5: a common folder name does not spoil the rest of the log."""
    remember_private("/home/teszt/Documents/ab/a.pdf", "/home/teszt", "/", "", None)
    message = "Documents ab home a redactor"
    assert sanitize_log(message) == message
    assert sanitize_log("Saved a.pdf in ab") == "Saved XYZ.pdf in ab"


def test_remember_does_not_cut_longer_words():
    """C5: a folder "red" is masked, the word "redactor" is not."""
    remember_private("/srv/red")
    assert sanitize_log("red and redactor.py") == "*** and redactor.py"


def test_remember_works_from_many_threads():
    """C5: the worker remembers while the window writes."""
    from concurrent.futures import ThreadPoolExecutor

    names = [f"Teszt Elek{number}" for number in range(100)]
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda name: (remember_private(f"/srv/{name}"), sanitize_log(name)), names))
    assert all(sanitize_log(f"open {name} now") == "open *** now" for name in names)


def test_mask_file():
    """C5: a file name becomes its mask."""
    assert mask_file("/srv/Teszt Elek.PDF") == "XYZ.pdf"
    assert mask_file(Path("Teszt Elek.md")) == "XYZ.md"
    assert mask_file("Teszt Elek") == "***"


def test_the_path_of_our_own_log_stays_readable():
    # The window tells the user where the log is, so the cleaner must keep it.
    own = app_info.display_log_path()
    assert str(Path.home()) not in own
    line = f"Detailed log: {own} /srv/Teszt Elek/lelet.pdf"
    cleaned = sanitize_log(line)
    assert cleaned.startswith(f"Detailed log: {own} ")
    assert "Teszt" not in cleaned
    assert sanitize_log(cleaned) == cleaned


def test_a_name_that_is_known_costs_nothing_again():
    # A run calls remember_private for each output file. When each call builds all
    # patterns again, a folder with a thousand files takes minutes longer.
    remember_private("/srv/adat/Teszt Elek.pdf")
    rules = log_privacy._rules
    remember_private("/srv/adat/Teszt Elek.pdf")
    assert log_privacy._rules is rules
