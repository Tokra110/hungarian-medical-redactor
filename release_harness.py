"""End-to-end verification used by installed release candidates.

This module is imported by the frozen executable only when
``--release-verify`` is requested. It deliberately exercises the same model
downloader, PDF pipeline, output writer, and GUI entry point used by users.
"""

from __future__ import annotations

import faulthandler
import json
from pathlib import Path
from typing import Sequence


# A check that hangs ends after this time and writes where it stood.
HANG_SECONDS = 20 * 60
HANG_FILE = "hang.txt"

_NAME = "Teszt Elek"
_EMAIL = "teszt.elek@example.com"
_PHONE = "+36 30 123 4567"
_TAJ = "123 456 788"
_RAW_FIXTURE_PII = (_NAME, _EMAIL, _PHONE, _TAJ)

SAMPLE_LINES = (
    f"Beteg neve: {_NAME}",
    f"TAJ szam: {_TAJ}",
    f"Email: {_EMAIL}",
    f"Telefon: {_PHONE}",
)
SAMPLE_ROWS = (
    ("Vizsgalat", "Eredmeny", "Egyseg", "Referencia"),
    ("GGT", "45", "U/l", "0-55"),
    ("Na+", "141", "mmol/l", "136-146"),
)


def build_sample_pdf(
    path: Path, lines: Sequence[str], rows: Sequence[Sequence[str]] = ()
) -> Path:
    """Write a PDF with real text: one paragraph for each line, then a table."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    style = getSampleStyleSheet()["Normal"]
    story = [Paragraph(line, style) for line in lines]
    if rows:
        table = Table(rows)
        table.setStyle(
            TableStyle(
                [
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                ]
            )
        )
        story += [Spacer(1, 12), table]
    SimpleDocTemplate(str(path), pagesize=A4).build(story)
    return path


def create_test_pdfs(input_dir: Path) -> list[Path]:
    """Create one vector table PDF and one image-only OCR PDF."""
    from PIL import Image, ImageDraw, ImageFont
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import Image as ReportLabImage, SimpleDocTemplate

    input_dir.mkdir(parents=True, exist_ok=False)
    vector_pdf = build_sample_pdf(
        input_dir / f"Árvíztűrő - {_NAME} - Lelet.pdf", SAMPLE_LINES, SAMPLE_ROWS
    )

    scan_image = input_dir / "release-scan.png"
    image = Image.new("RGB", (1654, 2339), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=38)
    for index, line in enumerate(SAMPLE_LINES):
        draw.text((120, 180 + index * 80), line, fill="black", font=font)
    image.save(scan_image)

    scanned_pdf = input_dir / f"Árvíztűrő - {_NAME} - Scanned.pdf"
    scanned_doc = SimpleDocTemplate(str(scanned_pdf), pagesize=A4)
    scanned_doc.build([ReportLabImage(str(scan_image), width=430, height=608)])
    scan_image.unlink()

    return [vector_pdf, scanned_pdf]


def validate_outputs(output_dir: Path, expected_count: int) -> list[Path]:
    """Validate successful conversion, redaction, filenames, and table output."""
    from redactor import PLACEHOLDER_RE

    outputs = sorted(output_dir.glob("*.md"))
    assert len(outputs) == expected_count, (
        f"expected {expected_count} Markdown outputs, found {len(outputs)}"
    )
    assert all(path.stat().st_size > 0 for path in outputs), "an output file is empty"
    assert all(_NAME not in path.name for path in outputs), (
        "an output filename still contains fixture PII"
    )

    contents = {
        path: path.read_text(encoding="utf-8")
        for path in outputs
    }
    for path, text in contents.items():
        assert PLACEHOLDER_RE.search(text), (
            f"{path.name} contains no redaction placeholder"
        )
        for raw_value in _RAW_FIXTURE_PII:
            assert raw_value.lower() not in text.lower(), (
                f"{path.name} contains raw fixture PII: {raw_value}"
            )

    vector_output = next(
        (path for path in outputs if "Lelet" in path.name),
        None,
    )
    assert vector_output is not None, "vector PDF output is missing"
    vector_text = contents[vector_output]
    assert "GGT" in vector_text and "Na+" in vector_text and "|" in vector_text, (
        "vector PDF table content was not preserved"
    )
    return outputs


def download_and_verify_models() -> None:
    """Download through the shipped manifest and verify every installed file."""
    from medical_redactor_onnx.download import (
        download_model,
        file_sha256,
        load_model_specs,
        missing_files,
    )
    from medical_redactor_onnx.paths import get_model_dir

    for spec in load_model_specs():
        download_model(spec)
        missing = missing_files(spec)
        assert not missing, f"downloaded model files are absent or have the wrong size: {missing}"
        # Read every byte again: the proof does not trust the check of the download.
        for file_spec in spec.files:
            path = get_model_dir() / spec.name / file_spec.name
            assert file_sha256(path) == file_spec.sha256, (
                f"downloaded model file has the wrong SHA-256: {path}"
            )
        print(f"release verification: {spec.name} download and hashes OK")


def _run_gui_smoke() -> None:
    from PySide6.QtCore import QTimer

    from gui.app import create_app
    from gui.main_window import MainWindow

    app = create_app([])
    window = MainWindow()
    observed_visibility: list[bool] = []

    def finish() -> None:
        observed_visibility.append(window.isVisible())
        window.close()
        app.quit()

    window.show()
    QTimer.singleShot(1500, finish)
    exit_code = app.exec()
    assert exit_code == 0, f"GUI event loop exited with code {exit_code}"
    assert observed_visibility == [True], "main window did not become visible"
    print("release verification: GUI window OK")


def run_release_verification(work_dir: Path) -> int:
    """Run the full installed-application verification."""
    work_dir = Path(work_dir).resolve()
    work_dir.mkdir(parents=True, exist_ok=False)
    with open(work_dir / HANG_FILE, "w", encoding="utf-8") as hang_file:
        faulthandler.dump_traceback_later(HANG_SECONDS, exit=True, file=hang_file)
        try:
            return _verify(work_dir)
        finally:
            faulthandler.cancel_dump_traceback_later()


def _verify(work_dir: Path) -> int:
    from redactor import process_pdfs

    input_dir = work_dir / "input"
    output_dir = work_dir / "output"

    download_and_verify_models()
    pdfs = create_test_pdfs(input_dir)
    process_pdfs([str(path) for path in pdfs], str(output_dir))
    outputs = validate_outputs(output_dir, expected_count=len(pdfs))
    print(f"release verification: processed {len(outputs)} PDFs successfully")

    _run_gui_smoke()
    marker = work_dir / "release-verification.json"
    marker.write_text(
        json.dumps(
            {
                "status": "passed",
                "inputs": [path.name for path in pdfs],
                "outputs": [path.name for path in outputs],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"release verification: complete marker written to {marker}")
    return 0
