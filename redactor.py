import itertools
import logging
import os
import re
import threading
import unicodedata
from bisect import bisect_right
from io import BytesIO
from pathlib import Path
from dataclasses import dataclass
from enum import StrEnum
from typing import Callable, Iterable, NamedTuple

from app_info import APP_ID, display_log_path
from app_info import is_windows as _is_windows
from gui.i18n import get_language, t, text_in
from log_privacy import mask_file, remember_private, sanitize_log

_LOGGER = logging.getLogger(__name__)

# The limits of the rules and the models. Each number lives here once;
# manual.md repeats them and a test compares the two.
NER_TOKEN_LIMIT = 512  # the name model accepts no more
NER_CHUNK_CHARS = 800
NER_OVERLAP_CHARS = 200
NER_BOUNDARY_CHARS = 100  # second pass hits count only this near a chunk edge
# Hits that eat a clinical word (fragments of drug and lab names) score low, and
# names start to leak when the limit is about 0.8. Do not raise it without a new
# measurement.
NER_MIN_SCORE = 0.7
# The model does not know names in capitals, so each run of capital words is read
# again in normal letters. Drug and test names score lower there.
NER_CAPITALS_MIN_SCORE = 0.9
BIRTH_CONTEXT_CHARS = 80  # how far before a date a birth label counts
TAJ_CONTEXT_CHARS = 60  # how far before a number a TAJ label counts
STAMP_ID_WINDOW_CHARS = 60  # how far from a name a bare stamp ID counts
PERSON_LABEL_CHARS = 45  # how far before a name the label of a mother or patient counts
# Table row numbers ("Sorszám: 1") are shorter, so they survive.
RECORD_ID_MIN_DIGITS = 4
# When the table step fails, Docling drops every page in that batch, not
# only the failed one. With Docling's default of 4, one bad page cost four.
# The ONNX table model works page by page anyway, so 1 is no slower.
TABLE_BATCH_SIZE = 1


def _placeholder_text(name: str, number: int | None = None) -> str:
    end = f"_{number}" if number else ""
    return f"[REDACTED_{name}{end}]"


# The types that the automatic run finds.
PLACEHOLDER_MAP = {
    "NAME": _placeholder_text("NAME"),
    "TAJ": _placeholder_text("TAJ"),
    "PHONE": _placeholder_text("PHONE"),
    "EMAIL": _placeholder_text("EMAIL"),
    "DATE_OF_BIRTH": _placeholder_text("DOB"),
    "ADDRESS": _placeholder_text("ADDRESS"),
    "LOCATION": _placeholder_text("LOCATION"),
    "ORGANIZATION": _placeholder_text("ORG"),
    "DOCTOR_ID": _placeholder_text("DOCTOR_ID"),
    "COMPANY_ID": _placeholder_text("COMPANY_ID"),
    "RECORD_ID": _placeholder_text("RECORD_ID"),
}
# Only the manual redaction uses it, for a value that fits no other type.
CUSTOM_TYPE = "CUSTOM"


def placeholder(label: str, person: int | None = None) -> str:
    """The text that replaces a value of this type.

    person: which person of the document a name belongs to, see _number_people
    """
    if label == "NAME" and person:
        return _placeholder_text(label, person)
    if label == CUSTOM_TYPE:
        return _placeholder_text(CUSTOM_TYPE)
    if label not in PLACEHOLDER_MAP:
        raise ValueError(f"Unknown type of personal data: {label}")
    return PLACEHOLDER_MAP[label]


FIRST_PERSON = placeholder("NAME", 1)  # the example in the help texts


class Stage(StrEnum):
    """Where a file is in the queue. The text of each one is `status_<value>`."""

    QUEUED = "queued"
    CONVERTING = "converting"
    REDACTING = "redacting"
    DONE = "done"
    PARTIAL = "partial"
    FAILED = "failed"


@dataclass
class PiiSpan:
    start: int
    end: int
    label: str
    text: str
    score: float | None = None  # NER confidence; None for regex spans


@dataclass
class FileEvent:
    """Structured per-file progress event for GUI consumers.

    counts: per-label redaction counts, only set on DONE and PARTIAL
    error: why it failed, or on PARTIAL what is missing from the saved output
    """

    path: str
    stage: Stage
    counts: dict[str, int] | None = None
    output_name: str | None = None
    error: str | None = None


class PartialConversionError(RuntimeError):
    """Docling lost part of a document, and this caller has no way to report it."""

    def __init__(self, problems: list[str]):
        super().__init__("Incomplete conversion: " + "; ".join(problems))
        self.problems = problems


# --- Input files ---

PDF_PATTERNS = "*.pdf *.PDF"  # for a file dialog


def pdf_files(path: str | Path) -> list[str]:
    """A PDF file gives itself, a folder the PDFs directly in it, the rest nothing."""
    path = Path(path)
    if path.is_dir():
        try:
            children = [child for child in sorted(path.iterdir()) if child.is_file()]
        except OSError:  # a folder that this user may not read
            return []
        return [pdf for child in children for pdf in pdf_files(child)]
    return [str(path)] if path.is_file() and path.suffix.lower() == ".pdf" else []


# --- Regex patterns for Hungarian PII ---

# How far a value may reach. Free text (names, addresses, institutions) ends at
# the line end, or it takes the next label or date with it. Numbers with a fixed
# shape (TAJ, phone) may wrap over a line, because half a number must not leak.
# A label may always be on another line than its value. Free text has one line
# break only where the rest of the value is sure: see _LABELLED_NAME and the
# address rules.

_UPPER = "A-ZÁÉÍÓÖŐÚÜŰ"
_LOWER = "a-záéíóöőúüű"
_SPACE = r"[^\S\r\n]"  # white space inside a line, a no-break space too
_LINE_BREAK = rf"{_SPACE}*\r?\n{_SPACE}*"

# Hungarian endings that can follow a name or a place.
_CASE_ENDINGS = frozenset(
    "n on en ön ra re ára ére ba be ban ben ból ből ról ről tól től nál nél"
    " hoz hez höz nak nek val vel ért ig kor ként vá vé".split()
)
# Endings of names only. They are short, so they fit many other words too.
_NAME_ENDINGS = frozenset("né t ot et at öt ék é i a e ja je".split())
# -val, -vel, -vá and -vé copy the last consonant: Pállal, Elekkel, Kováccsal.
_DOUBLING_ENDINGS = ("al", "el", "á", "é")
_DIGRAPHS = ("cs", "dz", "gy", "ly", "ny", "sz", "ty", "zs")

_TAJ_RE = re.compile(r"\b(\d{3})[-\s]?(\d{3})[-\s]?(\d{3})\b")
_TAJ_CONTEXT_RE = re.compile(
    r"(?i)taj[-\s]?sz[aá]m|(?<!\w)taj(?!\w)|t[aá]rsadalombiztos[ií]t[aá]si|tb\s*sz[aá]m"
    r"|biztos[ií]t[aá]si\s*sz[aá]m"
)

# After its label a number counts also when it is misread or typed wrong, or has each
# digit in a box: "O12 345 6l8", "1|2|3|4|5|6|7|8|8".
_LABELLED_TAJ_RE = re.compile(
    r"(?i:(?<!\w)taj(?:[\s-]*sz[aá]ma?)?(?!\w))[\s:.|*_\\]{0,12}"
    r"(?=(?:[OolI |.-]{0,4}\d){6})((?:[\dOolI][ |.-]{0,3}){8,9}[\dOolI])(?!\w)"
)

# "06" is no phone prefix inside a longer number ("20280630..."), as the month
# of a date ("2028-06-30-123...") or in a lab value ("0,06").
_PHONE_PREFIX = (
    rf"(?:\+36|(?<!\d)0036|(?<!\d)(?<!(?:19|20)\d\d(?:[-./_]|{_SPACE}))(?<!\b0[.,])06)"
)
_PHONE_AREA = r"(?:1|[2-9]\d)"
_PHONE_RE = re.compile(
    # +36/06-prefixed numbers, bare mobile numbers like "30/123-4567",
    # and institutional landlines emitted by medical forms. Those commonly use
    # either a parenthesized area code or area/subscriber slash notation. The
    # final slash group is an extension, not part of another identifier.
    rf"{_PHONE_PREFIX}[-\s.]?{_PHONE_AREA}[-\s.]?\d{{3}}[-\s.]?\d{{2,4}}"
    # "0630/123-4567", "(06 30) 123 4567", "+36 (30) 123-4567". Slashes also
    # stand in dates, so here the last group is complete.
    rf"|(?:{_PHONE_PREFIX}[-\s./]?{_PHONE_AREA}"
    rf"|\(\s*{_PHONE_PREFIX}[-\s./]?{_PHONE_AREA}\s*\)"
    rf"|{_PHONE_PREFIX}\s?\(\s*{_PHONE_AREA}\s*\)"
    rf"|\(\s*{_PHONE_PREFIX}\s*\)\s?{_PHONE_AREA})"
    r"\s?[-./]?\s?\d{3}[-\s.]?\d{3,4}\b"
    r"|\b(?:20|30|31|50|70)\s?/\s?\d{3}[-\s.]?\d{4}\b"
    r"|\(\s*(?:06|1|[2-9]\d)\s*\)\s*\d{2}\s*[-–—]\s*\d{3}\s*[-–—]\s*\d{3,4}\b"
    r"|\b(?:1|[2-9]\d)\s*/\s*\d{3}\s*[-–—]\s*\d{3,4}(?:\s*/\s*\d{1,4})?\b"
)
# After a label the number needs no prefix, and it can wrap after a hyphen:
# "Tel.: (1) 555-0123 Fax: (1) 555-0199". Without a label that is a lab value.
_PHONE_SEP = rf"(?:{_SPACE}*[-–/.]?{_SPACE}*|[-–/]\s*)"
# The digits after the area in any other groups: "+36 30 5550 123", "30 55 50 123".
_PHONE_GROUPS = rf"(?=(?:[ \-–/]?\d){{7}}(?!\d))(?:[ \-–/]?\d{{2,4}}){{2,3}}"
_GROUPED_PHONE_RE = re.compile(
    rf"{_PHONE_PREFIX}(?!\s?[./]\s?\d\d\s?[./])[ \-–/]?(?:20|30|31|50|70){_PHONE_GROUPS}(?!\d)"
)
_LABELLED_PHONE_RE = re.compile(
    r"(?i)(?<!\w)(?:tel(?:efon)?(?:sz[aá]ma?)?|(?:telefonos\s*)?el[eé]rhet[oő]s[eé]ge?|phone|fax|mobil(?:sz[aá]m)?)[.:\s]*+"
    rf"(\(?(?:(?:\+?36|0036|06){_PHONE_SEP})?\(?{_PHONE_AREA}\)?"
    rf"(?:{_PHONE_SEP}\d{{3}}{_PHONE_SEP}\d{{3,4}}|{_PHONE_GROUPS})(?!\d))"
)
# More numbers after a phone number: "Tel.: (1) 555-0123, 82-555-012; 82-555-013".
_NEXT_PHONE_RE = re.compile(
    rf"(?=[\s/]*[,;])[\s,;/]+(\(?{_PHONE_AREA}\)?{_PHONE_SEP}\d{{3}}{_PHONE_SEP}\d{{3,4}}(?!\d))"
)
# The part before the @ has at most 64 characters. Without that limit a long
# run of letters takes minutes.
_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]{1,64}@[a-zA-Z0-9.-]{1,255}\.[a-zA-Z]{2,}")

# 1980.01.02, 1980. 1. 2., 1980-01-02, 1980. I. 2.
_DATE_NUMERIC_RE = re.compile(
    rf"\b(?:19|20)\d{{2}}{_SPACE}?[.\-/]\s?(?:1[0-2]|0?[1-9]|(?:I{{1,3}}|I?V|VI{{1,3}}|I?X|XI{{1,2}}))"
    rf"{_SPACE}?[.\-/]\s?(?:3[01]|[12]\d|0?[1-9])(?!\d)"
)
# 02.01.1980 and 02/01/1980, on papers from abroad.
_DATE_DAY_FIRST_RE = re.compile(
    r"(?<![\d./-])(?:3[01]|[12]\d|0?[1-9])([./-])\s?(?:1[0-2]|0?[1-9])\1\s?(?:19|20)\d{2}(?![\d/-])"
)

_HU_MONTHS_ONLY = (
    r"janu[aá]r|febru[aá]r|m[aá]rcius|m[aá]jus|j[uú]nius"
    r"|augusztus|szeptember|okt[oó]ber|november|december"
)
_HU_MONTHS_OR_NAMES = r"[aá]prilis|j[uú]lius"  # first names too
_HU_MONTHS = rf"(?:{_HU_MONTHS_ONLY}|{_HU_MONTHS_OR_NAMES})"
# How the name of a month starts, in Hungarian, English and German.
_MONTH_STARTS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "maj": 5, "may": 5, "mai": 5, "jun": 6,
    "jul": 7, "aug": 8, "sze": 9, "sep": 9, "okt": 10, "oct": 10, "nov": 11, "dec": 12, "dez": 12,
}  # fmt: skip
_MONTH_WORD = (
    r"(?:jan|feb|m[aáä]r|[aá]pr|m[aá]j|ma[iy]|j[uú]n|j[uú]l|aug|sze|sep|okt|oct|nov|de[cz])[^\W\d_]{0,8}"
)
_DATE_TEXT_RE = re.compile(
    # 1980. január 2., 1980. jan. 2., 1980 jan 2
    rf"\b(?:19|20)\d{{2}}\.?\s*{_MONTH_WORD}\.?\s*(?:3[01]|[12]\d|0?[1-9])(?!\d)"
    # 2 January 1980, 2. Januar 1980
    rf"|\b(?:3[01]|[12]\d|0?[1-9])\.?{_SPACE}+{_MONTH_WORD}\.?,?{_SPACE}+(?:19|20)\d{{2}}\b",
    re.IGNORECASE,
)
# 1980 01 02, and 1980 év 1 hó 2 nap on forms.
_DATE_SPACED_RE = re.compile(
    rf"\b(?:19|20)\d{{2}}(?:{_SPACE}(?:0[1-9]|1[0-2]){_SPACE}(?:0[1-9]|[12]\d|3[01])(?![\d.,])"
    rf"|{_SPACE}*[eé]v{_SPACE}*\d{{1,2}}{_SPACE}*h[oó](?:nap)?{_SPACE}*\d{{1,2}}(?={_SPACE}*nap))"
)
_DATE_PATTERNS = (_DATE_NUMERIC_RE, _DATE_DAY_FIRST_RE, _DATE_TEXT_RE, _DATE_SPACED_RE)

_STREET_TYPES = (
    # "oltási sor 3" is a vaccination, not a street
    r"(?:u\.|(?:krt|ltp|stny)\.|(?:utca|[uú]t|t[eé]r|k[oö]r[uú]t|fasor|k[oö]z|(?<!olt[aá]si\s)sor|"
    r"d[uű]l[oő]|major|telep|lak[oó]telep|s[eé]t[aá]ny|rakpart|kapu|park|lejt[oő])\.?)"
)

# The words that stand beside a value in a patient box. A name or a town never
# contains one, so that the next label on the same line stays. Do not add words
# that are real surnames, such as Orvos.
_FORM_LABEL_WORDS = (
    r"(?:lakc[ií]m|c[ií]m|telefon(?:sz[aá]m)?|tel|mobil(?:sz[aá]m)?|fax|e-?mail|taj"
    r"|neme?|kor|[eé]letkor|ir[aá]ny[ií]t[oó]sz[aá]m|lak[oó]hely|[aá]lland[oó]"
    r"|tart[oó]zkod[aá]si|foglalkoz[aá]s|sz[uü]let[eé]s"
    r"|sz[uü]letett|sz[uü]let[eé]si|sz[uü]l|anyja|mintav[eé]tel"
    r"|vizsg[aá]lati?|lelet|leletsz[aá]m|napl[oó](?:sor)?sz[aá]m|sorsz[aá]m|d[aá]tum"
    r"|azonos[ií]t[oó]|[aá]llampolg[aá]rs[aá]g|bek[uü]ld[oő]|kezel[oő]"
    rf"|diagn[oó]zis|oszt[aá]ly|{_HU_MONTHS_ONLY})"
)
# "Július" is a month only beside a year or a day, else it is a part of the name.
_YEAR_BEFORE = r"(?:(?<=(?:19|20)\d\d[\s.\-])|(?<=(?:19|20)\d\d\.\s))"
_DAY_AFTER = rf"(?=\.?{_SPACE}*(?:0?[1-9]|[12]\d|3[01])(?!\d|{_SPACE}*(?:\d|[eé]v)))"
_NOT_LABEL = (
    # A capital first: this check is quick, and most places in a text fail it.
    rf"(?=[{_UPPER}])(?!(?i:{_FORM_LABEL_WORDS})(?!\w))"
    rf"(?!{_YEAR_BEFORE}(?i:{_HU_MONTHS_OR_NAMES})(?!\w))"
    rf"(?!(?i:{_HU_MONTHS_OR_NAMES})(?!\w){_DAY_AFTER})"
)

# 5, 12-14, 5. 3, 12/3, 12/A, 12345/2 (a plot). The second number is not the
# start of a longer one, so a date after the address stays.
_HOUSE_NUMBER = (
    rf"(?:\d{{5,6}}/\d{{1,4}}(?!\d)|\d{{1,4}}(?:{_SPACE}*[./\-–]?{_SPACE}*\d{{1,3}}(?!\d))?)"
    r"(?:/?[A-Z](?!\w))?"
)
# "II. em. 4.", "3. emelet 2. ajtó", "fszt. 2.", "em / 8 a", "II/4.", "1/3".
_DOOR = rf"{_SPACE}*[,/]?{_SPACE}*\d{{1,3}}(?![\d/-]|\.\d)(?:{_SPACE}*\.?{_SPACE}*(?:ajt[oó]|[a-d])(?!\w))?"
_FLOOR = (
    rf"(?i:(?:{_SPACE}*[.,]?{_SPACE}*(?:(?:[IVX]{{1,4}}|\d{{1,2}}|[A-Z](?=\.?{_SPACE}*l)){_SPACE}*\.?{_SPACE}*)?"
    rf"(?:em(?:elet)?|lph|l[eé]pcs[oő]h[aá]z|fsz(?:i?nt|t)?|f[oö]ldszint|mfszt?)(?!\w)\.?(?:{_DOOR})?"
    rf"|{_SPACE}*[.,]?{_SPACE}+(?:[IVX]{{1,4}}|\d{{1,2}})\.?/\d{{1,3}}(?![\d/-]|[.,]\d)"
    rf"|/\d{{1,3}}(?![\d/-]|[.,]\d))*)"
)
# "Műtét u. 3 nap": here "u." means "after".
_NO_TIME = rf"(?!\d+\.?{_SPACE}*-?(?:nap|h[eé]t|[oó]r[aá]|h[oó]nap|perc|[eé]v))"
# The year of a date from abroad ("02.01.1980 Labor") is no postal code.
_NO_DAY_FIRST = r"(?<!\d\d[./-])(?<!\d\d[./-]\s)"
_ADDRESS_STREET_RE = re.compile(
    # the town before the street, in capitals too: "8412 MINTAVÁROS, " and "Mintaváros, "
    rf"(?:\b{_NO_DAY_FIRST}[1-9]\d{{3}}{_SPACE}+[\w-]+,?{_SPACE}+"
    rf"|(?-i:(?<!\w){_NOT_LABEL}[{_UPPER}]\w+)(?:{_SPACE}+[IVX]+\.{_SPACE}*ker(?:[uü]let|\.)?)?,{_SPACE}+)?"
    # "Harang utca 5", "Harang E. u. 5", "Harang. u. 5"
    rf"\b[{_UPPER}][{_LOWER}]+(?:{_SPACE}+[{_UPPER}]\.)?(?:\.{_SPACE}*|{_SPACE}+)"
    rf"{_STREET_TYPES}{_SPACE}*{_NO_TIME}{_HOUSE_NUMBER}{_FLOOR}",
    re.IGNORECASE,
)
# The same with one line break. Here the name needs its capital, and a number
# below the street stands alone in its line, so it is not a date or a result.
_ADDRESS_WRAPPED_STREET_RE = re.compile(
    rf"\b(?-i:[{_UPPER}](?:[{_LOWER}]+|[{_UPPER}]+))"
    rf"(?:{_LINE_BREAK}{_STREET_TYPES}{_SPACE}*{_NO_TIME}{_HOUSE_NUMBER}{_FLOOR}"
    rf"|{_SPACE}+{_STREET_TYPES}{_LINE_BREAK}\d{{1,3}}(?:/?[A-Z])?(?=\.?{_SPACE}*(?:\n|$)))",
    re.IGNORECASE,
)
_NOT_TOWN = rf"(?!(?i:{_FORM_LABEL_WORDS}|{_HU_MONTHS})(?!\w))"
_TOWN = rf"{_NOT_TOWN}[{_UPPER}][{_LOWER}]+"
_POSTAL_CITY_RE = re.compile(rf"\b{_NO_DAY_FIRST}([1-9]\d{{3}}){_SPACE}+{_TOWN}")
# "1500" above "Leukocyta" is a result, so a line break needs an address label.
_POSTAL_WRAPPED_CITY_RE = re.compile(rf"\b([1-9]\d{{3}}){_LINE_BREAK}{_TOWN}")
_ADDRESS_LABEL = r"(?i:(?<!\w)(?:lakc[ií]m|c[ií]m|lak[oó]?hely)e?(?!\w))"
_ADDRESS_LABEL_RE = re.compile(_ADDRESS_LABEL)
# After a label a street needs no type: "Lakcím: 8412 Mintaváros Harang 20".
_LABELLED_ADDRESS_RE = re.compile(
    rf"{_ADDRESS_LABEL}[\s:|.]*+((?:HU?{_SPACE}?-{_SPACE}?)?[1-9]\d{{3}}"
    rf"(?:,?{_SPACE}+(?:{_NOT_LABEL}[\w.\-]+|u\.?(?!\w))){{2,5}}?"
    rf",?{_SPACE}+\d{{1,3}}(?:-\d{{1,3}})?(?!\d|[./-]\d{{2}})(?:/?[A-Za-z](?!\w))?{_FLOOR})"
)

# "*+" never gives a character back. No value starts with one of these, and
# without it a wide empty column takes seconds.
# The converter writes "_" as "\_" and can set a label in bold ("**Név:** ").
_FIELD_SEP = r"[\s_\\:.|·…*]*+"

_NAME_KEYWORDS = (
    # birth name
    r"(?:sz[uü]l(?:et[eé]si)?\s*n[eé]v[eé]?"
    r"|le[aá]nykori\s*n[eé]v[eé]?"
    # mother's name
    r"|anyja\s*n[eé]v[eé]?"
    r"|any[aá]n[eé]v"
    r"|anyja\s*sz[uü]l(?:et[eé]si)?\s*n[eé]v[eé]?"
    r"|a\.\s*n[eé]v"
    # patient name
    r"|beteg\s*n[eé]v[eé]?"
    r"|p[aá]ciens\s*n[eé]v[eé]?"
    r"|kezelt\s*n[eé]v[eé]?"
    r"|vizsg[aá]lt\s*szem[eé]ly"
    r"|vizsg[aá]lt\s*n[eé]v[eé]?"
    r"|ell[aá]tott\s*n[eé]v[eé]?"
    r"|gondozott\s*n[eé]v[eé]?"
    r"|[uü]gyf[eé]l\s*n[eé]v[eé]?"
    r"|kliensn[eé]v"
    r"|kliens\s*n[eé]v[eé]?"
    # generic name field
    r"|n[eé]v"
    # insured
    r"|biztos[ií]tott\s*n[eé]v[eé]?"
    # legal representative
    r"|t[oö]rv[eé]nyes\s*k[eé]pvisel[oő]\s*n[eé]v[eé]?"
    r"|hozz[aá]tartoz[oó]\s*n[eé]v[eé]?"
    r"|kapcsolattart[oó]\s*n[eé]v[eé]?"
    # referrer
    r"|beutal[oó]\s*orvos"
    r"|k[eé]r[oő]\s*orvos"
    r"|h[aá]zi\s*orvos"
    # clinician context labels
    r"|bek[uü]ld[oő]\s*orvos"
    r"|kezel[oő]\s*orvos"
    r"|valid[aá]l[oó]"
    r"|vizsg[aá]latot\s*v[eé]gezte"
    r"|leletez[oő]\s*orvos"
    # signed declarations ("Alulírott <name> igazolom...")
    r"|alul[ií]rott"
    r")"
)
_HU_WORD = rf"[{_UPPER}][{_LOWER}]+(?:n[eé])?"
_HU_NAME_PART = rf"{_NOT_LABEL}{_HU_WORD}"
# ALL-CAPS variant: OCR'd receipts/headers print names as "MINTA-HORVATH ARON"
# (often accent-stripped). Only ever used label- or context-anchored: bare
# caps word pairs are everywhere in document headers.
_HU_NAME_PART_UC = rf"{_NOT_LABEL}[{_UPPER}]{{2,}}(?:N[EÉ])?"
_HU_NAME_PART_ANY = rf"(?:{_HU_NAME_PART}|{_HU_NAME_PART_UC})"
# The one separator between the parts of a name.
_HU_NAME_SEP = rf"(?:{_SPACE}|[\-–—.])+?"
_HU_FULL_NAME = rf"(?:{_HU_NAME_PART}{_HU_NAME_SEP}){{1,4}}{_HU_NAME_PART}"
_HU_FULL_NAME_UC = rf"(?:{_HU_NAME_PART_UC}{_HU_NAME_SEP}){{1,4}}{_HU_NAME_PART_UC}"
# Case-explicit alternatives, wrapped in (?-i:) where the surrounding pattern
# is (?i). Letting the case-insensitive flag reach the name classes makes
# [A-Z][a-z]+ match anything ("Megnevezés" → keyword "nev" + "name" "ezés...").
_HU_FULL_NAME_ANYCASE = rf"(?:{_HU_FULL_NAME}|{_HU_FULL_NAME_UC})"
# Where a name starts when no label stands before it. Without this check a caps
# label counts as a name from its second letter on ("LAKCÍM", "AKCÍM").
_NAME_START = rf"(?<![{_UPPER}])"


def _labelled_name(part: str) -> str:
    """A full name, which may have one line break where the rest is surely a name."""
    below = rf"{_LINE_BREAK}(?!(?i:{_NAME_KEYWORDS})(?!\w))"
    some = rf"{part}(?:{_HU_NAME_SEP}{part}){{0,3}}"
    word = rf"{part}(?:-{part}){{0,3}}"
    return (
        # after a hyphen: "Teszt-" above "Minta Elek"
        rf"{some}{_SPACE}*[\-–—]{below}{some}"
        rf"|(?:{part}{_HU_NAME_SEP}){{1,4}}{part}"
        # one word, and below it nothing but one or two: "Teszt" above "Elek"
        rf"|{word}{below}{part}(?:{_HU_NAME_SEP}{part})?(?={_SPACE}*(?:[\n|]|$))"
    )


# Only where a label says that a name follows. A title can stand alone in the
# line above the name.
_NAME_TITLE = r"(?i:dr|[oö]zv|id|ifj)(?!\w)\.?"
_LABELLED_NAME = (
    rf"(?:{_NAME_TITLE}(?:{_LINE_BREAK}|{_SPACE}*)){{0,2}}"
    rf"(?:{_labelled_name(_HU_NAME_PART)}|{_labelled_name(_HU_NAME_PART_UC)})"
)

_NAME_FIELD_RE = re.compile(
    rf"(?i)(?<![{_LOWER}]){_NAME_KEYWORDS}{_FIELD_SEP}(?-i:({_LABELLED_NAME}))",
)

_NAME_TABLE_RE = re.compile(
    rf"(?i)\|\s*{_NAME_KEYWORDS}\s*\|\s*(?-i:({_LABELLED_NAME}))\s*\|",
)

# "<NAME> részére" (made out to <name>): receipts and certificates carry the
# patient name in free text with no field label, frequently in ALL CAPS.
# Capped at 3 name parts: with the match anchored at "részére", the regex
# would otherwise greedily pull preceding non-name words into the name.
_NAME_RESZERE_RE = re.compile(
    rf"{_NAME_START}((?:{_HU_NAME_PART_ANY}{_HU_NAME_SEP}){{1,2}}{_HU_NAME_PART_ANY})"
    rf"{_SPACE}+(?i:r[eé]sz[eé]re)\b"
)

# Doctor names: "Dr." prefix ("Dr. Minta Éva", "Dr.Minta", "dr.Teszt Elek")
# or suffix ("Minta Éva Dr."). NER usually catches these but misses some near
# chunk boundaries; this is the deterministic backstop.
_HU_NAME_ONE_PLUS = rf"{_HU_NAME_PART_ANY}(?:{_HU_NAME_SEP}{_HU_NAME_PART_ANY}){{0,4}}"
_HU_NAME_TWO_PLUS = rf"{_HU_NAME_PART_ANY}(?:{_HU_NAME_SEP}{_HU_NAME_PART_ANY}){{1,4}}"
_DR_PREFIX_NAME_RE = re.compile(rf"\b[Dd][Rr]\b\.?{_SPACE}*({_HU_NAME_ONE_PLUS})")
_DR_SUFFIX_NAME_RE = re.compile(
    rf"{_NAME_START}({_HU_NAME_TWO_PLUS}){_SPACE}+[Dd][Rr]\.?(?![A-Za-z])"
)
# People of a hospital that are no doctors: as a label, or as a title after a name.
_STAFF = (
    r"(?:szak)?asszisztens|n[oő]v[eé]r|[aá]pol[oó](?:n[oő])?|gy[oó]gytorn[aá]sz|v[eé]d[oő]n[oő]"
    r"|dietetikus|gy[oó]gyszer[eé]sz|logop[eé]dus|ment[oő]tiszt|optometrista|pszichol[oó]gus"
    r"|radiogr[aá]fus|sz[uü]l[eé]szn[oő]"
)
# Clinician title right after a multi-part name ("Kis Éva Asszisztens",
# OCR-garbled signature blocks NER whiffs on). Requires 2+ name parts so a
# lone capitalized word before a title ("Konzulens orvos") never matches.
_TITLE_SUFFIX_NAME_RE = re.compile(
    rf"{_NAME_START}({_HU_NAME_TWO_PLUS}){_SPACE}+"
    rf"(?i:szakorvos|adjunktus|f[oő]orvos|orvos|rezidens|{_STAFF})\b"
)

# Institutions that the name model does not know ("Hársfalvi Szent Anna
# Kórház"): the capitalised words directly before an institution word. No dot
# between them, so the sentence before stays ("Pneumonia. Kórházba utaltuk").
# One word alone must end in -i ("Mintavárosi Kórház"), else it is any first
# word of a sentence or a drug ("Beteg Kórházban", "Augmentin Gyógyszertárból").
_INSTITUTION_WORDS = (
    # also Gyermekkórház
    rf"(?i:[{_LOWER}]*k[oó]rh[aá]z(?:ak)?|klinik[aá]|rendel[oő]int[eé]zet|szakrendel[oő]"
    r"|eg[eé]szs[eé]gk[oö]zpont|egyetem|szanat[oó]rium|gy[oó]gyszert[aá]r)"
)
_INSTITUTION_SEP = rf"(?:{_SPACE}+|[\-–—])"
_INSTITUTION_RE = re.compile(
    rf"(?<!\w)(?:(?:(?!(?:A|A[Zz]|E[Gg][Yy]|E[Zz])(?!\w))"
    rf"(?:Szt\.|{_HU_NAME_PART_ANY}){_INSTITUTION_SEP}){{2,5}}"
    rf"|{_NOT_LABEL}(?:[{_UPPER}][{_LOWER}]*i|[{_UPPER}]+I){_INSTITUTION_SEP})"
    rf"{_INSTITUTION_WORDS}(?i:j?[aá])?(?i:{'|'.join(sorted(_CASE_ENDINGS))}|t|[aoe]t)?(?!\w)"
)

# Doctor stamp/registry IDs: "EESZT: O41234", and short numeric IDs in parens
# directly after a name ("Kovácsné Kis Mária (30001)", "(azonosító: 200001)").
# The name itself is redacted separately; the ID re-identifies the doctor via
# the public EESZT registry, so it must go too.
_EESZT_ID_RE = re.compile(r"(?i)\bEESZT\s*:?\s*\(?\s*([A-Z]?\d{4,7})\b")
# "Pecsét: 41234", "Pecsétszám: 41234", "P.H. 41234".
_STAMP_FIELD_RE = re.compile(rf"(?i:pecs[eé]t(?:sz[aá]ma?)?|(?<!\w)p\.{_SPACE}?h\.)[\s:.]{{1,4}}([A-Z]?\d{{5,6}})\b")
# The national number of a doctor, "O41234", also with no name beside it. A
# diagnosis with an O has four digits at most.
_NATIONAL_DOCTOR_ID_RE = re.compile(r"\b(O\d{5})\b")
_NAME_PAREN_ID_RE = re.compile(
    rf"{_HU_WORD}\s*\.?\s*\(\s*(?:azonos[ií]t[oó]\s*:?\s*)?([A-Z]?\d{{5,7}})\s*\)"
)
# Bare stamp ID in signature blocks: "Fehér Éva  O41234 adjunktus". The
# letter+5-digit EESZT stamp format directly after a name part.
_NAME_BARE_STAMP_RE = re.compile(rf"{_HU_WORD}\s+([A-Z]\d{{5}})\b")

# Company identifiers: cégjegyzékszám (##-##-######) and adószám (########-#-##).
_COMPANY_REG_RE = re.compile(r"\b\d{2}-\d{2}-\d{6}\b")
_COMPANY_TAX_RE = re.compile(r"\b\d{8}-[1-5]-\d{2}\b")

# A caption printed under its value, alone on the next line ("Teszt Elek" above
# "Beteg neve"). The text reads top to bottom, so the value comes first, and the
# field rules above only read a label before its value. These are their mirror.
_CAPTION_BELOW = rf"{_SPACE}*+\n\s*+(?:[#\-*]+{_SPACE}*)?"
_CAPTION_END = rf"{_SPACE}*+(?::{_SPACE}*+)?(?=\n|$)"

# Medical record/log/document numbers: label-anchored values and the composite
# EESZT form <institution>-<year>-<serial>. Values allow inner spaces ("1 2 3 4"
# on dot-matrix lab prints), a slash ("10001/2021"), or a letter prefix
# ("V10000001"). At least RECORD_ID_MIN_DIGITS digits.
_RECORD_ID_LABELS = (
    r"(?:napl[oó](?:sor)?sz(?:[aá]m|(?=\.))|sorsz[aá]m|ambul[aá]ns\s*lap\s*sz[aá]m"
    r"|rendel[eé]s\s*azonos[ií]t[oó]|munkasz[aá]m|iktat[oó]sz[aá]m|[uü]gyiratsz[aá]m|v[eé]detts[eé]gi\s*igazolv[aá]ny\s*sz[aá]m)a?"
)
_RECORD_ID_FIELD_RE = re.compile(
    rf"(?i)(?<![{_LOWER}]){_RECORD_ID_LABELS}{_FIELD_SEP}"
    rf"([A-Z]?\d(?:[\d /–-]{{0,16}}\d){{{RECORD_ID_MIN_DIGITS - 1},}})"
)
# The number of a whole document, such as a vaccination certificate. Nothing
# else is that long: a product code has 14 digits.
_DOCUMENT_ID_RE = re.compile(r"(?<!\d)\d{18,}(?!\d)")
# A code with letters or dashes: "K-2026-00123", "AB01234567", "2026/00123". Each
# piece has a digit, and a date after the code is no piece of it.
_CODE = (
    rf"(?=(?:[^\d\n]{{0,6}}\d){{4}})(?:[A-Z]{{1,5}}(?:[-/]|{_SPACE})?)?\d[A-Z0-9]*"
    # "26-ABC-3071": a piece with letters only stands between two dashes
    r"(?:[-/][A-Z]{1,5}(?=[-/]\d))?"
    rf"(?:(?:[-/]|{_SPACE}(?!(?:19|20)\d\d{_SPACE}?[.\-/]|\d{{1,2}}[.:]))[A-Z]{{0,4}}\d[A-Z0-9]*(?![.,]\d))*"
)
# Whose number it is, or on which paper. Numbers of devices and drugs are left out.
_OWN_NUMBER = (
    r"(?:napl[oó]|karton|(?:e-?)recept|sorsz[aá]ma?|(?:[uü]gyf[eé]l|beteg|p[aá]ciens)k[oó]d"
    r"|(?:t[oö]rzs|eset|napl[oó]|d[ií]jbek[eé]r[oő]\s*|[uü]gy|karton|k[oó]rlap|iktat[oó]|lelet|minta|kenet|vizsg[aá]lati|sz[oö]vettani"
    r"|ambul[aá]ns|beutal[oó]|rendel[eé]s|igazolv[aá]ny|[uú]tlev[eé]l|k[oö]tv[eé]ny|(?:bank)?sz[aá]mla"
    r"|bizonylat|nyilv[aá]ntart[aá]si|regisztr[aá]ci[oó]s|ig\.|p[aá]ciens|beteg)\s*-?sz[aá]ma?"
    r"|(?!(?:gy[aá]rt|eszk[oö]z|term[eé]k|gy[oó]gyszer|int[eé]zm|szervez|oszt[aá]ly|egys[eé]g|rendel[oő]"
    r"|elj[aá]r|szolg[aá]lt|munk[aá]ltat))[^\W\d_]{2,20}\s?-?azonos[ií]t[oó](?:\s*jele?|\s*sz[aá]ma?|ja)?"
    r"|vonalk[oó]d|karszalag|accession(?:\s*(?:no|number))?"
    r"|(?:passport|patient|sample|case|record|aufnahme|member|insurance|policy|versicherungs|patienten|fall)"
    r"[\s-]*(?:id|no|number|nummer|zahl))"
)
_OWN_NUMBER_RE = re.compile(
    rf"(?i:(?<!\w){_OWN_NUMBER}(?!\w)){_FIELD_SEP}(?!OGY)({_CODE})(?!\w)"
)
# "Azonosító" alone can also stand beside the code of an institution, which has
# digits only, or beside a device. So the code needs letters here.
_LETTER_CODE = r"[A-Z]{1,5}-?\d{2,}(?:-?\d+)*"
_ID_ABOVE_LABEL_RE = re.compile(
    rf"\b{_LETTER_CODE}\b(?=\s*(?i:azonos[ií]t[oó])(?!\w))"
    # as a caption, alone in the next line; not a number alone, which can be a result
    rf"|(?<![\w./-])(?=\w*[-/A-Z]){_CODE}(?={_CAPTION_BELOW}(?i:{_OWN_NUMBER}){_CAPTION_END})"
)
_LABELLED_ID_RE = re.compile(
    rf"(?i:(?<!\w)(?<!gy[aá]rt[aá]si\s)(?<!eszk[oö]z\s)(?<!term[eé]k\s)azonos[ií]t[oó]){_FIELD_SEP}"
    rf"(?=[A-Z0-9-]{{6}})({_LETTER_CODE})\b"
)
_RECORD_ID_COMPOSITE_RE = re.compile(r"\b\d{8,9}-(?:19|20)\d{2}-\d{7,8}\b")

# 9-digit institutional codes after these labels routinely pass the TAJ
# checksum; they identify the lab/department, not the patient.
_INSTITUTION_CODE_LABEL_RE = re.compile(r"(?i)(?:NNGYK|NEAK)\s*:?\s*\(?\s*$")

# Sure labels only, without words such as "szülés" and "szülő".
_BIRTH_LABEL = (
    r"(?i:sz[uü]let[eé]si?\s*(?:d[aá]t|id[oőe]|hely|[eé]v)|sz[uü]let[eé]s(?=\s*:)"
    r"|sz[uü]l\.?\s*(?:d[aá]t|id[oőe]|hely)|sz[uü]letett"
    r"|(?:date of birth|birth\s*date|geburtsdatum)(?!\w))"
)
_BIRTH_CONTEXT_RE = re.compile(
    rf"(?i){_BIRTH_LABEL}"
    r"|sz[uü]l(?![^\W\d_])\.?"  # not "szülés" or "szülő"
    r"|(?<!\w)sz\.?\s*(?::|hely|[eé]\.)"
    r"|sz\.\s*d\."
    r"|sz\.\s*id[oő]?"
    r"|born|birth|(?<!\w)dob(?!\w)|geburts|(?<!\w)geb\."
    r"|d[aá]tum\s*:?\s*sz[uü]l"
)

# As the label of a field, and not as in "a baba született".
_BIRTH_FIELD_RE = re.compile(rf"{_BIRTH_LABEL}[^\W\d_]*{_SPACE}*(?:[:|\n]|$)")
# "19800102" is a date only directly after its label.
_COMPACT_BIRTH_RE = re.compile(
    # "Születési dátum (ÉÉÉÉHHNN): 19800102"
    rf"{_BIRTH_LABEL}[^\W\d_]*(?:\s*\([^)\n]{{1,20}}\))?{_FIELD_SEP}"
    r"((?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))\b"
)
_BIRTH_TOWN_RE = re.compile(
    rf"(?i:sz[uü]let[eé]si?\s*hely)e?(?:{_SPACE}*,?{_SPACE}*(?i:(?:[eé]s{_SPACE}*)?id[oő](?:pontja)?))?"
    rf"{_FIELD_SEP}{_NOT_LABEL}({_TOWN})(?!\w)"
)
_EXAM_DATE_LABEL_RE = re.compile(
    r"(?i)vizsg[aá]lat|mintav[eé]tel|ell[aá]t[aá]s|felv[eé]tel|t[aá]voz[aá]s|[eé]rkez"
    r"|valid[aá]l|kiad[aá]s|r[oö]gz[ií]t|\bkelt\b"
)

# No digits: a line with digits holds a value of its own, so it is no caption.
_CAPTION_LINE_RE = re.compile(rf"\.?{_CAPTION_BELOW}([^\n\d]{{1,40}}?){_CAPTION_END}")
_NAME_ABOVE_CAPTION_RE = re.compile(
    rf"{_NAME_START}({_LABELLED_NAME}){_CAPTION_BELOW}(?i:{_NAME_KEYWORDS}){_CAPTION_END}"
)
# A flat pattern on purpose. The nested one in _RECORD_ID_FIELD_RE is safe only
# behind its label; here it would start on every digit of a lab table.
_RECORD_ID_ABOVE_CAPTION_RE = re.compile(
    rf"(?<![\w/–-])([A-Z]?\d[\d /–-]{{2,30}}\d){_CAPTION_BELOW}"
    rf"(?i:{_RECORD_ID_LABELS}){_CAPTION_END}"
)


def _caption_below(text: str, value_end: int) -> str:
    match = _CAPTION_LINE_RE.match(text, value_end)
    return match.group(1) if match else ""


def _follows_a_date(text: str, start: int) -> bool:
    """True when another date stands between the birth word and this place."""
    birth_words = list(_BIRTH_CONTEXT_RE.finditer(text, 0, start))
    between = text[birth_words[-1].end() : start] if birth_words else ""
    return any(pattern.search(between) for pattern in _DATE_PATTERNS)


def _is_date(text: str, start: int, end: int) -> bool:
    """True when this value is only a date, or a date and the hour after it."""
    date = next((m for p in _DATE_PATTERNS if (m := p.match(text, start))), None)
    if date and date.end() >= end:
        return True
    return date is not None and re.fullmatch(r"\s?\d{0,2}", text[date.end() : end]) is not None


def _is_birth_date(text: str, match_start: int, match_end: int) -> bool:
    context_start = max(0, match_start - BIRTH_CONTEXT_CHARS)
    context = text[context_start:match_start]
    line_start = text.rfind("\n", 0, match_start) + 1
    line_context = text[line_start:match_start]
    if _BIRTH_CONTEXT_RE.search(line_context):
        return True
    # A different field label on the same line ("Vizsgálat dátuma: ...") marks
    # a non-birth date. A colon alone is the end of a label on the line above.
    # A bare prefix without a label is usually the birth place ("Szeged,
    # 1985.03.14") with the label on an earlier line, so it still falls through
    # to the wider context window.
    if re.search(r"\w", line_context[: line_context.rfind(":") + 1]):
        return False
    if _BIRTH_CONTEXT_RE.search(_caption_below(text, match_end)):
        return True
    return _BIRTH_CONTEXT_RE.search(context) is not None


def _date_key(value: str) -> tuple[int, int, int]:
    """Year, month and day of a date in any of the forms of _DATE_PATTERNS."""
    parts = re.findall(r"\d+|[^\W\d_]+", value)
    parts = [p for p in parts if p.casefold() not in ("év", "ev", "hó", "ho", "hónap", "honap")]
    if len(parts[0]) < 3:  # the day first
        parts.reverse()
    year, month, day = parts[:3]
    if not month.isdigit():
        start = month[:3].casefold().translate(str.maketrans("áäóú", "aaou"))
        roman = "I II III IV V VI VII VIII IX X XI XII".split()
        month = roman.index(month) + 1 if month in roman else _MONTH_STARTS[start]
    return int(year), int(month), int(day)


def _find_birth_dates(text: str, in_file_name: bool) -> list[PiiSpan]:
    dates = [
        (m, _date_key(m.group()))
        for pattern in _DATE_PATTERNS
        for m in pattern.finditer(text)
    ]
    if not dates:
        return []
    keys = [key for _, key in dates]
    oldest, newest_year = min(keys), max(keys)[0]
    birth_words = [m.end() for m in _BIRTH_CONTEXT_RE.finditer(text)]
    exam_labels = [m.start() for m in _EXAM_DATE_LABEL_RE.finditer(text)]

    def after_exam_label(start: int) -> bool:
        """The label of an examination date is nearer than the birth word."""
        births, exams = bisect_right(birth_words, start), bisect_right(exam_labels, start)
        return births > 0 and exams > 0 and exam_labels[exams - 1] >= birth_words[births - 1]

    def birth_word_before(start: int) -> int:
        births = bisect_right(birth_words, start)
        return birth_words[births - 1] if births else start

    def is_later_date(start: int, year: int) -> bool:
        """In "Szül.: 1980.01.02 Felv.: 2026.10.14" the second date is no birth date."""
        between = text[birth_word_before(start) : start]
        first = min((m.end() for p in _DATE_PATTERNS if (m := p.search(between))), default=None)
        if first is None:
            return False
        own_label = re.search(r"[^\W\d_]\.?\s*:", between[first:]) is not None
        return own_label or year >= newest_year - 1

    found = []
    for m, key in dates:
        # A file name often has the examination date after the birth date. In a
        # text the columns of a table can be in the other order.
        if in_file_name and _follows_a_date(text, m.start()):
            continue
        if not _is_birth_date(text, m.start(), m.end()):
            continue
        # "Születési idő: 1980.01.02. Vizsgálat ideje: 2026.10.14". Only a recent
        # date can be the examination, so an old one goes in any case.
        if key != oldest and key[0] >= newest_year - 1 and after_exam_label(m.start()):
            continue
        if key != oldest and is_later_date(m.start(), key[0]):
            continue
        found.append((m, key))

    # The same birth date can stand in the document again with no label.
    births = {key for _, key in found if key[0] < newest_year - 1}
    # Some forms print all values first and all labels below them. Nobody has an
    # examination before the birth, so there the oldest date is the birth date.
    if not found and oldest[0] < newest_year - 1 and _BIRTH_FIELD_RE.search(text):
        births = {oldest}
    found_at = {m.start() for m, _ in found}
    return [
        PiiSpan(m.start(), m.end(), "DATE_OF_BIRTH", m.group())
        for m, key in dates
        if m.start() in found_at or key in births
    ]


def _validate_taj(d1: str, d2: str, d3: str) -> bool:
    digits = [int(c) for c in d1 + d2 + d3]
    if len(digits) != 9:
        return False
    weights = [3, 7, 3, 7, 3, 7, 3, 7]
    total = sum(digits[i] * weights[i] for i in range(8))
    return total % 10 == digits[8]


def _find_regex_pii(text: str, in_file_name: bool = False) -> list[PiiSpan]:
    spans: list[PiiSpan] = []

    for m in _TAJ_RE.finditer(text):
        if _INSTITUTION_CODE_LABEL_RE.search(text[max(0, m.start() - 12) : m.start()]):
            continue
        context_start = max(0, m.start() - TAJ_CONTEXT_CHARS)
        context = text[context_start : m.start()]
        if (
            _validate_taj(m.group(1), m.group(2), m.group(3))
            or _TAJ_CONTEXT_RE.search(context)
            or _TAJ_CONTEXT_RE.search(_caption_below(text, m.end()))
        ):
            spans.append(PiiSpan(m.start(), m.end(), "TAJ", m.group()))

    for m in _LABELLED_TAJ_RE.finditer(text):
        spans.append(PiiSpan(m.start(1), m.end(1), "TAJ", m.group(1)))

    for pattern in (_PHONE_RE, _GROUPED_PHONE_RE):
        for m in pattern.finditer(text):
            spans.append(PiiSpan(m.start(), m.end(), "PHONE", m.group()))

    for m in _LABELLED_PHONE_RE.finditer(text):
        spans.append(PiiSpan(m.start(1), m.end(1), "PHONE", m.group(1)))

    for span in spans:  # the list grows here, so a whole row of numbers goes
        if span.label == "PHONE" and (m := _NEXT_PHONE_RE.match(text, span.end)):
            spans.append(PiiSpan(m.start(1), m.end(1), "PHONE", m.group(1)))

    for m in _EMAIL_RE.finditer(text):
        spans.append(PiiSpan(m.start(), m.end(), "EMAIL", m.group()))

    spans += _find_birth_dates(text, in_file_name)

    for m in _COMPACT_BIRTH_RE.finditer(text):
        spans.append(PiiSpan(m.start(1), m.end(1), "DATE_OF_BIRTH", m.group(1)))

    for pattern in (_ADDRESS_STREET_RE, _ADDRESS_WRAPPED_STREET_RE):
        for m in pattern.finditer(text):
            spans.append(PiiSpan(m.start(), m.end(), "ADDRESS", m.group()))

    for m in _LABELLED_ADDRESS_RE.finditer(text):
        spans.append(PiiSpan(m.start(1), m.end(1), "ADDRESS", m.group(1)))

    for pattern in (_POSTAL_CITY_RE, _POSTAL_WRAPPED_CITY_RE):
        for m in pattern.finditer(text):
            # In a file name 2026 is a year, not a town ("2026 Labor").
            if in_file_name and m.group(1)[:2] in ("19", "20"):
                continue
            line_start = text.rfind("\n", 0, m.start()) + 1
            if pattern is _POSTAL_WRAPPED_CITY_RE and not _ADDRESS_LABEL_RE.search(
                text, line_start, m.start()
            ):
                continue
            # The end of a phone number before a word is no postal code.
            if not any(s.start <= m.start(1) and s.end >= m.end(1) for s in spans):
                spans.append(PiiSpan(m.start(), m.end(), "ADDRESS", m.group()))

    for m in _INSTITUTION_RE.finditer(text):
        spans.append(PiiSpan(m.start(), m.end(), "ORGANIZATION", m.group()))

    for pattern in (_NAME_FIELD_RE, _NAME_TABLE_RE, _NAME_ABOVE_CAPTION_RE):
        for m in pattern.finditer(text):
            name = m.group(1).strip().rstrip(".")
            if name and len(name) > 3:
                name_start = m.start(1)
                name_end = name_start + len(name)
                if not any(s.start <= name_start and s.end >= name_end for s in spans):
                    spans.append(PiiSpan(name_start, name_end, "NAME", name))

    # Dr.-, title- and részére-anchored names: the anchor is strong evidence,
    # so even short single-part surnames ("Dr. Kis") count.
    for pattern in (
        _DR_PREFIX_NAME_RE,
        _DR_SUFFIX_NAME_RE,
        _TITLE_SUFFIX_NAME_RE,
        _NAME_RESZERE_RE,
    ):
        for m in pattern.finditer(text):
            name = m.group(1).strip().rstrip(".")
            if len(name) >= 2:
                name_start = m.start(1)
                name_end = name_start + len(name)
                if not any(s.start <= name_start and s.end >= name_end for s in spans):
                    spans.append(PiiSpan(name_start, name_end, "NAME", name))

    for pattern in (_STAMP_FIELD_RE, _EESZT_ID_RE, _NATIONAL_DOCTOR_ID_RE, _NAME_PAREN_ID_RE, _NAME_BARE_STAMP_RE):
        for m in pattern.finditer(text):
            spans.append(PiiSpan(m.start(1), m.end(1), "DOCTOR_ID", m.group(1)))

    for pattern in (_COMPANY_REG_RE, _COMPANY_TAX_RE):
        for m in pattern.finditer(text):
            spans.append(PiiSpan(m.start(), m.end(), "COMPANY_ID", m.group()))

    for m in _RECORD_ID_FIELD_RE.finditer(text):
        if not _is_date(text, *m.span(1)):
            spans.append(PiiSpan(m.start(1), m.end(1), "RECORD_ID", m.group(1)))

    for m in _RECORD_ID_ABOVE_CAPTION_RE.finditer(text):
        enough = sum(char.isdigit() for char in m.group(1)) >= RECORD_ID_MIN_DIGITS
        if enough and not _is_date(text, *m.span(1)):
            spans.append(PiiSpan(m.start(1), m.end(1), "RECORD_ID", m.group(1)))

    for pattern in (_RECORD_ID_COMPOSITE_RE, _DOCUMENT_ID_RE, _ID_ABOVE_LABEL_RE):
        for m in pattern.finditer(text):
            spans.append(PiiSpan(m.start(), m.end(), "RECORD_ID", m.group()))

    for pattern in (_OWN_NUMBER_RE, _LABELLED_ID_RE):
        for m in pattern.finditer(text):
            if not _is_date(text, *m.span(1)):
                spans.append(PiiSpan(m.start(1), m.end(1), "RECORD_ID", m.group(1)))

    for m in _BIRTH_TOWN_RE.finditer(text):
        spans.append(PiiSpan(m.start(1), m.end(1), "LOCATION", m.group(1)))

    return spans


def _find_ner_pii(text: str, ner_pipeline) -> list[PiiSpan]:
    label_map = {"PER": "NAME", "LOC": "LOCATION", "ORG": "ORGANIZATION"}
    spans: list[PiiSpan] = []

    def run_chunk(chunk: str, offset: int, accept=None):
        # The model hard-caps at NER_TOKEN_LIMIT. Dense content (markdown tables,
        # lab values) tokenizes far heavier than prose, so a normal chunk
        # can overflow; split in half (with overlap) until it fits.
        token_count = ner_pipeline.count_tokens(chunk)
        if token_count > NER_TOKEN_LIMIT and len(chunk) > 50:
            mid = len(chunk) // 2
            run_chunk(chunk[: mid + 50], offset, accept)
            run_chunk(chunk[mid:], offset + mid, accept)
            return
        for ent in ner_pipeline(chunk):
            mapped = label_map.get(ent["entity_group"])
            if not mapped:
                continue
            if ent["score"] < NER_MIN_SCORE:
                continue
            abs_start = offset + ent["start"]
            abs_end = offset + ent["end"]
            if accept is not None and not accept(abs_start, abs_end):
                continue
            if not any(s.start == abs_start and s.end == abs_end for s in spans):
                spans.append(
                    PiiSpan(abs_start, abs_end, mapped, ent["word"], score=ent["score"])
                )

    stride = NER_CHUNK_CHARS - NER_OVERLAP_CHARS

    boundaries: set[int] = set()
    pos = 0
    while pos < len(text):
        run_chunk(text[pos : pos + NER_CHUNK_CHARS], pos)
        if pos:
            boundaries.add(pos)
        chunk_end = pos + NER_CHUNK_CHARS
        if chunk_end < len(text):
            boundaries.add(chunk_end)
        pos += stride

    # Second pass, shifted by half a stride, heals entities that pass 1 cut
    # or context-starved at its chunk boundaries. Only entities near a pass-1
    # boundary are accepted: chunk-interior text already had one clean look,
    # so a pass-2-only hit there is far more likely tokenizer noise than PII
    # (observed: lab analyte names getting eaten). NER is a small fraction of
    # per-file time (conversion dominates), so the extra pass is cheap.
    def near_boundary(start: int, end: int) -> bool:
        return any(
            b - NER_BOUNDARY_CHARS <= end and start <= b + NER_BOUNDARY_CHARS
            for b in boundaries
        )

    if boundaries:
        pos = stride // 2
        while pos < len(text):
            run_chunk(text[pos : pos + NER_CHUNK_CHARS], pos, accept=near_boundary)
            pos += stride

    spans += _find_capital_names(text, ner_pipeline)
    return spans


# Medical words that the model can take for a name: bacteria and viruses, lab words,
# and the Latin words of a diagnosis.
_CLINICAL_RE = re.compile(
    r"(?i)(?:(?:adenovirus|albicans|aureus|borrelia|burgdorferi|candida|chlamydia|clostridium"
    r"|coli|difficile|escherichia|helicobacter|influenza|klebsiella|legionella|listeria"
    r"|mycoplasma|pneumoniae|pylori|rotavirus|salmonella|staphylococcus|streptococcus"
    r"|bilirubin|ferritin|globulin|hemoglobin|inzulin|kalcitonin|kortizol|kreatinin"
    r"|parathormon|prolaktin|tiroxin|triglicerid"
    r"|appendicitis|bronchitis|contusio|cystitis|dermatitis|diabetes|distorsio|fractura"
    r"|gastritis|haematoma|hypertonia|luxatio|mellitus|otitis|pneumonia|ruptura|sinusitis"
    r"|ambul[aá]ns(?:\W+lap)?)\W*)+"
)
# "Hamilton 19 pont", "Basedow-kór", "Prevenar 13 oltás", "Mintacor 5 mg": one word
# with such a thing behind it is a test, an illness or a drug, not a person or a town.
_NO_PERSON_AFTER_RE = re.compile(
    rf"(?i)(?:-|{_SPACE}+)(?:\d{{1,2}}{_SPACE}+)?(?:k[oó]r|szindr[oó]ma|t[uü]net|teszt|sk[aá]la|score|index|olt[aá]s|vakcina)(?!\w)"
    rf"|{_SPACE}+\d+{_SPACE}*pont(?!\w)"
    rf"|{_SPACE}+(?:[a-z]+{_SPACE}+)?\d+(?:[.,]\d+)?{_SPACE}*(?:mg|g|[µμu]g|mcg|ml|ne|iu)(?!\w)"
)
# A table row with a result: "| Mintasejt | 4,5 | G/l | 4,0 - 10,0 |".
_RESULT_ROW_RE = re.compile(
    r"\|[^|\n]*(?=[^\n]*\|\s*[<>]?\s*\d+(?:[.,]\d+)?\s*(?:[-+*HL↑↓]\s*)?\|)"
    r"[^\n]*(?:\d\s*[-–]\s*\d|(?:mmol|[µμu]mol|nmol|pmol|mg|[µμu]g|ng|pg|g|u|iu|giga|tera|g)/|%)"
)


def _is_clinical(text: str, span: PiiSpan) -> bool:
    """True when a find of the model is a medical word and no person or place."""
    if span.label == "NAME" and _CLINICAL_RE.fullmatch(span.text):
        return True
    if len(span.text.split()) == 1 and _NO_PERSON_AFTER_RE.match(text, span.end):
        return True
    line_start = text.rfind("\n", 0, span.start) + 1
    row = _RESULT_ROW_RE.match(text, line_start) if text.startswith("|", line_start) else None
    in_first_cell = row is not None and "|" not in text[line_start + 1 : span.end]
    return in_first_cell and (span.label != "NAME" or len(span.text.split()) == 1)


_CAPITAL_WORDS_RE = re.compile(
    rf"(?<![\w-])[{_UPPER}]{{2,}}(?:(?:{_SPACE}|-|\.{_SPACE})[{_UPPER}]{{2,}}){{1,4}}(?![\w-])"
)


def _find_capital_names(text: str, ner_pipeline) -> list[PiiSpan]:
    """Names in capitals ("TESZT-MINTA ELEK"), which the model misses in the text."""

    def is_name(words: str) -> bool:
        normal = re.sub(r"[^\W\d_]+", lambda m: m.group().capitalize(), words)
        # Asked twice, with and without a full stop: only a real name is sure in both.
        for form in (normal, f"{normal}."):
            sure = [
                ent
                for ent in ner_pipeline(form)
                if ent["entity_group"] == "PER" and ent["score"] >= NER_CAPITALS_MIN_SCORE
            ]
            covered = sum(ent["end"] - ent["start"] for ent in sure)
            if covered < len(normal.rstrip()):
                return False
        return True

    known: dict[str, bool] = {}
    spans = []
    for m in _CAPITAL_WORDS_RE.finditer(text):
        words = m.group()
        if words not in known:
            known[words] = is_name(words)
        if known[words]:
            spans.append(PiiSpan(m.start(), m.end(), "NAME", words, score=NER_CAPITALS_MIN_SCORE))
    return spans


def _is_ending(stem: str, trailing: str, label: str) -> bool:
    """True when the rest of the word is only a Hungarian ending of a found value."""
    if trailing in _CASE_ENDINGS:
        return True
    if trailing[0] == stem[-1].casefold() and (
        trailing[1:] in _DOUBLING_ENDINGS
        or (trailing[:2] in _DIGRAPHS and trailing[2:] in _DOUBLING_ENDINGS)
    ):
        return True
    # The short name endings also fit clinical words, so the stem must look like
    # a name: a fragment such as "M" or "par" is not enough.
    return (
        label == "NAME" and len(stem) >= 3 and stem[0].isupper() and trailing in _NAME_ENDINGS
    )


def _same_thing(prev: PiiSpan, span: PiiSpan) -> bool:
    """True when two spans, in text order, are pieces of one value."""
    return span.start < prev.end or (span.start == prev.end and span.label == prev.label)


def _join(prev: PiiSpan, span: PiiSpan) -> PiiSpan:
    """Both spans as one. The first one gives the label."""
    if span.end <= prev.end:
        return prev
    text = prev.text + span.text[prev.end - span.start :]
    return PiiSpan(prev.start, span.end, prev.label, text, score=prev.score)


def _drop_isolated_midword_spans(
    text: str, ner_spans: list[PiiSpan], regex_spans: list[PiiSpan]
) -> list[PiiSpan]:
    """Reject partial-word NER noise without leaking inflected PII.

    The model can split one entity into adjacent pieces. Consider those
    pieces together before deciding whether they cover a complete word.
    Unsupported fragments inside one word are unsafe to trust because they
    corrupt clinical terms such as ``Hem|ogl|obin``.

    Hungarian locations and names often carry a case suffix. When the model
    finds the entity stem and leaves only a known suffix, expand the redaction
    through the suffix. Multi-word names are expanded to their word boundary
    as well so a fragmented surname cannot leak.
    """

    def is_word(c: str) -> bool:
        return c.isalnum()

    def cuts_word(pos: int) -> bool:
        return 0 < pos < len(text) and is_word(text[pos - 1]) and is_word(text[pos])

    def judge(component: list[PiiSpan], whole: PiiSpan) -> list[PiiSpan] | None:
        """What stays of pieces that lie together. None when they are only noise."""
        start, end = whole.start, whole.end
        mid_start, mid_end = cuts_word(start), cuts_word(end)
        if not (mid_start or mid_end):
            return component

        word_start = start
        while word_start > 0 and is_word(text[word_start - 1]):
            word_start -= 1
        word_end = end
        while word_end < len(text) and is_word(text[word_end]):
            word_end += 1

        component_text = text[start:end]
        trailing = text[end:word_end].casefold()
        is_inflected_entity = (
            not mid_start
            and bool(trailing)
            and whole.label in {"NAME", "LOCATION"}
            and _is_ending(component_text, trailing, whole.label)
        )
        is_fragmented_multiword_name = (
            whole.label == "NAME"
            and any(char.isspace() for char in component_text)
        )
        if not (is_inflected_entity or is_fragmented_multiword_name):
            return None
        score = max((span.score or 0.0) for span in component)
        return [PiiSpan(word_start, word_end, whole.label, text[word_start:word_end], score)]

    def group(spans: list[PiiSpan]) -> list[tuple[list[PiiSpan], PiiSpan]]:
        """The pieces that lie together, each group also as one span."""
        groups: list[tuple[list[PiiSpan], PiiSpan]] = []
        for span in sorted(spans, key=lambda item: (item.start, item.end)):
            if groups and _same_thing(groups[-1][1], span):
                component, whole = groups[-1]
                groups[-1] = ([*component, span], _join(whole, span))
            else:
                groups.append(([span], span))
        return groups

    kept: list[PiiSpan] = []
    for component, whole in group(ner_spans):
        stays = judge(component, whole)
        labels = {span.label for span in component}
        if stays is None and len(labels) > 1:
            # Different finds overlap and make no sense as one. Each type alone can.
            stays = [
                span
                for label in sorted(labels)
                for alone in group([s for s in component if s.label == label])
                for span in judge(*alone) or []
            ]
        kept.extend(stays or [])
    return kept


def _collapse_repeated_table_row_cells(markdown: str) -> str:
    """Keep a full-width table note once instead of repeating every cell."""
    lines = markdown.splitlines(keepends=True)
    collapsed: list[str] = []
    for line in lines:
        ending = "\n" if line.endswith("\n") else ""
        content = line[:-1] if ending else line
        if content.endswith("\r"):
            content = content[:-1]
            ending = "\r" + ending

        if content.startswith("|") and content.endswith("|"):
            cells = [cell.strip() for cell in content[1:-1].split("|")]
            if (
                len(cells) >= 3
                and len(cells[0]) >= 12
                and all(cell == cells[0] for cell in cells)
                and set(cells[0]) != {"-"}
            ):
                content = "| " + cells[0] + " |" + " |" * (len(cells) - 1)
        collapsed.append(content + ending)
    return "".join(collapsed)


_BARE_STAMP_RE = re.compile(r"\b[A-Z]?\d{5,6}\b")


def _find_ids_near_names(text: str, spans: list[PiiSpan]) -> list[PiiSpan]:
    """Bare 5-6 digit stamp IDs adjacent to a detected name.

    Doctor stamp numbers float around the name in every layout variation:
    "(41234) Minta Éva Dr.", "O76543 Dr. Teszt Elek", or on the line
    above/below in signature blocks. Any short ID within a small window of a
    NAME span identifies that (redacted) person, so it goes too.
    """
    names = [s for s in spans if s.label == "NAME"]
    if not names:
        return []
    # The spans are merged: in text order, and none overlap. So only the last
    # one that starts early enough can reach this far.
    starts = [s.start for s in spans]
    name_starts = [s.start for s in names]
    extra: list[PiiSpan] = []
    for m in _BARE_STAMP_RE.finditer(text):
        if "SNOMED" in text[max(0, m.start() - 12) : m.start()].upper():
            continue
        i = bisect_right(name_starts, m.end() + STAMP_ID_WINDOW_CHARS)
        near = i > 0 and names[i - 1].end + STAMP_ID_WINDOW_CHARS >= m.start()
        i = bisect_right(starts, m.start())
        covered = i > 0 and spans[i - 1].end >= m.end()
        if near and not covered:
            extra.append(PiiSpan(m.start(), m.end(), "DOCTOR_ID", m.group()))
    return extra


_POSTAL_BEFORE_RE = re.compile(r"(?<![\d./–-])[1-9]\d{3}\s{1,4}$")


def _find_codes_before_towns(text: str, spans: list[PiiSpan]) -> list[PiiSpan]:
    """The postal code before a town, also on the line above."""
    extra: list[PiiSpan] = []
    for s in spans:
        if s.label == "LOCATION" or (s.label == "ADDRESS" and s.text[0].isalpha()):
            window = max(0, s.start - 9)
            if m := _POSTAL_BEFORE_RE.search(text[window : s.start]):
                start = window + m.start()
                extra.append(PiiSpan(start, start + 4, "ADDRESS", text[start : start + 4]))
    return extra


_HOUSE_NUMBER_AFTER_RE = re.compile(
    rf"\.?{_SPACE}{{0,2}}((?!\d+\.\d){_HOUSE_NUMBER}{_FLOOR})(?=\.?(?:\s|$|[,;)(|]))"
)


def _find_house_numbers(text: str, spans: list[PiiSpan]) -> list[PiiSpan]:
    """The house number after a street that the model found behind a postal code and a town."""
    extra: list[PiiSpan] = []
    for before, street in itertools.pairwise(spans):
        gap = text[before.end : street.start]
        if before.label != "ADDRESS" or street.label != "LOCATION":
            continue
        if re.fullmatch(rf"[.,]?{_SPACE}{{0,2}}", gap) and (
            m := _HOUSE_NUMBER_AFTER_RE.match(text, street.end)
        ):
            extra.append(PiiSpan(m.start(1), m.end(1), "ADDRESS", m.group(1)))
    return extra


def _find_dates_beside_names(text: str, spans: list[PiiSpan]) -> list[PiiSpan]:
    """The birth date directly after the name of the patient, with no label.

    "Teszt Elek (1980.01.02)", or the date alone in the line below the name. Only
    when no birth date was found, and only the oldest date of the document.
    """
    if any(s.label == "DATE_OF_BIRTH" for s in spans):
        return []
    dates = [(m, _date_key(m.group())) for p in _DATE_PATTERNS for m in p.finditer(text)]
    if not dates:
        return []
    oldest, newest_year = min(key for _, key in dates), max(key for _, key in dates)[0]
    recent = oldest[0] >= newest_year - 1
    beside = False
    for m, key in dates:
        if key == oldest:
            i = bisect_right([s.end for s in spans], m.start())
            name = spans[i - 1] if i else None
            if name and name.label == "NAME" and not _is_doctor(text, name):
                gap = text[name.end : m.start()]
                # In brackets also when it is the only date of the document.
                only = len(dates) == 1 and gap.strip() == "("
                near = re.fullmatch(r"\s{0,2}[(,|–-]?\s{0,3}", gap) is not None
                beside |= near and (only or not recent)
    if not beside:
        return []
    return [
        PiiSpan(m.start(), m.end(), "DATE_OF_BIRTH", m.group()) for m, key in dates if key == oldest
    ]


def _find_repeated_names(text: str, spans: list[PiiSpan]) -> list[PiiSpan]:
    """A full name that was found once goes wherever it stands, in capitals too."""
    names = [
        s.text
        for s in spans
        if s.label == "NAME" and (s.score is None or s.score >= NER_CAPITALS_MIN_SCORE)
    ]
    starts = [s.start for s in spans]
    extra: list[PiiSpan] = []
    seen: set[str] = set()
    for name in names:
        parts = [p for p in re.split(rf"{_VALUE_SEP}+", name) if p]
        key = " ".join(parts).casefold()
        if key in seen or len(parts) < 2 or not all(p.isalpha() and len(p) > 1 for p in parts):
            continue
        seen.add(key)
        words = [_accent_insensitive_pattern(p) for p in parts[:-1]] + [_with_ending(parts[-1])]
        pattern = f"{_WORD_START}{_NOT_LOWER}{f'{_VALUE_SEP}+'.join(words)}{_WORD_END}"
        # "Elek láztalan": the last part alone. The first one is too often a common
        # word ("Fekete széklet").
        if len(parts[-1]) >= 4:
            pattern += f"|{_WORD_START}{_NOT_LOWER}{words[-1]}{_WORD_END}"
        for m in re.finditer(pattern, text, re.IGNORECASE):
            i = bisect_right(starts, m.end() - 1)
            if i == 0 or spans[i - 1].end <= m.start() or spans[i - 1].label == "NAME":
                extra.append(PiiSpan(m.start(), m.end(), "NAME", m.group()))
    return extra


# "Teszt-" before "Minta Elek", and "Teszt" in "nagymama (Teszt Anna)".
_NAME_HALF_BEFORE_RE = re.compile(rf"(?:(?<=\()|(?<=[{_LOWER}],\s)|(?<=[{_LOWER}]\s))({_HU_NAME_PART})\s$")
_HYPHEN_BEFORE_RE = re.compile(rf"(?<!\w)({_HU_NAME_PART_ANY})-$")
_HYPHEN_AFTER_RE = re.compile(rf"-({_HU_NAME_PART_ANY})(?!\w)")


def _find_name_halves(text: str, spans: list[PiiSpan]) -> list[PiiSpan]:
    """The other half of a name, when the model found only one."""
    extra: list[PiiSpan] = []
    for s in spans:
        if s.label != "NAME":
            continue
        start = max(0, s.start - 40)
        before = _HYPHEN_BEFORE_RE.search(text[start : s.start])
        if before is None and " " not in s.text:
            before = _NAME_HALF_BEFORE_RE.search(text[start : s.start])
        if before:
            first = start + before.start(1)
            extra.append(PiiSpan(first, s.start, "NAME", text[first : s.start]))
        if after := _HYPHEN_AFTER_RE.match(text, s.end):
            extra.append(PiiSpan(s.end, after.end(), "NAME", after.group()))
    return extra


# "Teszt Elek Dr. Minta Pál" and two full names on two lines are two people.
_TWO_PEOPLE_RE = re.compile(
    rf"(?<=[\w.])(?:[\s,;]+(?P<title>[Dd][Rr])(?!\w)[.\s]*(?=[{_UPPER}])|(?<![\-–—]){_LINE_BREAK})(?=\w)"
)


def _split_names(spans: list[PiiSpan]) -> list[PiiSpan]:
    """Two spans for a find that holds two full names."""
    result: list[PiiSpan] = []
    for s in spans:
        start = 0
        for m in _TWO_PEOPLE_RE.finditer(s.text) if s.label == "NAME" else ():
            first, second = s.text[start : m.start()], re.split(r"[\r\n]", s.text[m.end() :])[0]
            letters = 1 if m["title"] else 2  # "Teszt É. Dr. Minta G."
            sides = [len(re.findall(rf"[^\W\d_]{{{letters},}}", side)) for side in (first, second)]
            if min(sides) > 1:
                result.append(PiiSpan(s.start + start, s.start + m.start(), s.label, first, s.score))
                start = m.end()
        result.append(
            PiiSpan(s.start + start, s.end, s.label, s.text[start:], s.score) if start else s
        )
    return result


def _merge_spans(spans: list[PiiSpan]) -> list[PiiSpan]:
    if not spans:
        return []
    spans.sort(key=lambda s: (s.start, -(s.end - s.start)))
    merged = [spans[0]]
    for span in spans[1:]:
        if _same_thing(merged[-1], span):
            merged[-1] = _join(merged[-1], span)
        else:
            merged.append(span)
    return merged


class _Found(NamedTuple):
    spans: list[PiiSpan]  # final: in text order, none overlap
    ner_hits: int
    rule_hits: int


def _find_all_pii(
    text: str, ner_spans: Iterable[PiiSpan] = (), in_file_name: bool = False
) -> _Found:
    """The whole rule chain. The text of a file and its name both go through it."""
    rule_spans = _find_regex_pii(text, in_file_name)
    ner_spans = [
        s
        for s in _merge_spans(_drop_isolated_midword_spans(text, list(ner_spans), rule_spans))
        if not _is_clinical(text, s)
    ]
    merged = _merge_spans(ner_spans + rule_spans)
    merged = _merge_spans(merged + _find_name_halves(text, merged))
    beside = _find_ids_near_names(text, merged) + _find_codes_before_towns(text, merged)
    merged = _merge_spans(merged + beside + _find_repeated_names(text, merged))
    beside = _find_house_numbers(text, merged) + _find_dates_beside_names(text, merged)
    merged = _split_names(_merge_spans(merged + beside))
    return _Found(merged, len(ner_spans), len(rule_spans))


# --- Who is who ---


def _fold(text: str) -> str:
    """Lower case without accents, so "KISS BELA" is "Kiss Béla"."""
    decomposed = unicodedata.normalize("NFD", text.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _words(name: str) -> tuple[str, ...]:
    return tuple(re.findall(r"[^\W\d_]+", _fold(name)))


_TITLES = frozenset("dr prof ozv ifj id ifjabb idosebb phd med habil".split())
# The endings of a name inside a sentence. Not "né", which makes another person, and
# not the short ones that make another first name (Renát, Renáta; Marti, Martin).
_FOLDED_ENDINGS = frozenset(
    _fold(e) for e in (_CASE_ENDINGS - {"n", "on", "en", "ön"}) | {"t", "ot", "et", "at", "öt"}
)
_FOLDED_DOUBLING = frozenset(_fold(e) for e in _DOUBLING_ENDINGS)


def _same_word(one: str, other: str) -> bool:
    """True for the same part of a name, also with an ending or as an initial."""
    stem, word = sorted((one, other), key=len)
    if stem == word:
        return True
    if len(stem) == 1:
        return word[0] == stem
    if len(stem) < 3 or stem[:-2] != word[: len(stem) - 2]:
        return False
    rest = word[len(stem) :]
    if word.startswith(stem) and (
        rest in _FOLDED_ENDINGS or (rest[0] == stem[-1] and rest[1:] in _FOLDED_DOUBLING)
    ):
        return True
    # Kovács -> Kováccsal
    return stem[-2:] in _DIGRAPHS and any(
        word == stem[:-1] + stem[-2:] + e for e in _FOLDED_DOUBLING
    )


def _is_part_of(mention: tuple[str, ...], person: tuple[str, ...]) -> bool:
    """True when each word of the mention is another word of the full name."""
    left = list(person)
    for word in mention:
        match = next((p for p in left if _same_word(word, p)), None)
        if match is None:
            break
        left.remove(match)
    else:
        return True
    # "Kovács Pálné" is also "Kovácsné", but never "Kovács" or "Kovács Pál".
    return (
        len(mention) == 1
        and any(p.endswith("ne") for p in person)
        and any(_same_word(f"{p}ne", mention[0]) for p in person if not p.endswith("ne"))
    )


# What a label says about the name beside it. "Hozzátartozó neve, telefonszáma:" is
# one label too.
_LABEL_TAIL = r"(?:\s*(?:,|/|[eé]s)\s*[^\n:|]{1,30}(?=:))?"
# Family words say who it is; the last ones only say that it is another person.
_FAMILY = (
    r"(?:[eé]des)?(?:any(?:ja|[aá])|apja|apa)|nagyany(?:ja|a)|nagyap(?:ja|a)|h[aá]zast[aá]rsa?|f[eé]rje?"
    r"|feles[eé]ge?|gyermeke?|l[aá]nya?|fia|unok[aá]ja|(?:unoka)?testv[eé]re?|h[uú]ga|[oö]ccse|b[aá]tyja"
    r"|n[oő]v[eé]re|fiv[eé]re|nagyn[eé]nje|nagyb[aá]tyja|mother(?:'s)?(?:\s*maiden)?|father(?:'s)?"
)
_CONTACT = (
    r"hozz[aá]tartoz[oó]j?a?|kapcsolattart[oó]j?a?|gondvisel[oő]j?e?|(?:t[oö]rv[eé]nyes\s*)?k[eé]pvisel[oő]j?e?"
    r"|sz[uü]l[oő]j?e?"
)
_RELATIVE_LABEL_RE = re.compile(
    rf"(?i)(?<!\w)(?:(?P<family>{_FAMILY}|a\.\s*(?=n[eé]v)|an\.?(?=\s*:))|{_CONTACT})"
    r"(?P<name>(?:\s*(?:sz[uü]l\w*\.?|le[aá]nykori))?(?:\s*n[eé]v[eé]?|\s*name))?"
    # a full stop ends a sentence: "Kísérte az anyja. Teszt Elek jól van."
    rf"{_LABEL_TAIL},?(?P<gap>(?:[\s:|·…*_\\]|\.(?!\s)|(?<=\.)\.)*)$"
)
_DOCTOR_LABEL_RE = re.compile(
    rf"(?i)(?:orvos|{_STAFF}|v[eé]gezte|valid[aá]lta|valid[aá]l[oó]|leletezte|leletez[oő]|ellen[oő]rizte"
    r"|r[oö]gz[ií]tette|k[eé]sz[ií]tette|al[aá][ií]r[oó]|physician)"
    rf"(?:\s*neve)?{_LABEL_TAIL}{_FIELD_SEP}$"
)
_PATIENT_LABEL_RE = re.compile(
    r"(?i)(?:(?<!\w)(?:beteg|beutalt|p[aá]ciens|kezelt|ell[aá]tott|gondozott|[uü]gyf[eé]l|kliens|biztos[ií]tott"
    r"|vizsg[aá]lt(?:\s*szem[eé]ly)?|sz[uü]let[eé]si|sz[uü]l\.?|le[aá]nykori|patient)(?:\s*n[eé]v[eé]?|\s*name)?"
    r"|(?:^|[^\w\s]\s*|\n\s*|\s\s)(?:n[eé]v|name(?:,\s*vorname)?)|alul[ií]rott)"
    rf"{_LABEL_TAIL}{_FIELD_SEP}$"
)
_DOCTOR_BEFORE_RE = re.compile(r"(?i)(?<!\w)dr\.?\s*$")
# "Teszt Elek Dr.", but not the title of the next doctor ("Teszt Elek, Dr. Minta").
_DOCTOR_AFTER_RE = re.compile(
    rf",?{_SPACE}{{1,3}}(?:[Dd][Rr](?!\w)\.?+(?!{_SPACE}*[{_UPPER}])"
    r"|(?i:doktor|(?:oszt[aá]lyvezet[oő]\s*|szak)?f?[oő]?orvos|adjunktus|docens|professzor|tan[aá]rseg[eé]d"
    # "Teszt Elek Orvos: Dr. Minta": here it is the next label
    rf"|{_STAFF})(?!\w*\s*:))"
)
_GENERATIONS = {"id": "older", "idosebb": "older", "ifj": "younger", "ifjabb": "younger"}
_GENERATION_BEFORE_RE = re.compile(
    r"(?i)(?<!\w)(id|ifj|id[oő]sebb|ifjabb)(?!\w)\.?\s*(?:dr\.?\s*)?$"
)
_GENERATION_AFTER_RE = re.compile(rf"(?i),?{_SPACE}{{1,2}}(id|ifj|id[oő]sebb|ifjabb)(?!\w)\.?+(?!\s*\w)")


_TITLES_AT_END_RE = re.compile(
    rf"(?i)(?:(?<!\w)(?:{'|'.join(sorted(_TITLES))}|özv|idősebb)(?!\w)[.\s]*)+$"
)


def _is_doctor(text: str, name: PiiSpan) -> bool:
    before = text[max(0, name.start - PERSON_LABEL_CHARS) : name.start]
    return (
        "dr" in _words(name.text)
        or _DOCTOR_BEFORE_RE.search(before) is not None
        or _DOCTOR_LABEL_RE.search(_TITLES_AT_END_RE.sub("", before)) is not None
        or _DOCTOR_AFTER_RE.match(text, name.end) is not None
    )


def _generation(text: str, name: PiiSpan) -> str:
    """A father and a son can have one name, with "id." and "ifj." beside it."""
    signs = [w for w in _words(name.text) if w in _GENERATIONS]
    for match in (
        _GENERATION_BEFORE_RE.search(text[max(0, name.start - 15) : name.start]),
        _GENERATION_AFTER_RE.match(text, name.end),
    ):
        signs += [_fold(match.group(1))] if match else []
    return _GENERATIONS[signs[0]] if signs else ""


def _table_headers(text: str) -> dict[int, str]:
    """Start of each table row below the first one -> the first row."""
    headers = {}
    header = ""
    start = 0
    for line in text.splitlines(keepends=True):
        if not line.startswith("|"):
            header = ""
        elif header:
            headers[start] = header
        else:
            header = line
        start += len(line)
    return headers


def _role_of(label: str) -> str:
    """What the text that ends in a label says.

    "patient", "doctor", "relative", "relative" and the family word, or "".
    """
    label = _TITLES_AT_END_RE.sub("", label)
    if m := _RELATIVE_LABEL_RE.search(label):
        alone = not label[label.rfind("\n", 0, m.start()) + 1 : m.start()].strip()
        if alone or m["name"] or ":" in m["gap"] or "\n" not in m["gap"]:
            word = _fold(m["family"] or "").removeprefix("edes")
            # "anyja", "an.", "a. név" and "mother" are the same
            return f"relative {'any' if word[:2] in ('a.', 'an', 'mo') else word[:4]}".rstrip()
        return ""
    if _DOCTOR_LABEL_RE.search(label):
        return "doctor"
    return "patient" if _PATIENT_LABEL_RE.search(label) else ""


def _roles(text: str, names: list[PiiSpan]) -> list[str]:
    """The role of each name, from the label before, above or below it."""
    headers = _table_headers(text)
    roles = []
    captions = False  # the label stands below its name
    last_end = 0
    for s in names:
        above = _role_of(text[max(last_end, s.start - PERSON_LABEL_CHARS) : s.start])
        below = _role_of(f"\n{_caption_below(text, s.end)}:")
        # "Teszt Anna / Beteg neve / Teszt Anna / Anyja neve": a label between two
        # names belongs to the first one, when that one has no label above it.
        captions = bool(below) if not above else captions and s.start - last_end < PERSON_LABEL_CHARS
        role = below if captions else above
        line_start = text.rfind("\n", 0, s.start) + 1
        if not role and line_start in headers:
            column = text.count("|", line_start, s.start)
            cells = headers[line_start].split("|")
            role = _role_of(f"\n{cells[column].strip()}:") if column < len(cells) else ""
        roles.append(role)
        last_end = s.end
    return roles


def _is_married_name(name: tuple[str, ...], parts: list[tuple[str, ...]]) -> bool:
    """True for "Teszt Elekné Minta Éva" with the parts "Teszt Elekné" and "Minta Éva"."""
    married = [part for part in parts if part[-1].endswith("ne")]
    return len(parts) == 2 and len(married) == 1 and sum(map(len, parts)) == len(name)


class _Mention(NamedTuple):
    """All that the text says about a name. Equal ones are the same person."""

    words: tuple[str, ...]
    doctor: bool
    role: str
    generation: str


@dataclass(eq=False)
class _Person:
    words: tuple[str, ...]
    doctor: bool = False
    relative: bool = False
    number: int | None = None


def _same_full_name(group: list[_Mention], other_patient: bool) -> dict[_Mention, _Person | None]:
    """Who is who among the mentions of one full name. None when it is not sure.

    other_patient: a label gives the patient another name
    """
    words = group[0].words
    found: dict[_Mention, _Person | None] = {}
    people: dict[str, _Person] = {}

    def person(kind: str, doctor: bool = False) -> _Person:
        one = people.setdefault(kind, _Person(words, relative=kind.startswith("relative")))
        one.doctor |= doctor
        return one

    patients = [m for m in group if m.role == "patient"]
    # "Név: ifj. Teszt Elek": then Teszt Elek alone is the same person.
    patient_kind = next((m.generation for m in patients if m.generation), "patient")
    patient_is_doctor = any(m.doctor for m in patients)
    family = {m.role + m.generation for m in group if m.role.startswith("relative ")}
    for m in group:
        if m.role == "relative" and not m.generation and len(family) == 1:
            found[m] = person(*family, m.doctor)  # the contact is this relative
        elif m.role.startswith("relative"):
            found[m] = person(m.role + m.generation, m.doctor)
        elif m.generation:
            found[m] = person(m.generation, m.doctor)
        elif m.role == "patient":
            found[m] = person(patient_kind, m.doctor)
    for m in group:
        if m in found:
            continue
        if patients:
            unsure = m.doctor and not patient_is_doctor
            found[m] = None if unsure else person(patient_kind)
        elif not people or set(people) == {"plain"}:
            found[m] = person("plain", m.doctor)
        else:
            only = next(iter(people.values())) if len(people) == 1 else None
            found[m] = only if only and only.relative and other_patient else None
    return found


def _number_people(text: str, spans: list[PiiSpan]) -> dict[int, int]:
    """Start of each name -> the number of the person in this document.

    The numbers go in reading order. A name gets no number when it can belong to
    two people: a reader must never see one number for two of them.
    """
    names = sorted((s for s in spans if s.label == "NAME"), key=lambda s: s.start)
    mentions: dict[int, _Mention] = {}
    for s, role in zip(names, _roles(text, names), strict=True):
        words = tuple(w for w in _words(s.text) if w not in _TITLES)
        if words:
            doctor = _is_doctor(text, s) or role == "doctor"
            mentions[s.start] = _Mention(words, doctor, role, _generation(text, s))

    known: dict[_Mention, _Person | None] = {}
    by_letter: dict[str, list[_Person]] = {}

    def add(person: _Person) -> _Person:
        for letter in {w[0] for w in person.words}:
            by_letter.setdefault(letter, []).append(person)
        return person

    def fitting(words: tuple[str, ...]) -> list[_Person]:
        near = {id(p): p for w in words for p in by_letter.get(w[0], [])}.values()
        return [p for p in near if _is_part_of(words, p.words)]

    # 1. Full names: the same words are one group, the form without an ending first.
    unique = sorted(set(mentions.values()), key=lambda m: (sum(map(len, m.words)), m))
    full = [m for m in unique if len(m.words) > 1 and all(len(w) > 1 for w in m.words)]
    groups: dict[tuple[str, ...], list[_Mention]] = {}
    starts: dict[tuple[int, str], list[tuple[str, ...]]] = {}
    for m in full:
        near = {n for w in m.words for n in starts.get((len(m.words), w[:3]), [])}
        same = next((n for n in sorted(near) if _is_part_of(m.words, n)), None)
        if same is None:
            same = m.words
            for start in {w[:3] for w in same}:
                starts.setdefault((len(same), start), []).append(same)
        groups.setdefault(same, []).append(m)
    patient_names = {n for n, group in groups.items() if any(m.role == "patient" for m in group)}

    # 2. A longer and a shorter full name can be one person: "Teszt-Minta Elek" and
    # "Minta Elek". Not sure when two shorter ones fit, or when both are of one label.
    longer: dict[tuple[str, ...], list[tuple[str, ...]]] = {}
    shorter: dict[tuple[str, ...], list[tuple[str, ...]]] = {}
    mixed: set[tuple[str, ...]] = set()  # two names that the finder took for one
    for name in sorted(groups, key=lambda n: (-len(n), n)):
        for person in fitting(name) if any(not m.role.startswith("relative") for m in groups[name]) else ():
            extra = len(person.words) - len(name)
            married = any(w.endswith("ne") for w in person.words)
            if extra == 1 or (extra == 2 and married):
                longer.setdefault(name, []).append(person.words)
                shorter.setdefault(person.words, []).append(name)
            elif extra > 1:
                mixed.add(person.words)
        add(_Person(name))
    by_letter.clear()

    for name in sorted(groups, key=lambda n: (-len(n), n)):
        found = _same_full_name(groups[name], bool(patient_names - {name}))
        above = longer.get(name, [])
        people = [p for n in above for m in groups[n] if (p := known[m])]
        one = people[0] if len({id(p) for p in people}) == 1 else None
        alone = all(len(shorter[n]) == 1 or _is_married_name(n, shorter[n]) for n in above)
        for m, person in found.items():
            if name in mixed:
                person = None
            if above and not m.role.startswith("relative") and person and not person.relative:
                if one and alone and not one.relative and one.doctor == m.doctor:
                    person = one
                elif not (m.doctor and not any(p.doctor for p in people)):
                    is_other = all(p.relative for p in people) and m.role == "patient"
                    person = person if is_other else None
            known[m] = person
        for person in dict.fromkeys(known[m] for m in found):
            if person and person.words == name:
                add(person)

    # 3. The short forms: with an initial, then one word.
    for m in sorted(set(unique) - set(full), key=lambda m: (-len(m.words), m)):
        fits = fitting(m.words)
        doctors = [p for p in fits if p.doctor]
        if m.role.startswith("relative") and not any(p.relative for p in fits):
            known[m] = add(_Person(m.words, m.doctor, relative=True))
        elif m.role == "patient" and len(m.words) == 1:
            known[m] = None  # the rest of the name was not found
        elif m.doctor:
            # "Dr. Teszt" is never the patient Teszt Elek.
            known[m] = add(_Person(m.words, True)) if not doctors else None
            if len(doctors) == 1:
                known[m] = doctors[0]
        elif not fits:
            known[m] = add(_Person(m.words))
        else:
            known[m] = fits[0] if len(fits) == 1 and not doctors else None

    numbers: dict[int, int] = {}
    count = 0
    for start, m in sorted(mentions.items()):
        if person := known[m]:
            if person.number is None:
                count += 1
                person.number = count
            numbers[start] = person.number
    return numbers


def _redact(text: str, spans: list[PiiSpan], people: dict[int, int] | None = None) -> str:
    """The text with a placeholder for each span. people: from _number_people."""
    people = people or {}
    pieces = []
    pos = 0
    for span in sorted(spans, key=lambda s: s.start):
        pieces += [text[pos : span.start], placeholder(span.label, people.get(span.start))]
        pos = span.end
    return "".join([*pieces, text[pos:]])


def _label_count_dict(spans: list[PiiSpan]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for s in spans:
        counts[s.label] = counts.get(s.label, 0) + 1
    return counts


# --- PDF conversion ---


_BARE_NAME_RE = re.compile(
    rf"(?<![{_UPPER}{_LOWER}]){_HU_FULL_NAME_ANYCASE}(?![{_UPPER}{_LOWER}])"
)


def _filename_search_text(stem: str) -> str:
    """A file name in the form that the text rules read, with the same length."""
    # "_" stands for a space, but inside an e-mail address it is a part of it.
    # In a date it stands for a dash, as the date rules do not read a space there.
    text = re.sub(r"(?<!\d)((?:19|20)\d\d)_(\d\d)_(?=\d\d(?!\d))", r"\1-\2-", stem)
    text = re.sub(r"_(?!(?<=[A-Za-z]_)[A-Za-z0-9._%+-]*@)", " ", text)
    # " - " starts a new field, as a line end does in a document. So a document
    # type ("Lelet", "Vizsgálat") does not count as a part of the name before
    # it, and two documents of one date keep different names. Between digits the
    # dash can be a part of a phone number.
    return re.sub(r"(?<=\s)[-–—](?=\s)(?!(?<=\d\s-)\s\d)", "\n", text)


def redact_filename(filename: str) -> str:
    stem = Path(filename).stem
    text = _filename_search_text(stem)
    # A file name has no labels, so here a bare full name counts too.
    names = [PiiSpan(m.start(), m.end(), "NAME", m.group()) for m in _BARE_NAME_RE.finditer(text)]
    redacted = _redact(stem, _merge_spans(_find_all_pii(text, in_file_name=True).spans + names))
    return re.sub(r"\s{2,}", " ", redacted).strip()


def _conversion_problems(result) -> list[str]:
    """What Docling could not convert; empty when the result is complete.

    When a stage fails on some pages, Docling drops those pages and returns the
    rest as PARTIAL_SUCCESS with no exception, so this has to be checked.
    """
    from docling.datamodel.base_models import ConversionStatus

    if result.status == ConversionStatus.SUCCESS:
        return []
    return [item.error_message for item in result.errors] or [
        f"Docling status: {result.status.value}"
    ]


_LOST_PAGE = re.compile(r"^Page (\d+):")


def _lost_page_numbers(problems: list[str]) -> list[int]:
    """The page numbers that Docling names in its errors, in order."""
    pages = {int(m.group(1)) for p in problems if (m := _LOST_PAGE.match(p))}
    return sorted(pages)


def _join_numbers(numbers: list[int], suffix: str, last_joiner: str) -> str:
    items = [f"{n}{suffix}" for n in numbers]
    if len(items) == 1:
        return items[0]
    return f"{', '.join(items[:-1])} {last_joiner} {items[-1]}"


def partial_output_note(problems: list[str]) -> str:
    """The warning at the top of a saved file that has pages missing.

    It is added after redaction, so the redaction rules never read it, and it
    uses the app language, as the file is read later away from the window.
    """
    pages = _lost_page_numbers(problems)
    if not pages:
        return t("partial_file_note_unknown")
    if get_language() == "hu":
        numbers = _join_numbers(pages, ".", "és")
    else:
        numbers = _join_numbers(pages, "", "and")
    key = "partial_file_note_one" if len(pages) == 1 else "partial_file_note_many"
    return t(key, pages=numbers)


def convert_pdf(pdf_path: str, converter) -> str:
    """The Markdown of a complete conversion. Raises PartialConversionError if not."""
    markdown, problems = convert_pdf_detailed(pdf_path, converter)
    if problems:
        raise PartialConversionError(problems)
    return markdown


def convert_pdf_detailed(pdf_path: str, converter) -> tuple[str, list[str]]:
    """The Markdown, and what is missing from it (empty when complete)."""
    source = pdf_path
    if _is_windows():
        # docling-parse passes filesystem paths to native code as UTF-8 bytes.
        # Windows native path APIs do not reliably interpret those bytes, so
        # user directories and filenames containing Hungarian characters can
        # be rejected as invalid documents. A DocumentStream keeps the display
        # name while letting Python open the Unicode path safely.
        from docling.datamodel.base_models import DocumentStream

        path = Path(pdf_path)
        pdf_bytes = path.read_bytes()
        _LOGGER.info(
            "PDF preflight: bytes=%d header=%r",
            len(pdf_bytes),
            pdf_bytes[:8],
        )
        try:
            import pypdfium2 as pdfium

            probe = pdfium.PdfDocument(BytesIO(pdf_bytes))
            try:
                _LOGGER.info("PDFium preflight: pages=%d", len(probe))
            finally:
                probe.close()
        except Exception:
            _LOGGER.exception("PDFium preflight failed")

        source = DocumentStream(name=path.name, stream=BytesIO(pdf_bytes))

    _LOGGER.info("Starting Docling conversion with source type %s", type(source).__name__)
    result = converter.convert(source)
    _LOGGER.info("Docling conversion completed")
    return result.document.export_to_markdown(), _conversion_problems(result)


# --- Docling loading ---


def build_docling_converter():
    from medical_redactor_onnx.register_docling import (
        install_docling_torch_free_shims,
        register_onnx_tableformer,
    )

    install_docling_torch_free_shims()
    register_onnx_tableformer()
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.object_detection_engine_options import (
        OnnxRuntimeObjectDetectionEngineOptions,
    )
    from docling.datamodel.pipeline_options import (
        LayoutObjectDetectionOptions,
        RapidOcrOptions,
        ThreadedPdfPipelineOptions,
    )
    from docling.document_converter import DocumentConverter
    from docling.document_converter import PdfFormatOption

    pipeline_options = ThreadedPdfPipelineOptions()
    pipeline_options.layout_options = LayoutObjectDetectionOptions.from_preset(
        "layout_heron_default",
        engine_options=OnnxRuntimeObjectDetectionEngineOptions(),
        create_orphan_clusters=True,
    )
    pipeline_options.ocr_options = RapidOcrOptions(backend="onnxruntime", lang=["english"])
    pipeline_options.table_batch_size = TABLE_BATCH_SIZE

    if _is_windows():
        _preflight_windows_hf_cache(pipeline_options.layout_options)

    pdf_format_option = PdfFormatOption(pipeline_options=pipeline_options)
    if _is_windows():
        # The docling-parse backend depends on a large external resource tree.
        # An external glyph map has repeatedly been unavailable on a real
        # Windows installation even when the installer verified it. PDFium is
        # already bundled, supports Unicode streams, and needs no such files.
        from docling.backend.pypdfium2_backend import PyPdfiumDocumentBackend

        pdf_format_option = PdfFormatOption(
            pipeline_options=pipeline_options,
            backend=PyPdfiumDocumentBackend,
        )

    return DocumentConverter(
        format_options={
            InputFormat.PDF: pdf_format_option,
        }
    )


def _preflight_windows_hf_cache(layout_options) -> None:
    """Finish the Windows symlink check before HF starts parallel downloads."""
    from pathlib import Path

    from huggingface_hub import constants
    from huggingface_hub.file_download import (
        are_symlinks_supported,
        repo_folder_name,
    )

    engine_type = layout_options.engine_options.engine_type
    engine_config = layout_options.model_spec.engine_overrides.get(engine_type)
    repo_id = (
        engine_config.repo_id
        if engine_config is not None and engine_config.repo_id
        else layout_options.model_spec.repo_id
    )
    cache_dir = Path(constants.HF_HUB_CACHE) / repo_folder_name(
        repo_id=repo_id,
        repo_type="model",
    )
    are_symlinks_supported(cache_dir)


# --- NER model loading ---


def load_ner_model():
    from medical_redactor_onnx.ner_onnx import OnnxNerPipeline
    from medical_redactor_onnx.paths import hubert_ner_dir

    return OnnxNerPipeline(hubert_ner_dir(require=True))


# --- Messages of a run ---


def _say(
    log: Callable[[str], None] | None, key: str, level: int = logging.INFO, **params
) -> None:
    """One line of a run: in the app language to the window, in English to the log file.

    A value that has words of its own is a function that takes the language.
    """

    def line(lang: str) -> str:
        values = {name: v(lang) if callable(v) else v for name, v in params.items()}
        return text_in(lang, key, **values)

    _LOGGER.log(level, "%s", line("en"))
    if log:
        log(line(get_language()))


def _shown_file(path: str | Path, place: str = "") -> str:
    """A file in a message. Its name can be the name of the patient, so it is masked."""
    return f"{mask_file(path)} {place}".rstrip()


def _types_text(counts: dict[str, int], lang: str) -> str:
    ordered = sorted(counts.items(), key=lambda item: -item[1])
    return ", ".join(f"{text_in(lang, f'type_{label}')}: {n}" for label, n in ordered)


# --- Public API ---


def process_file_detailed(
    pdf_path: str,
    nlp,
    converter,
    log: Callable[[str], None] | None = None,
    on_stage: Callable[[Stage], None] | None = None,
    place: str = "",
) -> tuple[str, dict[str, int], list[str]]:
    """The redacted text, its per-label counts, and what is missing from it.

    place: where the file is in a run of several, such as "(2/5)", for the log
    """
    _say(log, "run_converting", file=_shown_file(pdf_path, place))
    if on_stage:
        on_stage(Stage.CONVERTING)

    markdown, problems = convert_pdf_detailed(pdf_path, converter)
    markdown = _collapse_repeated_table_row_cells(markdown)

    if problems:
        detail = sanitize_log("; ".join(problems))
        _say(log, "run_incomplete", logging.WARNING, detail=detail)
    _say(log, "run_extracted", chars=len(markdown))
    if on_stage:
        on_stage(Stage.REDACTING)

    found = _find_all_pii(markdown, _find_ner_pii(markdown, nlp))
    counts = _label_count_dict(found.spans)

    _say(
        log, "run_hits", ner=found.ner_hits, rules=found.rule_hits, merged=len(found.spans)
    )
    if counts:
        _say(log, "run_breakdown", counts=lambda lang: _types_text(counts, lang))
    else:
        _say(log, "run_no_pii", logging.WARNING)

    people = _number_people(markdown, found.spans)
    return _redact(markdown, found.spans, people), counts, problems


def process_file(
    pdf_path: str,
    nlp,
    converter,
    log: Callable[[str], None] | None = None,
) -> str:
    """The redacted text of a complete conversion. Raises PartialConversionError if not."""
    redacted, _counts, problems = process_file_detailed(pdf_path, nlp, converter, log=log)
    if problems:
        raise PartialConversionError(problems)
    return redacted


# Accent-folding for manual redact: OCR frequently strips accents ("FEHER"
# from "Fehér"), and IGNORECASE alone does not bridge that.
_ACCENT_CLASS: dict[str, str] = {}
for _group in ("aá", "eé", "ií", "oóöő", "uúüű"):
    for _ch in _group:
        _ACCENT_CLASS[_ch] = f"[{_group}]"


def _accent_insensitive_pattern(literal: str) -> str:
    return "".join(_ACCENT_CLASS.get(c.lower(), re.escape(c)) for c in literal)


# What can stand between the parts of a value that a user types.
_VALUE_SEP = r"[\s\-–—._]"
_WORD_START = r"(?<![^\W_])"
_WORD_END = r"(?![^\W_])"
_NOT_LOWER = rf"(?-i:(?![{_LOWER}]))"  # the match itself starts with a capital
_ANY_ENDING = "|".join(
    _accent_insensitive_pattern(e)
    for e in sorted(_CASE_ENDINGS | _NAME_ENDINGS, key=lambda e: (-len(e), e))
)
_ENDING_BASE = "(?:n[eé]|[eé]k|[eé])?"  # Pálnénak, Páléknál, Páléhoz
_MAX_REORDERED_PARTS = 5


def _with_ending(word: str) -> str:
    """The pattern of a word with an optional Hungarian ending."""
    plain = _accent_insensitive_pattern(word)
    if not word[-1].isalpha():
        return plain
    # Pál -> Páll(al), but Kovács -> Kováccs(al)
    last = 2 if word[-2:].casefold() in _DIGRAPHS else 1
    doubled = _accent_insensitive_pattern(word[:-last] + word[-last] + word[-last:])
    doubling = "|".join(_accent_insensitive_pattern(e) for e in _DOUBLING_ENDINGS)
    return rf"(?:{plain}{_ENDING_BASE}(?:{_ANY_ENDING})?|{doubled}(?:{doubling}))"


# A phone number without its prefix: 1 234 5678 or 30 123 4567. The prefix has
# several forms, and all of them mean the same number.
_TYPED_PHONE_RE = re.compile(r"(0036|36|06)?(\d{8,9})")
_NUMBER_SEP = r"[\s\-–—._/()]*"  # a number can have slashes and brackets inside


def _manual_number_pattern(digits: str, label: str) -> str:
    """The pattern of a long number, grouped in any way."""
    prefix = ""
    phone = _TYPED_PHONE_RE.fullmatch(digits)
    if phone and (phone.group(1) or label == "PHONE"):
        digits = phone.group(2)
        opening = r"(?:\((?=[^()\n]{1,8}\)))?"
        prefix = rf"(?:{opening}(?:\+?36|0036|06){_NUMBER_SEP})?{opening}"
    return rf"(?<!\d){prefix}{_NUMBER_SEP.join(digits)}(?!\d)"


def _manual_pattern(value: str, label: str) -> re.Pattern | None:
    """What to look for when a user types a value. None when nothing is left of it."""
    parts = [p for p in re.split(rf"{_VALUE_SEP}+", value.strip()) if p]
    if not parts:
        return None
    count = len(parts)

    if count == 1 and parts[0].isalpha():
        # One word also is a piece of other words (Kis, kismedence), so only the
        # whole word counts, and a short one only with a capital.
        if len(parts[0]) < 2:
            return None
        capital = _NOT_LOWER if len(parts[0]) < 4 else ""
        return re.compile(
            rf"{_WORD_START}{capital}{_with_ending(parts[0])}{_WORD_END}", re.IGNORECASE
        )

    digits = re.sub(r"\D", "", value)
    if len(digits) >= 6 and re.fullmatch(rf"\+?(?:\d|{_NUMBER_SEP})+", value.strip()):
        return re.compile(_manual_number_pattern(digits, label))

    if label != "NAME" or count == 1:
        sep = f"{_VALUE_SEP}*"
        pieces = [_accent_insensitive_pattern(p) for p in parts]
        start = r"(?<!\d)" if parts[0][0].isdigit() else ""
        end = r"(?!\d)" if parts[-1][-1].isdigit() else ""
        return re.compile(start + sep.join(pieces) + end, re.IGNORECASE)

    # Longest first, because the first alternative that fits wins.
    runs = [
        tuple(parts[i : i + size])
        for size in range(count, 1, -1)
        for i in range(count - size + 1)
    ]
    orders = [tuple(parts)]
    if count <= _MAX_REORDERED_PARTS:
        orders = list(dict.fromkeys(itertools.permutations(parts)))
    sep = f"{_VALUE_SEP}*"
    patterns = []
    for words in dict.fromkeys(orders + runs):
        first = "".join(_accent_insensitive_pattern(w) + sep for w in words[:-1])
        patterns.append(f"{_WORD_START}{first}{_with_ending(words[-1])}{_WORD_END}")
    for words in runs:
        # Joined to other letters ("DrKis Pál", "Kis Pálékét"). With capitals it
        # is still the name, so the rest of the word goes too.
        exact = sep.join(_NOT_LOWER + _accent_insensitive_pattern(w) for w in words)
        patterns.append(rf"{exact}[^\W_]*")
    for part in dict.fromkeys(parts):
        if len(part) >= 3 and part.isalpha():
            patterns.append(f"{_WORD_START}{_NOT_LOWER}{_with_ending(part)}{_WORD_END}")
    return re.compile("|".join(patterns), re.IGNORECASE)


PLACEHOLDER_RE = re.compile(
    "|".join(
        re.escape(placeholder(label)[:-1]) + r"(?:_\d+)?\]"
        for label in (*PLACEHOLDER_MAP, CUSTOM_TYPE)
    )
)


def _replace_value(text: str, pattern: re.Pattern, new: str) -> tuple[str, int]:
    """Replace the value, but never inside a placeholder of an earlier run."""
    pieces: list[str] = []
    total = pos = 0
    for old in itertools.chain(PLACEHOLDER_RE.finditer(text), [None]):
        piece, count = pattern.subn(new, text[pos : old.start() if old else len(text)])
        pieces.append(piece)
        total += count
        if old:
            pieces.append(old.group())
            pos = old.end()
    return "".join(pieces), total


# --- Output files ---


def _free_path(folder: Path, stem: str, is_taken: Callable[[Path], bool]) -> Path:
    """The path of a new output file: "name.md", or "name (2).md" when that is taken."""
    path = folder / f"{stem}.md"
    counter = 2
    while is_taken(path):
        path = folder / f"{stem} ({counter}).md"
        counter += 1
    return path


def _write_output(path: Path, text: str) -> None:
    """Write through a temporary file, so that a sudden stop leaves no half file."""
    temporary = path.with_name(f".{APP_ID}-{os.getpid()}.part")
    try:
        with temporary.open("w", encoding="utf-8") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def manual_redact_folder(
    output_dir: str,
    value: str,
    label: str = "NAME",
    dry_run: bool = False,
    written: dict[str, str] | None = None,
) -> tuple[int, int]:
    """Replace a value in every output file, in the text and in the file name.

    Returns the number of replacements and of files that have one. With dry_run
    it only counts. `written` is the dict of process_pdfs: a renamed file keeps
    its source PDF there, so that a later run does not write over it.
    """
    written = {} if written is None else written
    remember_private(output_dir, value)
    new = placeholder(label)
    pattern = _manual_pattern(value, label)
    if pattern is None:
        return 0, 0

    total_replacements = 0
    files_touched = 0
    for md in sorted(Path(output_dir).glob("*.md")):
        new_text, in_text = _replace_value(md.read_text(encoding="utf-8"), pattern, new)
        new_stem, in_name = _replace_value(md.stem, pattern, new)
        if not in_text + in_name:
            continue
        total_replacements += in_text + in_name
        files_touched += 1
        renamed = _free_path(md.parent, new_stem, Path.exists) if in_name else md
        remember_private(md, renamed)
        if dry_run:
            continue
        if in_text:
            _write_output(md, new_text)
        if in_name:
            md.rename(renamed)
            source = written.pop(str(md).casefold(), "a PDF of an earlier session")
            written[str(renamed).casefold()] = source

    return total_replacements, files_touched


def process_pdfs(
    pdf_paths: list[str],
    output_dir: str | None,
    stop_event: threading.Event | None = None,
    log: Callable[[str], None] | None = None,
    progress: Callable[[int, int], None] | None = None,
    on_file_event: Callable[[FileEvent], None] | None = None,
    written: dict[str, str] | None = None,
):
    """Redact files. `written` remembers which source PDF each output belongs to.

    Its keys are output paths in casefold form, because Windows ignores the case
    of a file name. Pass the same dict to every run of a session.
    """
    written = {} if written is None else written
    # Before the first message, so that no name reaches a log.
    remember_private(*pdf_paths, output_dir)

    # output_dir=None saves each .md next to its source PDF
    output_path = Path(output_dir) if output_dir else None
    if output_path:
        output_path.mkdir(parents=True, exist_ok=True)

    pdfs = [Path(p) for p in pdf_paths]
    total = len(pdfs)

    _say(log, "run_log_file", path=display_log_path())
    _say(log, "run_loading_converter", total=total)
    converter = build_docling_converter()

    _say(log, "run_loading_ner")
    nlp = load_ner_model()
    _say(log, "run_models_loaded")

    success = 0
    incomplete = 0
    for i, pdf in enumerate(pdfs):
        if stop_event and stop_event.is_set():
            _say(log, "run_stopped", finished=success + incomplete)
            return

        # All names look the same in the log, so the place tells which file it is.
        place = f"({i + 1}/{total})" if total > 1 else ""
        try:
            on_stage = None
            if on_file_event:
                on_stage = lambda stage, p=str(pdf): on_file_event(FileEvent(path=p, stage=stage))
            redacted, counts, problems = process_file_detailed(
                str(pdf), nlp, converter, log=log, on_stage=on_stage, place=place
            )
            out_dir = output_path if output_path else pdf.parent
            # Two PDFs can get the same redacted name, so the output of another
            # file is taken. The own output of this PDF is replaced: a second run
            # gives the same files.
            out_file = _free_path(
                out_dir,
                redact_filename(pdf.name),
                lambda path: written.get(str(path).casefold(), str(pdf)) != str(pdf),
            )
            remember_private(out_file)
            if problems:
                redacted = f"{partial_output_note(problems)}\n\n{redacted}"
            _write_output(out_file, redacted)
            written[str(out_file).casefold()] = str(pdf)
            if problems:
                incomplete += 1
            else:
                success += 1
            _say(log, "run_saved", file=_shown_file(out_file, place))
            if on_file_event:
                on_file_event(FileEvent(
                    path=str(pdf),
                    stage=Stage.PARTIAL if problems else Stage.DONE,
                    counts=counts,
                    output_name=out_file.name,
                    error="; ".join(problems) or None,
                ))
        except Exception as e:
            _LOGGER.exception("PDF processing failed")
            _say(
                log,
                "run_failed",
                logging.ERROR,
                file=_shown_file(pdf, place),
                detail=sanitize_log(str(e)),
            )
            if on_file_event:
                on_file_event(FileEvent(path=str(pdf), stage=Stage.FAILED, error=str(e)))

        if progress:
            progress(i + 1, total)

    if incomplete:
        _say(log, "run_done_incomplete", done=success, total=total, incomplete=incomplete)
    else:
        _say(log, "run_done", done=success, total=total)
    _say(log, "run_output_folder" if output_path else "run_output_beside")
