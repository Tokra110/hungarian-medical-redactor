"""Guards: the texts of gui/i18n.py, README.md and manual.md say one thing in one way."""

import ast
import json
import re
from string import Formatter

import pytest
from one_source import ROOT, app_files, docstrings, read, report, tree, where

from gui import i18n
from redactor import _NAME_KEYWORDS, CUSTOM_TYPE, PLACEHOLDER_MAP, Stage

I18N = ROOT / "gui" / "i18n.py"

# Functions that take a text key. Subclasses of TranslatedError and functions
# with a parameter named `key` count too, see _translators().
_TRANSLATORS = {"t", "tn", "text_in", "_say", "_notify", "TranslatedError"}

# The start of an f-string key -> the list in the code that fills it.
_KEY_FAMILIES = {
    "status_": lambda: [stage.value for stage in Stage],
    "type_": lambda: [*PLACEHOLDER_MAP, CUSTOM_TYPE],
    "model_": lambda: [m["name"] for m in json.loads(read("models_manifest.json"))["models"]],
}

# Buttons that the code does not build with QPushButton(t("...")).
_MORE_BUTTONS = {
    "add_files", "add_folder", "clear", "start", "stop", "browse", "manual_run",
    "manual_replace", "download", "cancel", "close", "output_btn", "output_beside",
    "output_choose", "remove_from_queue", "chip_ready", "chip_missing",
}

# Pairs of keys that may have the same text, each with the reason.
_SAME_TEXT_ALLOWED: dict[frozenset[str], str] = {}

# (language, keys it is about, wrong word, right word)
_BANNED_WORDS = [
    ("hu", r".", r"kitakar|maszkol|cenzúr", "anonimizál"),
    ("hu", r".", r"helyettesítő|jelölő", "helyőrző"),
    ("hu", r".", r"részleges", "hiányos"),
    ("hu", r".", r"borostyánszín", "borostyánsárga"),
    ("hu", r".", r"töröltem|letöltöttem|mentettem", "a program törölte"),
    ("hu", r"partial_", r"\bőket\b", "nem sikerült feldolgozni"),
    ("hu", r".", r"célmappa|eredményfájl", "kimenet, kimeneti mappa"),
    ("hu", r".", r"könyvtár|állomány", "mappa, fájl"),
    ("hu", r"clear|remove|queue|count", r"törl|töröl", "kiürít, eltávolít"),
    ("en", r"(?!app_title$)", r"anonymi[sz]|\bmask|\bhid(e|den)\b|censor", "redact"),
    ("en", r".", r"\b(?:token|tag)s?\b", "placeholder"),
    ("en", r".", r"\bpartial", "incomplete"),
    ("en", r".", r"\bdestination|target folder|result files?\b", "output, output folder"),
    ("en", r".", r"\bdirector(y|ies)\b", "folder"),
    ("en", r".", r"\bapplication\b", "app"),
    ("en", r".", r"\bemail|\bPII\b", "e-mail, personal data"),
    ("en", r".", r"date of birth", "birth date"),
    ("en", r"clear|remove|queue|count", r"\b(?:delet|eras)", "clear, remove"),
]

_FORMAL_HUNGARIAN = re.compile(
    r"\b(?:ön|önt|önnek|önnel|önök|öné|kér(?:jük|em)|szeretné|"
    r"kattintson|válassz(?:on|a)|adj(?:a meg|on)|írj(?:a be|on)|nyissa|nyisson|zárja be|"
    r"töltse|húzzon|húzza (?:ide|az ablakra)|ellenőrizze|vesse|indítsa|próbálja|futtassa|"
    r"tekintse|mentse|nézze|törölje|várjon|győződjön|telepítse|legyen szíves)\b",
    re.IGNORECASE,
)

# Capital letters that are right in the middle of an English sentence. "Output"
# is the name of a button in the text of another widget.
_PROPER_WORDS = {
    "PDF", "PDFs", "TAJ", "AI", "HuBERT", "NER", "TableFormer", "Markdown", "MB",
    "Docling", "Hungarian", "Output", "WARNING", "ERROR", "Kiss", "Pál",
}

# type -> (README Hungarian table, README English sentence, manual)
_TYPE_WORDS = {
    "NAME": ("nevek:", "names (", "names by field label"),
    "TAJ": ("taj-szám", "taj numbers", "**taj number"),
    "PHONE": ("telefonszám", "phone numbers", "**phones"),
    "EMAIL": ("e-mail", "e-mail addresses", "**emails"),
    "DATE_OF_BIRTH": ("születési dátum", "birth dates", "**birth dates"),
    "ADDRESS": ("lakcím", ", addresses", "**addresses"),
    "LOCATION": ("helynevek", "place names", "**place names"),
    "ORGANIZATION": ("intézmények neve", "institution names", "**institutions"),
    "DOCTOR_ID": ("orvosi pecsétszám", "doctor stamp numbers", "doctor stamp ids"),
    "COMPANY_ID": ("cégjegyzékszám, adószám", "company and tax numbers", "company ids"),
    "RECORD_ID": ("naplószám", "record numbers", "record ids"),
}


def _texts(lang: str) -> list[tuple[str, str]]:
    return [(key, entry.get(lang, "")) for key, entry in i18n._STRINGS.items()]


def _key_lines() -> dict[str, int]:
    return {
        key.value: key.lineno
        for node in ast.walk(tree(I18N))
        if isinstance(node, ast.Dict)
        for key in node.keys
        if isinstance(key, ast.Constant)
    }


def _at(key: str) -> str:
    return f"{where(I18N, _key_lines().get(key, 0))}: {key}"


def _fields(text: str) -> set[str]:
    return {name for _, name, _, _ in Formatter().parse(text) if name is not None}


def _call_name(node: ast.AST) -> str:
    return getattr(node, "id", getattr(node, "attr", ""))


def _code() -> list[tuple]:
    return [(path, tree(path)) for path in app_files() if path != I18N]


def _translators(code) -> set[str]:
    found = set(_TRANSLATORS)
    # Two rounds: an error class can inherit from a subclass of TranslatedError.
    for _ in range(2):
        for _path, module in code:
            for node in ast.walk(module):
                if isinstance(node, ast.ClassDef):
                    if found & {_call_name(base) for base in node.bases}:
                        found.add(node.name)
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if "key" in {arg.arg for arg in node.args.args}:
                        found.add(node.name)
    return found


def _key_values(node: ast.AST, module: ast.Module) -> list[ast.AST]:
    """The literal and f-string nodes that a key argument can be."""
    if isinstance(node, ast.IfExp):
        return _key_values(node.body, module) + _key_values(node.orelse, module)
    if isinstance(node, ast.Name):
        values = [
            stmt.value
            for stmt in ast.walk(module)
            if isinstance(stmt, ast.Assign)
            and any(isinstance(to, ast.Name) and to.id == node.id for to in stmt.targets)
            and isinstance(stmt.value, (ast.Constant, ast.JoinedStr, ast.IfExp))
        ]
        return [found for value in values for found in _key_values(value, module)]
    if isinstance(node, ast.JoinedStr):
        return [node]
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node]
    return []


def _asked_keys():
    """(place, key, is it an f-string prefix) of every key that the code asks for."""
    code = _code()
    names = _translators(code)
    for path, module in code:
        for call in ast.walk(module):
            if not isinstance(call, ast.Call) or _call_name(call.func) not in names:
                continue
            name = _call_name(call.func)
            args = call.args[1:2] if name == "text_in" else call.args[:1]
            args = [*args, *(kw.value for kw in call.keywords if kw.arg == "key")]
            for arg in args:
                for value in _key_values(arg, module):
                    place = where(path, value.lineno)
                    if isinstance(value, ast.JoinedStr):
                        first = value.values[0]
                        prefix = first.value if isinstance(first, ast.Constant) else ""
                        yield place, prefix, True
                    elif name == "tn":
                        yield place, f"{value.value}_one", False
                        yield place, f"{value.value}_many", False
                    else:
                        yield place, value.value, False


def _keys_in_tables() -> set[str]:
    """Keys in a list or a dict of the code, such as the column names of the queue.

    Only keys with an underscore: a plain word such as "start" is used for
    other things too, so for that one only a real call counts.
    """
    found = set()
    for _path, module in _code():
        skip = docstrings(module)
        for node in ast.walk(module):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if id(node) not in skip and "_" in node.value:
                    found.add(node.value)
    return found


def _buttons() -> set[str]:
    found = set(_MORE_BUTTONS)
    for _path, module in _code():
        for call in ast.walk(module):
            if isinstance(call, ast.Call) and _call_name(call.func) == "QPushButton":
                for node in ast.walk(call):
                    if isinstance(node, ast.Call) and _call_name(node.func) == "t" and node.args:
                        found |= {
                            value.value
                            for value in _key_values(node.args[0], module)
                            if isinstance(value, ast.Constant)
                        }
    return found & set(i18n._STRINGS)


def _section(text: str, start: str, end: str) -> str:
    """The text between two marks. A mark that is gone fails with its name."""
    assert start in text, f"The heading or sentence {start!r} is gone from the document."
    rest = text.split(start, 1)[1]
    assert end in rest, f"{end!r} is gone from the document, it must come after {start!r}."
    return rest.split(end, 1)[0]


def _name_label_count() -> int:
    """How many alternatives the outer group of _NAME_KEYWORDS has."""
    body = re.sub(r"\\.|\[[^\]]*\]", "x", _NAME_KEYWORDS)
    assert body.startswith("(?:") and body.endswith(")")
    depth, count = 0, 1
    for char in body[3:-1]:
        depth += (char == "(") - (char == ")")
        count += char == "|" and depth == 0
    return count


def test_every_key_has_both_languages_with_the_same_values():
    """W3: one entry has hu and en, and the same {values} in both."""
    problems = []
    for key, entry in i18n._STRINGS.items():
        if set(entry) != set(i18n.LANGUAGES) or not all(entry.values()):
            problems.append(f"{_at(key)} has {sorted(entry)}, not both languages")
        elif _fields(entry["hu"]) != _fields(entry["en"]):
            problems.append(f"{_at(key)} has other {{values}} in hu and en")
    report(problems, "a hu and an en text with the same {values} in gui/i18n.py")


def test_no_key_is_typed_twice():
    """W3: Python keeps the last of two equal keys without a word."""
    seen, problems = set(), []
    for node in ast.walk(tree(I18N)):
        if isinstance(node, ast.Dict) and len(node.keys) > 10:
            for key in node.keys:
                if key.value in seen:
                    problems.append(f"{where(I18N, key.lineno)}: {key.value}")
                seen.add(key.value)
    assert seen, "The table _STRINGS was not found in gui/i18n.py."
    report(problems, "one entry for one key")


def test_every_key_that_the_code_asks_for_exists():
    """W3: t() shows the bare key when the text is missing."""
    asked = list(_asked_keys())
    assert len(asked) > 40
    problems = []
    for place, key, is_prefix in asked:
        if not is_prefix:
            if key not in i18n._STRINGS:
                problems.append(f"{place}: no text for {key!r}")
        elif key not in _KEY_FAMILIES:
            problems.append(f"{place}: f-string key {key!r} is not in _KEY_FAMILIES of this test")
    for prefix, values in _KEY_FAMILIES.items():
        problems += [
            f"{where(I18N, 0)}: no text for {prefix + value!r}"
            for value in values()
            if prefix + value not in i18n._STRINGS
        ]
    report(problems, "a hu and en entry in gui/i18n.py")


def test_no_key_is_unused():
    """W3: a text that nothing shows is an old copy."""
    used = {key for _, key, is_prefix in _asked_keys() if not is_prefix} | _keys_in_tables()
    for _, prefix, is_prefix in _asked_keys():
        if is_prefix and prefix in _KEY_FAMILIES:
            used |= {prefix + value for value in _KEY_FAMILIES[prefix]()}
    problems = [_at(key) for key in i18n._STRINGS if key not in used]
    report(problems, "t(key) in the code, or delete the entry")


def test_no_two_keys_have_the_same_text():
    """W2: one text has one key."""
    seen, problems = {}, []
    for key, entry in i18n._STRINGS.items():
        text = tuple(
            re.sub(r"\s+", "", entry.get(lang, "")).casefold().rstrip(".!?:…")
            for lang in i18n.LANGUAGES
        )
        first = seen.setdefault(text, key)
        if first != key and frozenset((first, key)) not in _SAME_TEXT_ALLOWED:
            problems.append(f"{_at(key)} has the same text as {first}")
    report(problems, "the first key, or _SAME_TEXT_ALLOWED in this test with a reason")


@pytest.mark.parametrize("lang, keys, wrong, right", _BANNED_WORDS)
def test_one_thing_has_one_word(lang, keys, wrong, right):
    """W1: no second word for a thing that already has one."""
    problems = [
        f"{_at(key)} ({lang}) says {found.group()!r}"
        for key, text in _texts(lang)
        if re.match(keys, key) and (found := re.search(wrong, text, re.IGNORECASE))
    ]
    report(problems, right)


@pytest.mark.parametrize("lang", i18n.LANGUAGES)
def test_the_app_name_is_only_in_app_title(lang):
    """W1: one entry has the name of the app."""
    name = i18n.text_in(lang, "app_title").casefold()
    problems = [
        _at(key) for key, text in _texts(lang) if key != "app_title" and name in text.casefold()
    ]
    report(problems, "a {app} value that is filled in from app_title")


@pytest.mark.parametrize("lang", i18n.LANGUAGES)
def test_no_text_types_a_list_that_the_code_has(lang):
    """W1, D6, D7: the lists of states, types and button names are filled in."""
    texts = dict(_texts(lang))
    problems = []
    for prefix, limit in (("type_", 3), ("status_", 3), ("output_beside", 1), ("output_choose", 1)):
        names = {
            key: rf"(?<!\w){re.escape(text.rstrip('…'))}(?!\w)"
            for key, text in texts.items()
            if key.startswith(prefix)
        }
        for key, text in texts.items():
            # A button name has its capital: "Kimeneti mappa választása" is not one.
            flags = 0 if prefix.startswith("output_") else re.IGNORECASE
            hits = [name for name in names if re.search(names[name], text, flags)]
            if not key.startswith(prefix) and len(hits) >= limit:
                problems.append(f"{_at(key)} ({lang}) types {', '.join(hits)}")
    report(problems, "a {value} that the code fills in from these keys")


def test_english_is_in_sentence_case():
    """W8: a capital letter only at the start of a sentence or in a proper name."""
    problems = []
    for key, text in _texts("en"):
        # A {value} counts as a word, so that the word after it is not a start.
        text = re.sub(r"\{\w+\}", "x", text)
        for word in re.finditer(r"[^\W\d_]+", text):
            before = text[: word.start()].rstrip(" \"'(*>•“„")
            starts = not before or before[-1] in ".!?…\n"
            if word.group() != word.group().lower() and not starts:
                if word.group() not in _PROPER_WORDS:
                    problems.append(f"{_at(key)} has {word.group()!r}")
    report(problems, "a small letter, or _PROPER_WORDS in this test for a proper name")


def test_buttons_and_columns_start_with_a_capital():
    """W8: buttons, menu items and column names look the same."""
    keys = _buttons() | {key for key in i18n._STRINGS if key.startswith(("col_", "status_"))}
    problems = [
        f"{_at(key)} ({lang}): {text!r}"
        for lang in i18n.LANGUAGES
        for key, text in _texts(lang)
        if key in keys and not text[:1].isupper()
    ]
    report(problems, "a capital first letter")


def test_hungarian_is_informal():
    """W9: the app says "te" to the user."""
    problems = [
        f"{_at(key)} says {found.group()!r}"
        for key, text in _texts("hu")
        if (found := _FORMAL_HUNGARIAN.search(text))
    ]
    report(problems, "the informal form (kattints, válassz, add meg, szeretnéd)")


def test_no_text_has_a_long_dash():
    """W9: no en dash and no em dash."""
    problems = [
        f"{_at(key)} ({lang})"
        for lang in i18n.LANGUAGES
        for key, text in _texts(lang)
        if re.search("[\u2012-\u2015]", text)
    ]
    report(problems, "a full stop, a comma or a colon")


def test_counts_have_a_right_plural():
    """W11: no "(s)", and "{n} files" only in a pair of _one and _many keys."""
    problems = []
    for key, text in _texts("en"):
        if re.search(r"\w\((?:s|es)\)", text):
            problems.append(f"{_at(key)} has '(s)'")
        elif not key.endswith("_many"):
            found = re.search(r"\{(\w+)\}\s+(?!(?:is|was|has|does|this)\b)[a-z]+s\b", text)
            if found:
                problems.append(f"{_at(key)} has {found.group()!r}")
        for end, other in (("_one", "_many"), ("_many", "_one")):
            if key.endswith(end) and key.removesuffix(end) + other not in i18n._STRINGS:
                problems.append(f"{_at(key)} has no {other} key")
    report(problems, "tn(key, n) with <key>_one and <key>_many, or 'Files: {n}'")


def test_notices_end_with_a_full_stop_and_buttons_do_not():
    """W5, W6: a notice is a sentence, a button is not."""
    buttons, problems = _buttons(), []
    for lang in i18n.LANGUAGES:
        for key, text in _texts(lang):
            # The detail of an error brings its own end.
            if key.startswith("notice_") and not text.endswith((".", ": {detail}")):
                problems.append(f"{_at(key)} ({lang}) has no full stop")
            if key in buttons and text.endswith("."):
                problems.append(f"{_at(key)} ({lang}) is a button with a full stop")
    report(problems, "a full stop at the end of a notice, none on a button")


def _type_problems(column: int, place: str, text: str) -> list[str]:
    text = " ".join(text.split()).casefold()
    problems = []
    for label in PLACEHOLDER_MAP:
        if label not in _TYPE_WORDS:
            problems.append(f"{label}: add its words to _TYPE_WORDS in this test and to {place}")
        elif _TYPE_WORDS[label][column] not in text:
            problems.append(f"{place} does not say {_TYPE_WORDS[label][column]!r} ({label})")
    return problems


def test_readme_names_every_type_in_hungarian():
    """W1, D7: README "Mit vesz ki" has each type of PLACEHOLDER_MAP in the left column."""
    table = _section(read("README.md"), "## Mit vesz ki", "\n## ")
    removed = "\n".join(
        line.split("|")[1] for line in table.splitlines() if line.startswith("|")
    )
    report(
        _type_problems(0, 'README.md, "Mit vesz ki", column "Kiveszi"', removed),
        "the types of redactor.PLACEHOLDER_MAP",
    )


def test_readme_names_every_type_in_english():
    """W1, D7: the English part of README has each type of PLACEHOLDER_MAP."""
    english = _section(read("README.md"), "# Technical documentation", "\n## ")
    # Without the second part of the paragraph: that says what stays.
    removed = _section(english, "It removes", ". ")
    report(
        _type_problems(1, 'README.md, "Technical documentation", "It removes ..."', removed),
        "the types of redactor.PLACEHOLDER_MAP",
    )


def test_manual_names_every_type():
    """W1, D7: the list of patterns in the manual has each type of PLACEHOLDER_MAP."""
    patterns = _section(read("manual.md"), "## Hungarian PII patterns", "\n## ")
    report(
        _type_problems(2, 'manual.md, "Hungarian PII patterns"', patterns),
        "the types of redactor.PLACEHOLDER_MAP",
    )


def test_type_words_have_no_old_type():
    """D7: the table of this test follows PLACEHOLDER_MAP."""
    report(
        [f"_TYPE_WORDS has {label}" for label in _TYPE_WORDS if label not in PLACEHOLDER_MAP],
        "the types of redactor.PLACEHOLDER_MAP",
    )


@pytest.mark.parametrize("name", ["README.md", "manual.md"])
def test_docs_have_the_number_of_name_labels(name):
    """D4: a number in a document is the number of rules in the code."""
    right = _name_label_count()
    text = read(name)
    found = list(re.finditer(r"(\d+\+?) Hungarian (?:field )?labels", text))
    assert found, f"{name} does not say '{right} Hungarian field labels'."
    problems = [
        f"{name}:{text.count(chr(10), 0, match.start()) + 1}: {match.group()!r}"
        for match in found
        if match.group(1) != str(right)
    ]
    report(problems, f"{right}, the number of alternatives in redactor._NAME_KEYWORDS")


def test_readme_title_is_the_app_name():
    """W1: the title of README is app_title."""
    title = read("README.md").splitlines()[0]
    problems = [] if title == f"# {i18n.text_in('hu', 'app_title')}" else [f"README.md:1: {title}"]
    report(problems, "app_title (hu) in gui/i18n.py")
