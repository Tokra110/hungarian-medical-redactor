"""Guards: the model files, the check that they are complete, and their download."""

import ast
import dataclasses
import json
import re

import pytest

from app_info import REPOSITORY
from conftest import install_fake_models
from gui.i18n import LANGUAGES, text_in
from medical_redactor_onnx.download import (
    MANIFEST_PATH,
    FileSpec,
    ModelSpec,
    load_model_specs,
    missing_files,
)
from medical_redactor_onnx.paths import (
    HUBERT_NER,
    MODEL_FILES,
    TABLEFORMER,
    hubert_ner_dir,
    tableformer_dir,
)
from one_source import ROOT, app_files, read, report, strings, tree, where

PATHS = ROOT / "medical_redactor_onnx" / "paths.py"
DOWNLOAD = "medical_redactor_onnx/download.py"
FILE_NAMES = {name for files in MODEL_FILES.values() for name in files}


def _nodes_with_function(path):
    """(node, name of the innermost function around it) for every node of a file."""
    stack = [(tree(path), "")]
    while stack:
        node, function = stack.pop()
        yield node, function
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            function = node.name
        stack.extend((child, function) for child in ast.iter_child_nodes(node))


def _name_of(node) -> str:
    """The last part of a name: `request.urlopen` and `urlopen` both give "urlopen"."""
    return getattr(node, "attr", None) or getattr(node, "id", None) or ""


# Names


def test_model_folder_names_are_typed_only_in_paths():
    """C2: one source for the names of the models."""
    text_keys = {f"model_{name}" for name in MODEL_FILES}
    report(
        [
            f"{where(path, line)}: {text!r}"
            for path in app_files()
            if path != PATHS
            for line, text in strings(path)
            if text not in text_keys and any(name in text for name in MODEL_FILES)
        ],
        "HUBERT_NER, TABLEFORMER or hubert_ner_dir(), tableformer_dir() of "
        "medical_redactor_onnx/paths.py",
    )


def test_no_second_list_of_model_files():
    """C2: a reader may open one file by its name, but only paths.py lists them."""
    problems = []
    for path in app_files():
        if path == PATHS:
            continue
        for node in ast.walk(tree(path)):
            if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
                items = node.elts
            elif isinstance(node, ast.Dict):
                items = [*node.keys, *node.values]
            else:
                continue
            names = {item.value for item in items if isinstance(item, ast.Constant)} & FILE_NAMES
            if len(names) > 1:
                problems.append(f"{where(path, node.lineno)}: list of {sorted(names)}")
    report(problems, "MODEL_FILES of medical_redactor_onnx/paths.py")


def test_every_weights_file_in_the_code_is_a_known_model_file():
    """C2: a renamed file must change in paths.py too."""
    report(
        [
            f"{where(path, line)}: {text!r}"
            for path in app_files()
            for line, text in strings(path)
            if re.fullmatch(r"\w+\.onnx(\.data)?", text) and text not in FILE_NAMES
        ],
        "a name from MODEL_FILES of medical_redactor_onnx/paths.py",
    )


def test_manifest_lists_exactly_the_model_files():
    """C2: the download list and the files that the app needs, in both directions."""
    assert {spec.name: {f.name for f in spec.files} for spec in load_model_specs()} == {
        name: set(files) for name, files in MODEL_FILES.items()
    }, "Write models_manifest.json with scripts/make_models_manifest.py from MODEL_FILES"


def test_manifest_has_no_field_that_the_loader_does_not_read():
    """D1, D2: every field of the manifest is a field of ModelSpec or FileSpec."""

    def fields(cls) -> set[str]:
        return {field.name for field in dataclasses.fields(cls)}

    manifest = json.loads(MANIFEST_PATH.read_text())
    assert set(manifest) == {"models"}
    for model in manifest["models"]:
        assert set(model) == fields(ModelSpec), model["name"]
        for file in model["files"]:
            assert set(file) == fields(FileSpec), file["name"]


def test_every_model_has_a_name_for_the_user():
    """C2, W3: the window takes the name of a model from gui/i18n.py."""
    for name in MODEL_FILES:
        for lang in LANGUAGES:
            assert text_in(lang, f"model_{name}") != f"model_{name}", f"add model_{name}"


# Complete or not


@pytest.mark.parametrize("fault", ["wrong size", "empty", "absent"])
@pytest.mark.parametrize(
    "name, folder", [(HUBERT_NER, hubert_ner_dir), (TABLEFORMER, tableformer_dir)]
)
def test_window_loader_and_download_agree_on_a_bad_file(
    tmp_path, monkeypatch, fault, name, folder
):
    """C2: one answer to "is this model installed"."""
    from gui.models_dialog import all_models_ready, model_statuses
    from medical_redactor_onnx import download

    monkeypatch.setenv("MEDICAL_REDACTOR_MODEL_DIR", str(tmp_path))
    install_fake_models(tmp_path)
    assert all_models_ready()

    bad = MODEL_FILES[name][-1]
    path = tmp_path / name / bad
    if fault == "absent":
        path.unlink()
    else:
        path.write_bytes(b"old" if fault == "wrong size" else b"")

    assert {s.name: s.missing for s in model_statuses() if not s.ready} == {name: [bad]}
    with pytest.raises(FileNotFoundError, match=re.escape(bad)):
        folder(require=True)

    fetched = []

    def fake_download(_url, file, target, done, *_rest):
        fetched.append(file.name)
        with open(target, "wb") as out:
            out.truncate(file.bytes)
        return done + file.bytes

    monkeypatch.setattr(download, "_download_file", fake_download)
    spec = next(s for s in load_model_specs() if s.name == name)
    download.download_model(spec)
    assert fetched == [bad]
    assert missing_files(spec) == []
    assert folder(require=True) == tmp_path / name


def test_one_function_compares_file_sizes():
    """C2: a size is compared only in missing_files."""
    problems = []
    for path in app_files():
        for node, function in _nodes_with_function(path):
            if not isinstance(node, ast.Compare):
                continue
            if not any(isinstance(op, (ast.Eq, ast.NotEq)) for op in node.ops):
                continue
            if not any(_name_of(part) in {"st_size", "getsize"} for part in ast.walk(node)):
                continue
            if (path, function) != (ROOT / DOWNLOAD, "missing_files"):
                problems.append(f"{where(path, node.lineno)}: compares the size of a file")
    report(problems, f"missing_files(spec) of {DOWNLOAD}")


def _megabyte_problems(path, module) -> list[str]:
    problems = []
    inside = {
        id(node)
        for function in ast.walk(module)
        if isinstance(function, ast.FunctionDef) and function.name == "_megabytes"
        for node in ast.walk(function)
    }
    for node in ast.walk(module):
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Div, ast.FloorDiv)):
            # 1024 * 1024 and 1 << 20 have no single number, so look at the text.
            divisor = ast.unparse(node.right).strip("()").replace(" ", "")
            megabyte = {
                "1000000", "1000000.0", "1048576", "1024*1024", "1000*1000",
                "1<<20", "10**6", "2**20", "1024**2", "1000**2",
            }  # fmt: skip
            if divisor in megabyte and id(node) not in inside:
                problems.append(f"{where(path, node.lineno)}: divides by {divisor}")
    return problems


def test_one_function_turns_bytes_into_megabytes():
    """N7, N9: the label and the bar round a size in the same way."""
    report(
        [
            hit
            for path in app_files()
            if path.parent == ROOT / "gui"  # an export script prints a size of its own
            for hit in _megabyte_problems(path, tree(path))
        ],
        "_megabytes() of gui/models_dialog.py",
    )
    for copy in ("done_bytes // 1_000_000", "size / (1024 * 1024)", "size / 1e6"):
        assert _megabyte_problems(ROOT / "gui" / "copy.py", ast.parse(copy)), copy


def test_one_function_hashes_files():
    """C2: one sha256 helper for the download, the manifest script and the release check."""
    problems = []
    for path in app_files():
        for node, function in _nodes_with_function(path):
            used = _name_of(node) == "hashlib" or (
                isinstance(node, ast.ImportFrom) and node.module == "hashlib"
            )
            if used and (path, function) != (ROOT / DOWNLOAD, "file_sha256"):
                problems.append(f"{where(path, node.lineno)}: uses hashlib")
    report(problems, f"file_sha256(path) of {DOWNLOAD}")


# Download


def test_one_download_with_a_time_limit():
    """S5: one place opens a connection, and it does not wait for ever."""
    problems, found = [], 0
    for path in app_files():
        for node in ast.walk(tree(path)):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                modules = [getattr(node, "module", None) or "", *(a.name for a in node.names)]
                if {m.split(".")[0] for m in modules} & {"requests", "httpx", "urllib3", "aiohttp"}:
                    problems.append(f"{where(path, node.lineno)}: second way to download")
            if not isinstance(node, ast.Call):
                continue
            if _name_of(node.func) not in {"urlopen", "urlretrieve"}:
                continue
            found += 1
            if path != ROOT / DOWNLOAD:
                problems.append(f"{where(path, node.lineno)}: second download")
            elif "timeout" not in {keyword.arg for keyword in node.keywords}:
                problems.append(f"{where(path, node.lineno)}: no timeout")
    report(problems, f"download_model of {DOWNLOAD}")
    assert found == 1


def _repository_problems(place: str, text: str) -> list[str]:
    """Addresses of a repository with our owner or our program name, but not REPOSITORY."""
    owner, name = REPOSITORY.split("/")
    problems = []
    for match in re.finditer(r"github\.com/(?:repos/)?([\w.-]+)/([\w.-]+)", text):
        ours = match[1] == owner or "medical-redactor" in match[2]
        if ours and (match[1], match[2].removesuffix(".git")) != (owner, name):
            problems.append(f"{place}: {match[0]}")
    return problems


def test_every_address_of_our_repository_is_the_same():
    """S8: documents and manifest name app_info.REPOSITORY; code never types it."""
    problems = []
    for name in ("README.md", "manual.md", "models_manifest.json"):
        for number, line in enumerate(read(name).splitlines(), 1):
            problems += _repository_problems(f"{name}:{number}", line)
    for path in app_files():
        if path == ROOT / "app_info.py":
            continue
        for line, text in strings(path):
            if REPOSITORY in text or _repository_problems("", text):
                problems.append(f"{where(path, line)}: {text!r}")
    report(problems, "app_info.REPOSITORY")


def _manifest_tag() -> str:
    prefix = f"https://github.com/{REPOSITORY}/releases/download/"
    urls = {spec.base_url for spec in load_model_specs()}
    assert len(urls) == 1, f"the models come from different releases: {urls}"
    [url] = urls
    assert url.startswith(prefix), f"{url} is not a release of app_info.REPOSITORY"
    return url.removeprefix(prefix)


def test_documents_name_the_model_release_of_the_manifest():
    """S8: README.md and manual.md give the tag that the app downloads from."""
    tag = _manifest_tag()
    assert re.fullmatch(r"models-v\d+", tag)
    problems = []
    for name in ("README.md", "manual.md"):
        text = read(name)
        assert tag in text, f"{name} does not name {tag}"
        for number, line in enumerate(text.splitlines(), 1):
            if "new release tag" in line:  # the rule about the next tag, with an example
                continue
            problems += [
                f"{name}:{number}: {found}"
                for found in re.findall(r"models-v\d+", line)
                if found != tag
            ]
    report(problems, f"the tag in models_manifest.json, {tag}")


def test_readme_gives_the_download_size_that_the_window_shows():
    """N7, N9: the size in README.md is the sum of the sizes in the models window."""
    from gui.models_dialog import model_statuses

    total = sum(status.size_mb for status in model_statuses())
    sizes = re.findall(r"(?:kb\.|about) (\d+) MB", read("README.md"))
    assert sizes and set(sizes) == {str(total)}, f"README.md: {sizes}, manifest: {total} MB"


# Sample files


def test_one_builder_for_sample_pdfs():
    """D11, T1: the tests and the release check use the same maker of sample PDFs."""
    files = [*app_files(), *sorted((ROOT / "tests").glob("*.py"))]
    report(
        [
            f"{where(path, node.lineno)}: builds a sample PDF"
            for path in files
            if path != ROOT / "release_harness.py"
            for node in ast.walk(tree(path))
            if isinstance(node, ast.Call) and _name_of(node.func) == "SimpleDocTemplate"
        ],
        "build_sample_pdf of release_harness.py",
    )
