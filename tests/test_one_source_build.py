"""One-source guards for the installer, the build files and the dependencies.

The build files are not Python and cannot import app_info.py, so they repeat a
few facts. These tests compare every copy with its source.
"""

import ast
import os
import re
import subprocess
import sys

import pytest

from app_info import APP_ID, ICON_PATH, VERSION, WINDOWS_INSTALL_DIR
from gui.i18n import text_in
from medical_redactor_onnx.download import MANIFEST_PATH, load_model_specs
from redactor import PLACEHOLDER_MAP
from scripts.check_dependencies import is_forbidden
from tests.one_source import ROOT, app_files, read, report, strings, tree, where

WORKFLOW = ".github/workflows/release.yml"
VERIFIER = "scripts/verify_windows_installer.ps1"
INSTALLER = "packaging/medical-redactor.iss"
RPM_SPEC = "packaging/medical-redactor.rpmspec"
RPM_SCRIPT = "packaging/build_rpm.sh"
DESKTOP = "packaging/medical-redactor.desktop"
BUNDLE_SPEC = "packaging/medical-redactor.spec"
BUILD_FILES = [
    WORKFLOW,
    VERIFIER,
    "setup.sh",
    *sorted(str(path.relative_to(ROOT)) for path in (ROOT / "packaging").iterdir()),
]
PYTHON_DOCS = ["README.md", "manual.md", "AGENTS.md"]


def matches(relative: str, pattern: str, text: str | None = None) -> list[tuple[str, str]]:
    """(file:line, first group or whole match) of every hit in a file."""
    text = read(relative) if text is None else text
    return [
        (f"{relative}:{text.count(chr(10), 0, hit.start()) + 1}", hit[hit.re.groups and 1])
        for hit in re.finditer(pattern, text, re.MULTILINE)
    ]


def differences(relative: str, pattern: str, wanted: str, text: str | None = None) -> list[str]:
    """Every hit that is not `wanted`. No hit at all is a problem too."""
    found = matches(relative, pattern, text)
    if not found:
        return [f"{relative}: nothing matches {pattern}"]
    return [f"{place}: {value!r} is not {wanted!r}" for place, value in found if value != wanted]


# --- version ---


def typed_versions(relative: str, text: str | None = None) -> list[str]:
    # The manual candidate run has a number of its own, no release can have it.
    found = matches(relative, r"\b\d+\.\d+\.\d+\b", text)
    return [f"{place}: version {value}" for place, value in found if value != "9999.0.0"]


def test_no_build_file_types_a_version():
    """C6: the version is only in app_info.py."""
    report([hit for name in BUILD_FILES for hit in typed_versions(name)], "app_info.VERSION")


def test_the_example_commands_of_the_docs_name_no_version():
    """C6: build_rpm.sh takes the version from app_info.py."""
    found = [hit for name in PYTHON_DOCS for hit in matches(name, r"build_rpm\.sh +v?\d[\w.]*")]
    found += matches("AGENTS.md", r"\bv?\d+\.\d+\.\d+\b")
    report(
        [f"{place}: {value}" for place, value in found],
        "packaging/build_rpm.sh without a number, it reads app_info.VERSION",
    )


def test_a_build_without_a_version_stops():
    """C6: no default version, and a tag must be the version of the app."""
    assert "import app_info; print(app_info.VERSION)" in read(RPM_SCRIPT)
    assert "%{!?version:%{error:" in read(RPM_SPEC)
    for name in ("MyAppVersion", "MyAppNumericVersion"):
        assert re.search(rf"#ifndef {name}\n +#error .+\n#endif", read(INSTALLER)), name
        assert f"#define {name}" not in read(INSTALLER)

    steps = re.findall(
        r"      - name: Check that the tag is the app version\n(.*?)(?=      - )",
        read(WORKFLOW),
        re.DOTALL,
    )
    assert len(steps) == 2  # Linux and Windows
    assert steps[0] == steps[1]
    assert "if: startsWith(github.ref, 'refs/tags/v')" in steps[0]
    assert "import app_info; print(app_info.VERSION)" in steps[0]
    assert "exit 1" in steps[0]


VERSION_IN_TEXT = re.compile(rf"(?<![\d.]){re.escape(VERSION)}(?![\d.]*\d)")


def python_versions(place: str, module: ast.Module) -> list[str]:
    return [
        f"{place}:{node.lineno}: {node.value!r}"
        for node in ast.walk(module)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and VERSION_IN_TEXT.search(node.value)
    ]


def test_no_python_file_types_the_version():
    """C6: the code and the tests import the version."""
    files = [*app_files(), *sorted((ROOT / "tests").glob("*.py"))]
    report(
        [
            hit
            for path in files
            if path != ROOT / "app_info.py"
            for hit in python_versions(str(path.relative_to(ROOT)), tree(path))
        ],
        "app_info.VERSION",
    )


# --- system and bundle ---

# (file, the line of code) that may ask Python itself, with the reason.
SYSTEM_READS = {
    # It must run before the imports that load Qt, and concerns only Linux.
    ("main.py", 'if sys.platform.startswith("linux"):'),
    # It writes the path of the program to the log and decides nothing.
    ("diagnostics.py", "sys.executable,"),
}


def system_reads(place: str, text: str) -> list[str]:
    problems = []
    lines = text.splitlines()
    for node in ast.walk(ast.parse(text)):
        found = None
        if isinstance(node, ast.Attribute):
            found = f"{getattr(node.value, 'id', '')}.{node.attr}"
        elif isinstance(node, ast.ImportFrom) and node.module in ("sys", "os", "platform"):
            found = next(
                (f"{node.module}.{a.name}" for a in node.names if a.name in _SYSTEM_NAMES), None
            )
        elif isinstance(node, ast.Constant) and node.value in ("frozen", "_MEIPASS"):
            found = f"sys.{node.value}"
        if found not in {f"{module}.{name}" for module, name in _SYSTEM_READS}:
            continue
        if (place, lines[node.lineno - 1].strip()) not in SYSTEM_READS:
            problems.append(f"{place}:{node.lineno}: {found}")
    return problems


_SYSTEM_READS = [
    ("sys", "platform"), ("sys", "frozen"), ("sys", "executable"), ("sys", "_MEIPASS"),
    ("os", "name"), ("platform", "system"),
]  # fmt: skip
_SYSTEM_NAMES = {name for _, name in _SYSTEM_READS}


def test_only_app_info_asks_for_the_system():
    """C6: one answer to "is this Windows" and "is this a built release"."""
    report(
        [
            hit
            for path in app_files()
            if path != ROOT / "app_info.py"
            for hit in system_reads(str(path.relative_to(ROOT)), path.read_text(encoding="utf-8"))
        ],
        "is_windows(), is_frozen() or install_dir() of app_info.py",
    )


def missing_data_files(spec: str) -> list[str]:
    """The files of the code that the first `datas` list of the bundle does not have."""
    datas = next(
        ast.literal_eval(node.value)
        for node in ast.parse(spec).body
        if isinstance(node, ast.Assign) and node.targets[0].id == "datas"
    )
    targets = set()
    for source, folder in datas:
        source = (ROOT / "packaging" / source).resolve()
        files = source.rglob("*") if source.is_dir() else [source]
        base = source if source.is_dir() else source.parent
        targets |= {(ROOT / folder / file.relative_to(base)).resolve() for file in files}
    wanted = (MANIFEST_PATH, ICON_PATH)
    return [str(path.relative_to(ROOT)) for path in wanted if path not in targets]


def test_the_bundle_has_the_files_that_the_code_reads():
    """C2, L6: the manifest and the icon stand where app_info.ROOT expects them."""
    report(
        [f"{BUNDLE_SPEC}: no {name}" for name in missing_data_files(read(BUNDLE_SPEC))],
        "a line for the file in `datas`",
    )


def test_setup_goes_on_without_models(tmp_path):
    """C2: a fresh clone has no models. The app downloads them later."""
    setup = read("setup.sh")
    assert setup.index("check_dependencies.py") < setup.index("missing_files")
    script = re.search(r"<<'PY'\n(.*?)\nPY\n", setup, re.DOTALL)[1]
    done = subprocess.run(
        [sys.executable, "-B", "-c", script],
        cwd=ROOT,
        env={**os.environ, "MEDICAL_REDACTOR_MODEL_DIR": str(tmp_path)},
        capture_output=True, text=True, timeout=50,
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    lines = done.stdout.splitlines()
    assert len(lines) == len(load_model_specs())
    assert all(line.endswith(": not installed, the app downloads it") for line in lines)


# --- Python number ---


def test_every_place_names_the_same_python():
    """C6: the Python number is in .python-version, the docs repeat it for people."""
    wanted = read(".python-version").strip()
    problems = []
    for name in PYTHON_DOCS:
        problems += differences(name, r"[Pp]ython ?(3\.\d+)", wanted)
    for name in BUILD_FILES:
        typed = matches(name, r"python-version: .*|[Pp]ython ?3\.\d+")
        problems += [f"{place}: {value}" for place, value in typed]
    report(problems, ".python-version")

    assert '"python$(cat .python-version)" -m venv' in read("setup.sh")
    assert read(WORKFLOW).count("uses: actions/setup-python@") == 2
    assert read(WORKFLOW).count('python-version-file: ".python-version"') == 2


# --- names and texts ---


def test_the_app_has_one_name_in_each_language():
    """W1, W8: the names in the installer and the menu entry are the title of the app."""
    hu, en = text_in("hu", "app_title"), text_in("en", "app_title")
    problems = [
        *differences(DESKTOP, r"^Name=(.*)$", hu),
        *differences(DESKTOP, r"^Name\[en\]=(.*)$", en),
        *differences(INSTALLER, r'^#define MyAppName "(.*)"$', hu),
        *differences(INSTALLER, r"^english\.UninstallConfirmTitle=Uninstall (.*)$", en),
        *differences(
            INSTALLER,
            r"^english\.UninstallConfirmPrompt=Do you want to uninstall (.*)\?$",
            en,
        ),
        *differences(INSTALLER, r"^hungarian\.UninstallConfirmTitle=Az (.*) eltávolítása$", hu),
        # The object of the sentence has a "t" at the end.
        *differences(INSTALLER, r"^hungarian\.UninstallConfirmPrompt=.* az (.*)t\?$", hu),
    ]
    report(problems, 'the "app_title" text of gui/i18n.py')


FORMAL = (
    r"\b(?:Ön(?:nek|t|nél|től|höz|ök)?|szeretné|kívánja|kérjük|\w*kattintson|"
    r"\w*válass?za|válasszon|adja|írja|nyomja|törölje|távolítsa|indítsa|telepítse)\b"
)


def test_the_installer_speaks_to_the_user_like_the_app():
    """W9: the app says "te", so the installer has no formal Hungarian."""
    report(
        [f"{place}: {value}" for place, value in matches(INSTALLER, FORMAL)],
        'the informal "te" form, like gui/i18n.py',
    )


# A new type of personal data needs its words here and in the RPM description.
REMOVED = {
    "NAME": "names",
    "TAJ": "TAJ numbers",
    "DATE_OF_BIRTH": "birth dates",
    "ADDRESS": "addresses",
    "LOCATION": "place names",
    "PHONE": "phone numbers",
    "EMAIL": "e-mail addresses",
    "ORGANIZATION": "institutions",
    "DOCTOR_ID": "doctor stamp numbers",
    "COMPANY_ID": "company and tax numbers",
    "RECORD_ID": "record numbers",
}


def test_the_rpm_description_lists_every_removed_type():
    """W1: the list in the RPM description has the types of the redactor, all of them."""
    assert REMOVED.keys() == PLACEHOLDER_MAP.keys(), "give the new type its words in REMOVED"
    description = read(RPM_SPEC).split("%description\n")[1].split("%install")[0]
    listed = re.search(r"Removes (.*?), with an ONNX", " ".join(description.split()))
    assert listed, "the RPM description has no list of the removed types"
    words = listed[1].replace(", and record", ", record").split(", ")
    assert sorted(words) == sorted(REMOVED.values()), "use the types of redactor.PLACEHOLDER_MAP"


def test_the_menu_entry_and_the_rpm_have_one_summary():
    """W1: one short description of the app."""
    summary = matches(RPM_SPEC, r"^Summary: +(.*)$")[0][1]
    report(differences(DESKTOP, r"^Comment=(.*)$", summary), f"the Summary of {RPM_SPEC}")


# --- folder and program names ---

PROGRAM_NAMES = {
    INSTALLER: [
        r'^#define MyAppExeName "(.*)\.exe"',
        r"^UninstallDisplayIcon=\{app\}\\(.*)\.exe",
        r"^OutputBaseFilename=(.*)-\{#MyAppVersion\}",
        r'"\.\.\\dist\\([^\\"]*)\\',
        r"\{localappdata\}\\([^\\']*)\\models",
    ],
    VERIFIER: [
        r'Join-Path \$InstallDir "([^\\"]*)\.exe"',
        r'"logs\\([^\\"]*)\.log"',
        r'Join-Path \$env:LOCALAPPDATA "([^\\"]*)\\models"',
    ],
    WORKFLOW: [
        r"\./dist/([^/]*)/",
        r"\./dist/[^/]*/(\S*?)(?:\.exe)? --selftest",
        r"packaging[/\\]([\w-]*)\.(?:spec|iss)",
        r'"dist/([\w-]*)-\$VERSION-linux',
        r"-linux-x86_64\.tar\.gz\" (\S+)",
        r'7z a "([\w-]*)-\$VERSION-windows',
        r"-windows-x86_64\.zip\" (\S+)",
    ],
    RPM_SCRIPT: [
        r'\$PWD/dist/([^/"]*)"',
        r'\$BUNDLE/([^/"]*)"',
        r"packaging/([\w-]*)\.(?:rpmspec|spec)",
    ],
    RPM_SPEC: [
        r"^Name: +(.*)$",
        r"/usr/lib/([\w-]*)",
        r"/usr/lib/[\w-]*/([\w-]+)",
        r"/usr/bin/([\w-]+)",
        r"/([\w-]*)\.(?:desktop|svg)$(?<!icon\.svg)",
    ],
    DESKTOP: [r"^Exec=/usr/bin/(.*)$", r"^Icon=(.*)$"],
    BUNDLE_SPEC: [r'^ +name="(.*)"'],
}


@pytest.mark.parametrize("relative", PROGRAM_NAMES)
def test_every_build_file_uses_the_program_name(relative):
    """D10: program, package and data folder have the name of app_info.APP_ID."""
    problems = []
    for pattern in PROGRAM_NAMES[relative]:
        problems += differences(relative, pattern, APP_ID)
    report(problems, "app_info.APP_ID")


def test_the_installer_and_its_check_use_one_install_folder():
    """D10: the app shows the same folder in the path of its log file."""
    report(
        [
            *differences(
                INSTALLER, r"^DefaultDirName=\{localappdata\}\\(.*)$", WINDOWS_INSTALL_DIR
            ),
            *differences(
                VERIFIER, r'Join-Path \$env:LOCALAPPDATA "(Programs[^"]*)"', WINDOWS_INSTALL_DIR
            ),
        ],
        "app_info.WINDOWS_INSTALL_DIR",
    )


# --- dependencies ---


def pins(relative: str, text: str | None = None) -> dict[str, str]:
    """Package -> version range of one requirements file, extras left out."""
    found = {}
    for line in (read(relative) if text is None else text).splitlines():
        if hit := re.match(r"([A-Za-z0-9][\w.-]*)(?:\[[^]]*\])?([^#]*)", line):
            found[hit[1].lower()] = hit[2].strip()
    return found


def repeated_pins(files: dict[str, dict[str, str]]) -> list[str]:
    base = files["requirements.txt"]
    return [
        f"{name}: {package} is pinned again"
        for name, packages in files.items()
        if name != "requirements.txt"
        for package in packages
        if package in base
    ]


def test_every_package_is_pinned_once():
    """C6: the other files include requirements.txt, and docling follows docling-slim."""
    names = sorted(path.name for path in ROOT.glob("requirements*.txt"))
    files = {name: pins(name) for name in names}
    report(repeated_pins(files), "the line in requirements.txt")
    for name in names:
        if name != "requirements.txt":
            assert "-r requirements.txt" in read(name).splitlines(), name
    slim = files["requirements.txt"]["docling-slim"]
    full = files["requirements-export.txt"]["docling"]
    assert full == slim, "docling in requirements-export.txt must have the range of docling-slim"


def test_one_list_of_forbidden_packages():
    """Forbidden packages: scripts/one list in check_dependencies.py."""
    problems = [
        where(path, line)
        for path in app_files()
        if path.name != "check_dependencies.py"
        for line, text in strings(path)
        if text in ("torchvision", "triton", "nvidia-")
    ]
    problems += [
        f"{place}: {value}" for place, value in matches("setup.sh", r"torch\w*|triton|nvidia")
    ]
    report(problems, "scripts/check_dependencies.py")
    assert "python scripts/check_dependencies.py" in read("setup.sh")


def test_the_bundle_leaves_out_only_forbidden_packages():
    """Forbidden packages: the bundle `excludes` are in the list, except Tk."""
    (excludes,) = [
        ast.literal_eval(node.value)
        for node in ast.walk(ast.parse(read(BUNDLE_SPEC)))
        if isinstance(node, ast.keyword) and node.arg == "excludes"
    ]
    others = [name for name in excludes if name not in ("tkinter", "FixTk")]
    unknown = [name for name in others if not is_forbidden(name)]
    report([f"{BUNDLE_SPEC}: {name}" for name in unknown], "scripts/check_dependencies.py")
    assert is_forbidden("torch") and "torch" in excludes


# --- proof that the guards see a second copy ---


def test_the_guards_find_an_old_copy():
    """The helpers of this file report the copies that were here before."""
    assert typed_versions(RPM_SCRIPT, 'VERSION="${1:-0.1.0}"')
    assert not typed_versions(WORKFLOW, '"9999.0.0-candidate.1"')
    assert matches(INSTALLER, FORMAL, "El szeretné távolítani")
    assert not matches(INSTALLER, FORMAL, "Szeretnéd eltávolítani?")
    assert python_versions("x.py", ast.parse(f'V = "v{VERSION}"'))
    assert not python_versions("x.py", ast.parse(f'V = "{VERSION}.7"'))
    for copy in (
        'F = getattr(sys, "frozen", False)',
        'if sys.platform.startswith("win"): pass',
        "from sys import platform",
        "P = Path(sys.executable)",
        'W = os.name == "nt"',
    ):
        assert system_reads("main.py", copy), copy
    spec = read(BUNDLE_SPEC)
    for line in ('("../models_manifest.json", "."),', '("../assets", "assets"),'):
        assert line in spec and missing_data_files(spec.replace(line, ""))
    assert differences(DESKTOP, r"^Icon=(.*)$", APP_ID, "Icon=old-name")
    assert differences(DESKTOP, r"^Icon=(.*)$", APP_ID, "")
    base = pins("requirements.txt", "transformers>=4.40,<5")
    again = pins("requirements-export.txt", "transformers>=4.40,<5 # again")
    assert repeated_pins({"requirements.txt": base, "requirements-export.txt": again})
