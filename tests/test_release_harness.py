import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_create_test_pdfs_builds_vector_table_and_image_only_scan(tmp_path):
    import pypdfium2 as pdfium

    from release_harness import create_test_pdfs

    pdfs = create_test_pdfs(tmp_path / "input")

    assert len(pdfs) == 2
    assert all(path.is_file() and path.read_bytes().startswith(b"%PDF") for path in pdfs)
    assert any("Árvíztűrő" in path.name and "Lelet" in path.name for path in pdfs)
    assert any("Árvíztűrő" in path.name and "Scanned" in path.name for path in pdfs)

    vector = next(path for path in pdfs if "Lelet" in path.name)
    scanned = next(path for path in pdfs if "Scanned" in path.name)
    vector_doc = pdfium.PdfDocument(vector)
    scanned_doc = pdfium.PdfDocument(scanned)
    try:
        vector_text = vector_doc[0].get_textpage().get_text_range()
        scanned_text = scanned_doc[0].get_textpage().get_text_range()
    finally:
        vector_doc.close()
        scanned_doc.close()

    assert "Teszt Elek" in vector_text
    assert "GGT" in vector_text
    assert scanned_text.strip() == ""


def _write_valid_outputs(output_dir: Path) -> None:
    output_dir.mkdir()
    (output_dir / "Árvíztűrő - [REDACTED_NAME] - Lelet.md").write_text(
        "Beteg neve: [REDACTED_NAME]\n"
        "TAJ: [REDACTED_TAJ]\n"
        "Email: [REDACTED_EMAIL]\n"
        "Telefon: [REDACTED_PHONE]\n"
        "| Vizsgalat | Eredmeny |\n"
        "| --- | --- |\n"
        "| GGT | 45 |\n"
        "| Na+ | 141 |\n",
        encoding="utf-8",
    )
    (output_dir / "Árvíztűrő - [REDACTED_NAME] - Scanned.md").write_text(
        "Beteg neve: [REDACTED_NAME]\n"
        "Email: [REDACTED_EMAIL]\n"
        "Telefon: [REDACTED_PHONE]\n",
        encoding="utf-8",
    )


def test_validate_outputs_accepts_redacted_vector_and_scanned_results(tmp_path):
    from release_harness import validate_outputs

    output_dir = tmp_path / "output"
    _write_valid_outputs(output_dir)

    outputs = validate_outputs(output_dir, expected_count=2)

    assert len(outputs) == 2


@pytest.mark.parametrize(
    "raw_value",
    [
        "Teszt Elek",
        "teszt.elek@example.com",
        "+36 30 123 4567",
        "123 456 788",
    ],
)
def test_validate_outputs_rejects_raw_pii(tmp_path, raw_value):
    from release_harness import validate_outputs

    output_dir = tmp_path / "output"
    _write_valid_outputs(output_dir)
    scanned = next(output_dir.glob("*Scanned.md"))
    scanned.write_text(scanned.read_text(encoding="utf-8") + raw_value, encoding="utf-8")

    with pytest.raises(AssertionError, match="raw fixture PII"):
        validate_outputs(output_dir, expected_count=2)


def test_model_check_finds_a_wrong_hash_behind_a_right_size(tmp_path, monkeypatch):
    from medical_redactor_onnx import download
    from release_harness import download_and_verify_models

    monkeypatch.setenv("MEDICAL_REDACTOR_MODEL_DIR", str(tmp_path))
    spec = download.ModelSpec(
        "test-model", "http://127.0.0.1:9", (download.FileSpec("weights.bin", 7, "0" * 64),)
    )
    monkeypatch.setattr(download, "load_model_specs", lambda: [spec])
    (tmp_path / "test-model").mkdir()
    (tmp_path / "test-model" / "weights.bin").write_bytes(b"damaged")

    with pytest.raises(AssertionError, match="wrong SHA-256"):
        download_and_verify_models()


def _run_python(tmp_path, *arguments):
    # Its own log and settings folder, so the test leaves nothing behind.
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "XDG_STATE_HOME": str(tmp_path / "state")}
    return subprocess.run(
        [sys.executable, "-B", *arguments], cwd=ROOT, env=env, capture_output=True, text=True, timeout=50
    )


def test_a_failed_release_check_ends_with_an_error_code(tmp_path):
    # An error that leaves main.py opens a box on Windows and waits for a click.
    done = _run_python(tmp_path, "main.py", "--release-verify", str(tmp_path))

    assert done.returncode == 1
    assert "FileExistsError" in done.stderr
    entry = (ROOT / "main.py").read_text(encoding="utf-8")
    assert "raise" not in entry.split('if "--release-verify" in sys.argv:')[1].split("sys.exit(run())")[0].replace(
        'Not "raise"', ""
    )


def test_a_release_check_that_hangs_ends_and_says_where(tmp_path):
    work = tmp_path / "work"
    done = _run_python(
        tmp_path,
        "-c",
        "import time, release_harness as r\n"
        "r.HANG_SECONDS = 1\n"
        "r._verify = lambda work_dir: time.sleep(40)\n"
        f"r.run_release_verification({str(work)!r})",
    )

    from release_harness import HANG_FILE

    assert done.returncode == 1
    assert "run_release_verification" in (work / HANG_FILE).read_text(encoding="utf-8")
    script = (ROOT / "scripts" / "verify_windows_installer.ps1").read_text(encoding="utf-8")
    assert HANG_FILE in script
