from pathlib import Path

import pytest


@pytest.fixture
def generated_medical_pdf(tmp_path: Path) -> Path:
    from release_harness import SAMPLE_LINES, SAMPLE_ROWS, build_sample_pdf

    return build_sample_pdf(
        tmp_path / "medical-record.pdf",
        (
            "Magyar orvosi lelet",
            *SAMPLE_LINES,
            "Szuletesi datum: 1980. 01. 02.",
            "Vizsgalat datuma: 2026. 07. 05.",
        ),
        (*SAMPLE_ROWS, ("K+", "4.2", "mmol/l", "3.5-5.1")),
    )


@pytest.fixture(autouse=True)
def app_language():
    """A test that switches the language must not change the next test."""
    from gui import i18n

    before = i18n.get_language()
    yield
    i18n.set_language(before)


def install_fake_models(model_dir: Path) -> None:
    """Make every model file with its right size. Sparse, so it uses no disk space."""
    from medical_redactor_onnx.download import load_model_specs

    for spec in load_model_specs():
        folder = model_dir / spec.name
        folder.mkdir(parents=True)
        for file in spec.files:
            with open(folder / file.name, "wb") as out:
                out.truncate(file.bytes)


class FakeDoc:
    def __init__(self, markdown: str):
        self._markdown = markdown

    def export_to_markdown(self) -> str:
        return self._markdown


class FakeConversion:
    def __init__(self, markdown: str, status=None, errors=()):
        from docling.datamodel.base_models import ConversionStatus

        self.document = FakeDoc(markdown)
        self.status = status or ConversionStatus.SUCCESS
        self.errors = list(errors)


class FakeConverter:
    def __init__(self, markdown: str):
        self._markdown = markdown

    def convert(self, _pdf_path: str) -> FakeConversion:
        return FakeConversion(self._markdown)


class EmptyNerPipeline:
    def count_tokens(self, text: str) -> int:
        return min(len(text), 32)

    def __call__(self, _text: str) -> list[dict]:
        return []


@pytest.fixture(scope="session")
def qapp():
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app
