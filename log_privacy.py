"""The one place that removes names and folders from log text. No Qt here.

PDF files of patients often carry the name of the patient, and so do the
folders around them. The window tells the user that the log is safe to share,
so when this module is not sure, it removes too much and not too little.
"""

from __future__ import annotations

import re
import threading
import unicodedata
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import quote

import app_info

_MASK = "***"
_FILE_MASK = "XYZ"

# "md" with a digit after it is a checksum name (md5), not a file ending.
_ENDING = re.compile(r"\.(pdf(?![^\W\d_])|md(?!\w))", re.IGNORECASE)
_TECHNICAL = r"\.(?:pyc?|so|dll|exe|log|onnx|data|json|txt|yaml|toml)(?!\w)"
# Names of program files are plain ASCII without spaces. Others can be a person.
_TECHNICAL_NAME = re.compile(rf"[A-Za-z0-9_.+-]+{_TECHNICAL}", re.IGNORECASE)
_TECHNICAL_SPACED = re.compile(rf".*({_TECHNICAL})", re.IGNORECASE)
# "/lib/x.py:12: text": the path surely ends here, the text after it can stay.
_CLEAR_END = re.compile(
    rf"(?:.*?[\\/])??[A-Za-z0-9_.+-]+{_TECHNICAL}(?=[:'\"]|, line|$)", re.IGNORECASE
)

_PATH_START = re.compile(
    r"""
      (?<![^\W_])[A-Z]:[\\/]+           # C:\  C:/  and C:\\ in a repr
    | (?<![\w\\%])\\{2,}(?=[^\s\\])     # \\server
    | (?<![\w/.~<])(?:~|\.{1,2})?/(?![/\s])
    | (?<![\w:/])//(?=\w)               # //server, but not https://server
    | (?<=file:)///?(?=[^/\s])
    | (?<![\w~])~\\+
    """,
    re.IGNORECASE | re.VERBOSE,
)
_SEPARATOR = re.compile(r"[\\/]+")

_MIN_NAME_LENGTH = 3
# Words that name no person. To mask them everywhere would only spoil the log.
_COMMON_NAMES = {
    "documents", "downloads", "desktop", "dokumentumok", "letöltések", "asztal",
    "leletek", "lelet", "home", "users", "media", "mnt", "run", "tmp", "var", "usr",
    "volumes", app_info.APP_ID,
}

_lock = threading.Lock()
_remembered: dict[str, tuple[re.Pattern, str]] = {}  # text in small letters -> pattern, mask
_rules: tuple[tuple[str, re.Pattern, str], ...] = ()  # the same, longest text first


def mask_file(path) -> str:
    ending = _ENDING.search(str(path)[-4:])
    return f"{_FILE_MASK}.{ending.group(1).lower()}" if ending else _MASK


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _pure_path(text: str) -> PurePosixPath | PureWindowsPath:
    if re.match(r"[A-Za-z]:[\\/]|\\\\", text):
        return PureWindowsPath(text)
    return PurePosixPath(text)


def _spellings(text: str) -> set[str]:
    """The ways in which a message can write the same name or path."""
    slashes = text.replace("\\", "/")
    return {
        text,
        text.replace("\\", "\\\\"),  # repr
        slashes,
        quote(slashes),
        quote(unicodedata.normalize("NFD", slashes)),
    }


def remember_private(*paths) -> None:
    """Mask these paths, and the names in them, until the program ends."""
    home = _pure_path(_nfc(str(Path.home())))
    skip = _COMMON_NAMES | {part.lower() for part in home.parts}
    found: dict[str, str] = {}

    def add(text: str, mask: str) -> None:
        for spelling in _spellings(text):
            found[spelling.lower()] = mask

    for raw in paths:
        if not raw or not str(raw).strip():
            continue
        path = _pure_path(_nfc(str(raw)))
        names = [part for part in path.parts if part != path.anchor]
        if not names:
            continue
        mask = mask_file(path)
        if mask != _MASK:
            add(names.pop(), mask)
            names.append(path.stem)
        # The home folder itself becomes "~" and its parents say nothing.
        if len(path.parts) > 1 and path != home and path not in home.parents:
            add(str(path), mask)
        for name in names:
            if len(name) >= _MIN_NAME_LENGTH and name.lower() not in skip:
                add(name, _MASK)

    global _rules
    with _lock:
        # A run calls this once for each file, so only a new text costs time.
        new = [text for text in found if text not in _remembered]
        if not new:
            return
        for text in new:
            # Not inside a longer word: a folder "red" must not spoil "redactor".
            pattern = re.compile(rf"(?<![^\W\d_]){re.escape(text)}(?![^\W\d_])", re.IGNORECASE)
            _remembered[text] = (pattern, found[text])
        _rules = tuple(
            (text, *_remembered[text]) for text in sorted(_remembered, key=len, reverse=True)
        )


def _mask_remembered(msg: str) -> str:
    folded = msg.lower()
    for text, pattern, mask in _rules:
        if text in folded:  # much faster than the pattern when there are many files
            msg = pattern.sub(lambda _: mask, msg)
            folded = msg.lower()
    return msg


def _mask_home(msg: str) -> str:
    home = _nfc(str(Path.home()))
    if len(_pure_path(home).parts) < 2:
        return msg
    for spelling in sorted(_spellings(home), key=len, reverse=True):
        msg = re.sub(
            rf"(?<!\w){re.escape(spelling)}(?=[\\/'\":,;)]|\s*$)",
            "~",
            msg,
            flags=re.IGNORECASE | re.MULTILINE,
        )
    return msg


def _mask_last_part(last: str) -> str:
    """The last part of a path, with the text that follows it on the line."""
    technical = _TECHNICAL_NAME.match(last)
    if technical:
        return last
    endings = list(_ENDING.finditer(last))
    if endings:
        return f"{_FILE_MASK}.{endings[-1].group(1).lower()}{last[endings[-1].end():]}"
    spaced = _TECHNICAL_SPACED.match(last)
    if spaced:
        return f"{_MASK}{spaced.group(1)}{last[spaced.end():]}"
    return _MASK if last.strip() else last


def _mask_paths(line: str) -> str:
    """Folder names may have spaces, so a path without quotes can end anywhere.

    It is read up to the last separator on the line. That can take words of
    the message with it, but it never leaves half of a name behind.
    """
    done = []
    position = 0
    while start := _PATH_START.search(line, position):
        done.append(line[position:start.start()])
        end = len(line)
        before = line[start.start() - 1] if start.start() else ""
        if before in ("'", '"'):
            closing = re.compile(rf"{before}(?!\w)").search(line, start.end())
            if closing:
                end = closing.start()
        body = line[start.end():end]
        clear = _CLEAR_END.match(body)
        if clear:
            end = start.end() + clear.end()
            body = clear.group()
        separators = list(_SEPARATOR.finditer(body))
        root = start.group()
        if separators and body[separators[-1].end():].strip() == "":
            body = body[:separators[-1].start()]  # "/a/b/" is the folder b
            separators.pop()
        folders = f"{_MASK}{root[-1]}" if separators else ""
        last = body[separators[-1].end():] if separators else body
        done.append(f"{root}{folders}{_mask_last_part(last)}")
        position = end
    done.append(line[position:])
    return "".join(done)


def _name_start(line: str, first: int, end: int) -> int:
    """Where the file name that ends at `end` can start at the earliest."""
    closed = 0  # "Name (2).pdf": brackets that are complete belong to the name
    index = end
    while index > first:
        char = line[index - 1]
        if char == ")":
            closed += 1
        elif char == "(" and closed:
            closed -= 1
        elif not closed:
            in_word = (
                char == "'" and index - 2 >= first
                and line[index - 2].isalnum() and line[index].isalnum()
            )
            if char in ":=\"'(" and not in_word:
                break
        index -= 1
    while index < end and line[index].isspace():
        index += 1
    return index


def _mask_bare_files(line: str) -> str:
    done = []
    position = 0
    for ending in _ENDING.finditer(line):
        name = line[position:ending.start()]
        if re.search(rf"(?<!\w){_FILE_MASK}$", name):  # masked before
            done.append(line[position:ending.end()])
        else:
            start = _name_start(line, position, ending.start())
            done.append(f"{line[position:start]}{_FILE_MASK}.{ending.group(1).lower()}")
        position = ending.end()
    done.append(line[position:])
    return "".join(done)


def _clean(msg: str) -> str:
    msg = _mask_home(_mask_remembered(msg))
    return "".join(
        _mask_bare_files(_mask_paths(line.rstrip("\r\n"))) + line[len(line.rstrip("\r\n")):]
        for line in msg.splitlines(keepends=True)
    )


def sanitize_log(msg: str) -> str:
    # The path of our own log file names no patient, and the user must find it.
    own_log = app_info.display_log_path()
    return own_log.join(_clean(part) for part in _nfc(str(msg)).split(own_log))
