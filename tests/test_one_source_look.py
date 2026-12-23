"""Guards: the look has one source (gui/theme.py), each part is drawn once
(gui/parts.py) and the application object is made once (gui/app.py)."""

import ast
import re

import pytest

import one_source
from gui import theme
from redactor import Stage

THEME = one_source.ROOT / "gui" / "theme.py"
PARTS = one_source.ROOT / "gui" / "parts.py"
APP = one_source.ROOT / "gui" / "app.py"
QUEUE_MODEL = one_source.ROOT / "gui" / "queue_model.py"

_COLOUR = re.compile(r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b|\b(?:rgb|hsl|hsv)a?\([^)]*\)?")
_COLOUR_TOKENS = {
    name
    for name, value in vars(theme).items()
    if name.isupper() and isinstance(value, str) and _COLOUR.fullmatch(value)
}
_SIZE_CALLS = {
    "setContentsMargins", "setSpacing", "setHorizontalSpacing", "setVerticalSpacing",
    "setFixedHeight", "setMinimumWidth", "resize", "setDuration", "setDefaultSectionSize",
    "pixmap",
}  # fmt: skip


def _colour_words() -> re.Pattern:
    from PySide6.QtGui import QColor

    names = "|".join(name for name in QColor.colorNames() if name != "transparent")
    return re.compile(rf"(?<![-\w#:.])(?:{names})(?![-\w(])", re.IGNORECASE)


def _others(*owners):
    return [path for path in one_source.app_files() if path not in owners]


def _gui_files(*owners):
    return [path for path in _others(*owners) if path.parent.name == "gui"]


def _name(node) -> str:
    """`a.b.c` and `c` both give "c"."""
    return getattr(node, "attr", None) or getattr(node, "id", "")


def _calls(path):
    for node in ast.walk(one_source.tree(path)):
        if isinstance(node, ast.Call):
            yield node, _name(node.func)


def _names(path):
    """(line, name) of every name, attribute and import in a file."""
    for node in ast.walk(one_source.tree(path)):
        if isinstance(node, (ast.Name, ast.Attribute)):
            yield node.lineno, _name(node)
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                yield node.lineno, alias.name


def _theme_parts() -> tuple[str, str]:
    """The tokens and the style sheet of theme.py, as source text."""
    tokens, sheet = one_source.read("gui/theme.py").split("APP_QSS =")
    return tokens, sheet


def test_colour_values_are_only_theme_tokens():
    """L1, L12: a colour value is typed once, in the token part of gui/theme.py."""
    problems = []
    for path in _others(THEME):
        for line, text in one_source.strings(path):
            problems += [
                f"{one_source.where(path, line)}: colour {value}"
                for value in _COLOUR.findall(text)
            ]
        for node, name in _calls(path):
            if name == "QColor" and any(isinstance(arg, ast.Constant) for arg in node.args):
                problems.append(f"{one_source.where(path, node.lineno)}: QColor with a typed value")
    tokens, sheet = _theme_parts()
    first_line = tokens.count("\n") + 1
    for match in _COLOUR.finditer(sheet):
        line = first_line + sheet[: match.start()].count("\n")
        problems.append(f"gui/theme.py:{line}: colour {match[0]} in the style sheet")
    seen: dict[str, int] = {}
    for match in _COLOUR.finditer(tokens):
        line = tokens[: match.start()].count("\n") + 1
        value = match[0].replace(" ", "").lower()
        if value in seen:
            problems.append(f"gui/theme.py:{line}: {match[0]} is also in line {seen[value]}")
        seen.setdefault(value, line)
    one_source.report(problems, "a colour name of gui/theme.py")


def _word_problems(path, source: str) -> list[str]:
    """Colours that are written as a word: "white", QColor(Qt.white)."""
    words, module = _colour_words(), ast.parse(source)
    skip = one_source.docstrings(module)
    problems = []
    for node in ast.walk(module):
        if isinstance(node, ast.Attribute) and _name(node.value) in ("Qt", "GlobalColor"):
            if words.fullmatch(node.attr):
                problems.append(f"{one_source.where(path, node.lineno)}: Qt.{node.attr}")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) in skip:
                continue
            # In a style sheet the word is a value, in other code it is the whole text.
            values = re.findall(r":([^;{}]*)[;}]", node.value + ";") if path == THEME else []
            if words.fullmatch(node.value) or any(words.search(value) for value in values):
                problems.append(f"{one_source.where(path, node.lineno)}: {node.value.strip()!r}")
    return problems


def test_no_colour_is_a_word():
    """L1, L12: "white" is a colour value too. "transparent" is allowed."""
    files = _gui_files(one_source.ROOT / "gui" / "i18n.py")
    problems = [
        problem
        for path in files
        for problem in _word_problems(path, path.read_text(encoding="utf-8"))
    ]
    one_source.report(problems, "a colour name of gui/theme.py")
    for path, copy in (
        (THEME, 'QSS = f"QLabel {{ background: transparent; color: white; }}"'),
        (THEME, 'QSS = f"QFrame {{ border: 1px solid orange; margin: {GAP}px; }}"'),
        (THEME, 'SURFACE = "white"'),
        (QUEUE_MODEL, 'AMBER = "orange"'),
        (QUEUE_MODEL, "colour = QColor(Qt.red)"),
    ):
        assert _word_problems(path, copy), copy


def test_no_text_is_transparent():
    """A1: a text that nobody can see, such as the numbers on a progress bar."""
    assert not re.search(r"(?<![-\w])color:\s*transparent", _theme_parts()[1])
    for path in _gui_files():
        source = path.read_text(encoding="utf-8")
        assert source.count("QProgressBar()") == source.count(".setTextVisible(False)"), path


def test_state_colours_come_from_state_colors():
    """L2: only theme.state_colors() gives a colour to the state of a file."""
    problems = [
        f"{one_source.where(path, line)}: {name}"
        for path in _others(THEME)
        for line, name in _names(path)
        if name in _COLOUR_TOKENS or (name == "QColor" and path != QUEUE_MODEL)
    ]
    if "state_colors" not in {name for _, name in _names(QUEUE_MODEL)}:
        problems.append("gui/queue_model.py:1: does not call state_colors")
    one_source.report(problems, "theme.state_colors(stage, needs_review)")


def test_layout_sizes_are_theme_names():
    """L3 to L7: no typed number in a layout call outside gui/theme.py."""
    problems = []
    for path in _gui_files(THEME):
        for node, name in _calls(path):
            if name not in _SIZE_CALLS:
                continue
            values = [*node.args, *(keyword.value for keyword in node.keywords)]
            if any(
                isinstance(part, ast.Constant) and isinstance(part.value, (int, float))
                for value in values
                for part in ast.walk(value)
            ):
                problems.append(f"{one_source.where(path, node.lineno)}: number in {name}()")
    one_source.report(problems, "a GAP_, PAD_ or size name of gui/theme.py")


def test_style_sheet_sizes_are_theme_names():
    """L3 to L5: radius, font size and font weight in the style sheet are names."""
    tokens, sheet = _theme_parts()
    first_line = tokens.count("\n") + 1
    problems = [
        f"gui/theme.py:{first_line + sheet[: match.start()].count(chr(10))}: {match[0]}"
        for match in re.finditer(r"(?:radius|font-size|font-weight|font):\s*[\w ]*\d+\w*", sheet)
    ]
    one_source.report(problems, "a RADIUS, FONT_SIZE or WEIGHT name of gui/theme.py")


def test_icon_path_has_one_source():
    """L6: the path of the icon is only in app_info.py."""
    problems = [
        f"{one_source.where(path, line)}: {text}"
        for path in _others(one_source.ROOT / "app_info.py")
        for line, text in one_source.strings(path)
        if "icon.svg" in text
    ]
    one_source.report(problems, "app_info.ICON_PATH")


def _selectors() -> set[str]:
    """Every single selector of the finished style sheet."""
    return {
        selector.strip()
        for group in re.findall(r"([^{}]+)\{", theme.APP_QSS)
        for selector in group.split(",")
    }


def test_every_button_has_a_hover_and_a_focus_look():
    """L8, A2: a button without a hover or focus look is invisible for the keyboard."""
    selectors = _selectors()
    # The value of a property is a state of one button: [state="ready"] is a [state].
    buttons = {
        re.sub(r'="[^"]*"', "", selector.split(":")[0])
        for selector in selectors
        if re.match(r"Q(Push|Tool)Button", selector)
    }
    assert {"QPushButton", "QToolButton", "QPushButton[state]"} <= buttons
    problems = [
        f"gui/theme.py: {button} has no :{look} rule"
        for button in sorted(buttons)
        for look in ("hover", "focus")
        if f"{button}:{look}" not in selectors
    ]
    for field in ("QLineEdit", "QComboBox", "QPlainTextEdit", "QTableView"):
        if f"{field}:focus" not in selectors:
            problems.append(f"gui/theme.py: {field} has no :focus rule")
    one_source.report(problems, "a :hover and a :focus rule in APP_QSS")


@pytest.mark.parametrize(
    ("names", "owner", "use"),
    [
        ({"QMessageBox"}, PARTS, "parts.warn() or parts.confirm()"),
        ({"setFlat"}, PARTS, "parts.set_state_chip()"),
        ({"setStyleSheet", "APP_QSS"}, APP, "gui.app.create_app() and a rule in gui/theme.py"),
        (
            {"QApplication", "setApplicationName", "setDesktopFileName", "setWindowIcon"},
            APP,
            "gui.app.create_app()",
        ),
    ],
)
def test_qt_part_is_made_in_one_file(names, owner, use):
    """P1, P12, P13, P19: message boxes, chips and the application object."""
    problems = [
        f"{one_source.where(path, line)}: {name}"
        for path in _others(owner, *([THEME] if "APP_QSS" in names else []))
        for line, name in _names(path)
        if name in names
    ]
    one_source.report(problems, use)


# Class -> the files that make one, once each unless the number says more.
_MADE_IN = {
    "QTableView": {"gui/main_window.py": 1},
    "QComboBox": {"gui/main_window.py": 1},
    "QLineEdit": {"gui/main_window.py": 2},
    "QProgressBar": {"gui/main_window.py": 1, "gui/models_dialog.py": 1},
}


def test_every_kind_of_field_is_made_in_one_file():
    """P3, P7, P16: a second table, field or progress bar would get its own look."""
    places = {name: [] for name in _MADE_IN}
    for path in one_source.app_files():
        for node, name in _calls(path):
            if name in places:
                places[name].append(one_source.where(path, node.lineno))
    problems = [
        f"{place}: {name}"
        for name, found in places.items()
        for place in found
        if sum(other.split(":")[0] == place.split(":")[0] for other in found)
        > _MADE_IN[name].get(place.split(":")[0], 0)
    ]
    one_source.report(problems, "the present one, or move it to gui/parts.py")


def test_styled_parts_are_drawn_in_parts():
    """P1, P8, P12: the object names of shared parts are set only in gui/parts.py."""
    parts = {
        "accentBar": "parts.title_row()",
        "sectionTitle": "parts.title_row()",
        "mutedLabel": "parts.muted_label()",
        "card": "parts.card()",
        "tintedCard": "parts.card()",
        "state": "parts.set_state_chip()",
    }
    problems = []
    for path in _gui_files(PARTS, THEME):
        for node, name in _calls(path):
            if name in ("setObjectName", "setProperty", "QFrame", "QLabel") and node.args:
                text = getattr(node.args[0], "value", None)
                if isinstance(text, str) and text in parts:
                    problems.append(
                        f"{one_source.where(path, node.lineno)}: {text}, use {parts[text]}"
                    )
        problems += [
            f"{one_source.where(path, line)}: {text}, use parts.set_state_chip()"
            for line, text in one_source.strings(path)
            if text.startswith("modelChip")
        ]
    one_source.report(problems, "the helper in gui/parts.py")


# --- contrast ---


def _rgb(colour: str) -> tuple[float, ...]:
    return tuple(int(colour[i : i + 2], 16) for i in (1, 3, 5))


def _over(overlay: str, ground: tuple[float, ...]) -> tuple[float, ...]:
    *colour, alpha = (float(value) for value in re.findall(r"[\d.]+", overlay))
    return tuple(c * alpha + g * (1 - alpha) for c, g in zip(colour, ground))


def _luminance(rgb: tuple[float, ...]) -> float:
    parts = [
        value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
        for value in (channel / 255 for channel in rgb)
    ]
    return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]


def _contrast(text: tuple[float, ...], ground: tuple[float, ...]) -> float:
    dark, light = sorted((_luminance(text), _luminance(ground)))
    return (light + 0.05) / (dark + 0.05)


# Text colour -> every ground that it stands on.
_GROUNDS = {
    "TEXT": ("BG", "SURFACE", "WELL", "ROW_ALT", "ACCENT_SOFT"),
    "TEXT_MUTED": ("BG", "SURFACE", "WELL", "ROW_ALT"),
    "ACCENT_SOFT": ("ACCENT", "ACCENT_HOVER"),
    "HEADER_TEXT": ("HEADER_BG",),
    "HEADER_BG": ("ACCENT_SOFT",),
    "LOG_TEXT": ("LOG_BG",),
    "WARN_TEXT": ("WARN_BG", "SURFACE"),
    "OK_TEXT": ("OK_BG", "SURFACE", "ROW_ALT"),
    "FAIL_TEXT": ("SURFACE", "ROW_ALT"),
}


def test_every_text_can_be_read_on_its_ground():
    """A1: every text colour has a contrast of at least 4.5 on each of its grounds."""
    used = set(re.findall(r"(?<![-\w])color: \{(\w+)\}", _theme_parts()[1]))
    used |= {name for name in _COLOUR_TOKENS if name.endswith("_TEXT")}
    assert used <= set(_GROUNDS), f"add to the table: {sorted(used - set(_GROUNDS))}"

    pairs = [
        (f"{text} on {ground}", _rgb(getattr(theme, text)), _rgb(getattr(theme, ground)))
        for text, grounds in _GROUNDS.items()
        for ground in grounds
    ]
    toggle = _over(theme.HEADER_OVERLAY, _rgb(theme.HEADER_BG))
    hover = _over(theme.HEADER_OVERLAY_HOVER, toggle)
    pairs += [
        ("HEADER_TEXT on the language switch", _rgb(theme.HEADER_TEXT), toggle),
        ("HEADER_TEXT on the switch with the mouse on it", _rgb(theme.HEADER_TEXT), hover),
    ]
    problems = [
        f"gui/theme.py: {name} has {_contrast(text, ground):.2f}, needs 4.5"
        for name, text, ground in pairs
        if _contrast(text, ground) < 4.5
    ]
    one_source.report(problems, "a colour with more contrast in gui/theme.py")


# --- the parts work ---


def test_state_colors():
    assert theme.state_colors(Stage.DONE, True) == (theme.WARN_TEXT, theme.WARN_BG)
    assert theme.state_colors(Stage.DONE, False) == (theme.OK_TEXT, None)
    assert theme.state_colors(Stage.FAILED, False) == (theme.FAIL_TEXT, None)
    assert theme.state_colors(Stage.QUEUED, False) == (theme.TEXT_MUTED, None)
    assert theme.state_colors(Stage.CONVERTING, False) == (None, None)


def test_create_app_reuses_the_running_app(qapp):
    from app_info import APP_ID, VERSION
    from gui.app import create_app

    app = create_app([])
    assert app is qapp
    assert app.applicationName() == "Orvosi dokumentum anonimizáló"
    assert app.applicationVersion() == VERSION
    assert app.desktopFileName() == APP_ID
    assert not app.windowIcon().isNull()
    assert app.styleSheet() == theme.APP_QSS


def test_focus_and_state_do_not_change_the_size_of_a_chip(qapp):
    from PySide6.QtWidgets import QLabel, QPushButton

    from gui import parts
    from gui.app import create_app

    create_app([])
    sizes = set()
    for widget in (QLabel("Teszt"), QPushButton("Teszt")):
        for ready in (True, False):
            parts.set_state_chip(widget, ready)
            assert widget.property("state") == ("ready" if ready else "missing")
            sizes.add(widget.sizeHint().height())
    assert max(sizes) - min(sizes) <= 2, sizes


@pytest.mark.parametrize("answer", ["yes", "no", "closed"])
def test_confirm_is_no_unless_the_user_says_yes(qapp, monkeypatch, answer):
    from PySide6.QtWidgets import QMessageBox

    from gui import parts

    def fake_exec(box):
        buttons = {button.text(): button for button in box.buttons()}
        assert box.defaultButton() == buttons["no"]
        assert box.escapeButton() == buttons["no"]
        if answer in buttons:
            buttons[answer].click()

    monkeypatch.setattr(QMessageBox, "exec", fake_exec)
    assert parts.confirm(None, "Teszt", "Teszt?", "yes", "no") is (answer == "yes")
