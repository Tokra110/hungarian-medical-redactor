"""Guards: each rule of redactor.py, and each fact about it, has one source."""

import ast
import re

import pytest
from one_source import ROOT, app_files, read, report, strings, tree, where

import redactor
from redactor import CUSTOM_TYPE, PLACEHOLDER_MAP, Stage

RULES = ROOT / "redactor.py"


OTHERS_USE = "the rules of redactor.py"


def _places(pattern: str, files) -> list[str]:
    regex = re.compile(pattern)
    return [
        f"{where(path, line)}: {text[:60]!r}"
        for path in files
        for line, text in strings(path)
        if regex.search(text)
    ]


_ACCENTS = "áéíóöőúüűÁÉÍÓÖŐÚÜŰ"
# Letters with and without accents in one class, in any order: "a-zá", "á-ű", "AÁB".
LETTERS = (
    rf"(?:a-z|A-Z)[^\[\]]*[{_ACCENTS}]|[{_ACCENTS}][^\[\]]*(?:a-z|A-Z)"
    rf"|[{_ACCENTS}]-[{_ACCENTS}]|(?i:aáb)"
)


@pytest.mark.parametrize(
    "pattern, allowed, use",
    [
        (r"REDACTED_", 1, "redactor.placeholder(label)"),
        (LETTERS, 2, "_UPPER and _LOWER in redactor.py"),
    ],
)
def test_rule_pieces_are_typed_once(pattern, allowed, use):
    """D4, D7: one placeholder text and one set of letter classes."""
    places = _places(pattern, app_files())
    report(places if len(places) > allowed else [], use)


# A pattern of a TAJ number, an e-mail address, a phone prefix or a PDF name.
PERSONAL = (
    r"(?:\\d(?:\{3\}|\\d\\d).*){3}|(?:\]|\\[wS])(?:[+*]|\{[\d,]+\})@"
    r"|\\\+36|\(\?:06\||\|06\b|\\\.\(?(?:\?[:i]+)?pdf"
)


def personal_patterns(files) -> list[str]:
    return _places(PERSONAL, [p for p in files if p.name not in ("redactor.py", "log_privacy.py")])


def test_patterns_of_personal_data_are_only_in_the_rules():
    """D4: no second rule for TAJ, e-mail, phone or the name of a PDF."""
    report(personal_patterns(app_files()), OTHERS_USE)


def separators(files) -> list[str]:
    """Repeated classes of only white space, a dash and a dot: what joins the parts of a name."""
    problems = []
    for path in files:
        for line, text in strings(path):
            for inside in re.findall(r"\[((?:\\.|[^\]\\])+)\]\)*[+*]", text):
                bare = re.sub(r"\\[stnr]|\s", "", inside).replace("\\", "")
                if {"-", "."} <= set(bare) <= set("-–—."):
                    problems.append(f"{where(path, line)}: {text[:60]!r}")
    return problems


def test_white_space_and_name_separator_are_typed_once():
    """D4: one inline white space and one name separator."""
    report(_places(r"\[ \\t", [RULES]), "_SPACE in redactor.py")
    places = separators(app_files())
    report(places if len(places) > 1 else [], "_HU_NAME_SEP in redactor.py")


def test_every_name_rule_ends_at_the_line_end():
    """D4: one separator for name parts. Only a labelled name may have a line break."""
    names = [name for name in vars(redactor) if re.fullmatch(r"_\w*NAME\w*_RE", name)]
    names = [name for name in names if "ID" not in name and "STAMP" not in name]
    assert len(names) >= 7
    text = "Név: Teszt Elek{0}Minta Mária{0}Dr. Teszt Elek{0}Minta Mária Dr.{0}"
    text += "| név | Teszt Elek{0}Minta |"
    problems = []
    for name in names:
        for match in getattr(redactor, name).finditer(text.format("\n") + " részére\nnév\n"):
            value = match.group(match.lastindex or 0)
            if "\n" in value:
                problems.append(f"redactor.py {name}: {value!r}")
    report(problems, "_HU_NAME_SEP and _LABELLED_NAME in redactor.py")


# One value for each type that a rule finds, as it can stand in a text and in a file name.
SAMPLES = {
    "NAME": "Beteg neve Teszt Elek",
    "TAJ": "lelet 123 456 788",
    "PHONE": "lelet 06 30 123 4567",
    "EMAIL": "lelet 2 teszt.elek@example.com",
    "DATE_OF_BIRTH": "szül. dátum 1980.01.02 lelet",
    "ADDRESS": "lelet 8412 Mintaváros",
    "ORGANIZATION": "lelet Hársfalvi Kórház",
    "DOCTOR_ID": "EESZT O41234",
    "COMPANY_ID": "lelet 01-09-100001",
    "RECORD_ID": "Naplószám 00001234",
}


def test_text_and_file_name_find_the_same():
    """D4: one rule chain for the text and the file name."""
    # Only the name model finds a LOCATION, and it does not read file names.
    assert set(SAMPLES) == set(PLACEHOLDER_MAP) - {"LOCATION"}
    problems = []
    for label, sample in SAMPLES.items():
        in_text = redactor._redact(sample, redactor._find_all_pii(sample).spans)
        assert redactor.placeholder(label) in in_text, in_text
        for name in (sample, sample.replace(" ", "_")):
            in_name = redactor.redact_filename(f"{name}.pdf").replace("_", " ")
            if in_name != in_text.replace("_", " "):
                problems.append(f"{label}: text {in_text!r}, file name {in_name!r}")
    report(problems, "_find_all_pii in redactor.py")


def test_every_type_and_stage_has_a_text():
    """D6, D7: the types and stages of redactor.py have their texts in gui/i18n.py."""
    from gui.i18n import text_in

    keys = [f"type_{label}" for label in (*PLACEHOLDER_MAP, CUSTOM_TYPE)]
    keys += [f"status_{stage}" for stage in Stage]
    problems = []
    for key in keys:
        for lang in ("hu", "en"):
            try:
                text = text_in(lang, key)
            except KeyError:
                text = ""
            if not text or text == key:
                problems.append(f"gui/i18n.py: no {lang} text for {key}")
    report(problems, "PLACEHOLDER_MAP, CUSTOM_TYPE and Stage in redactor.py")


MANUAL_NUMBERS = {
    "NER_CHUNK_CHARS": r"(\d+)-character chunk",
    "NER_OVERLAP_CHARS": r"(\d+)-character overlap",
    "NER_BOUNDARY_CHARS": r"within (\d+) characters of a first-pass boundary",
    "NER_TOKEN_LIMIT": r"(\d+)-token limit",
    "NER_CAPITALS_MIN_SCORE": r"score (\d\.\d+) or more \(`NER_CAPITALS_MIN_SCORE`",
    "NER_MIN_SCORE": r"NER_MIN_SCORE` \((\d\.\d+)",
    "BIRTH_CONTEXT_CHARS": r"birth keyword in the (\d+) characters before",
    "TAJ_CONTEXT_CHARS": r"TAJ label in the (\d+) characters before",
    "STAMP_ID_WINDOW_CHARS": r"within (\d+) characters of a name",
    "PERSON_LABEL_CHARS": r"label in the (\d+) characters before a name",
    "RECORD_ID_MIN_DIGITS": r"at least (\d+) digits",
    "TABLE_BATCH_SIZE": r"(?i)table_batch_size` ?(?:=|is|\() ?`?(\d+)|table_batch_size = (\d+)",
}


@pytest.mark.parametrize("constant", MANUAL_NUMBERS)
def test_manual_has_the_numbers_of_the_code(constant):
    """N6: the limits live in redactor.py, manual.md repeats them."""
    value = getattr(redactor, constant)
    problems = []
    found = 0
    for number, line in enumerate(read("manual.md").splitlines(), 1):
        for match in re.finditer(MANUAL_NUMBERS[constant], line):
            found += 1
            said = next(group for group in match.groups() if group)
            if float(said) != value:
                problems.append(f"manual.md:{number}: {said}, the code has {value}")
    if not found:
        problems.append(f"manual.md: no sentence matches {MANUAL_NUMBERS[constant]!r}")
    report(problems, f"{constant} in redactor.py")


def limits_typed_again(path) -> list[str]:
    """The numbers of the constants, typed as a number below them."""
    # 1 and 4 are too common, so these two are checked by the way they are used.
    common = ("TABLE_BATCH_SIZE", "RECORD_ID_MIN_DIGITS")
    values = {getattr(redactor, name) for name in MANUAL_NUMBERS if name not in common}
    module = tree(path)
    own = {
        id(node.value)
        for node in module.body
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") in MANUAL_NUMBERS
    }
    problems = []
    for node in ast.walk(module):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            if node.value in values and id(node) not in own:
                problems.append(f"{where(path, node.lineno)}: {node.value}")
        elif isinstance(node, ast.Assign) and "table_batch_size" in ast.unparse(node.targets[0]):
            if isinstance(node.value, ast.Constant):
                problems.append(f"{where(path, node.lineno)}: {ast.unparse(node)}")
        elif isinstance(node, ast.Compare) and "isdigit" in ast.unparse(node.left):
            if any(isinstance(part, ast.Constant) for part in node.comparators):
                problems.append(f"{where(path, node.lineno)}: {ast.unparse(node)[-20:]}")
    return problems


def test_limits_are_typed_once():
    """N6: the rules use the constants, not the numbers."""
    report(limits_typed_again(RULES), "the constants at the top of redactor.py")


def test_only_the_rules_file_knows_what_a_pdf_is():
    """D4: one test for the .pdf ending and one pattern for the file dialog."""
    others = [path for path in app_files() if path != RULES]
    report(
        _places(r"(?i)^\.?pdf$|\*\.pdf", others),
        "redactor.pdf_files(path) and redactor.PDF_PATTERNS",
    )


@pytest.mark.parametrize(
    "check, copy",
    [
        (personal_patterns, r"X = re.compile(r'\d{3}[- ]?\d{3}[- ]?\d{3}')"),
        (personal_patterns, r"X = re.compile(r'[a-z.]+@[a-z.]+')"),
        (personal_patterns, r"X = '(?:06|\\+36)'"),
        (personal_patterns, r"X = re.compile(r'.*\.pdf$')"),
        (lambda files: _places(LETTERS, files), "X = 'AÁBCDEÉ'"),
        (lambda files: _places(LETTERS, files), "X = '[a-zA-Zá-ű]'"),
        (lambda files: _places(LETTERS, files), "X = '[áéa-z]'"),
        (separators, r"X = r'[ \-.]+?'"),
        (separators, r"X = r'[\s\-–—.]+?'"),
        (lambda files: limits_typed_again(files[0]), "x = start - 60"),
        (lambda files: limits_typed_again(files[0]), "options.table_batch_size = 1"),
    ],
)
def test_the_guards_see_a_copy_that_comes_back(check, copy, tmp_path, monkeypatch):
    """D4, N6: each guard finds the copy in a scratch file."""
    import one_source

    path = tmp_path / "copy.py"
    path.write_text(copy, encoding="utf-8")
    monkeypatch.setattr(one_source, "ROOT", tmp_path)
    problems = check([path])
    assert problems and "copy.py:1" in problems[0]
