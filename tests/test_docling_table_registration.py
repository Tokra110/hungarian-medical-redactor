import sys

import numpy as np
import pytest
from PIL import Image, ImageDraw


def _make_table_image() -> np.ndarray:
    img = Image.new("RGB", (448, 448), "white")
    draw = ImageDraw.Draw(img)
    rows, cols = 5, 4
    x0, y0, x1, y1 = 20, 60, 428, 380
    row_h, col_w = (y1 - y0) / rows, (x1 - x0) / cols
    for r in range(rows + 1):
        draw.line([(x0, y0 + r * row_h), (x1, y0 + r * row_h)], fill="black", width=2)
    for c in range(cols + 1):
        draw.line([(x0 + c * col_w, y0), (x0 + c * col_w, y1)], fill="black", width=2)
    return np.asarray(img)


def test_register_onnx_tableformer_replaces_docling_default():
    from docling.datamodel.pipeline_options import TableStructureOptions
    from docling.models.factories import get_table_structure_factory

    from medical_redactor_onnx.docling_table_model import OnnxTableStructureModel
    from medical_redactor_onnx.register_docling import register_onnx_tableformer

    register_onnx_tableformer()

    factory = get_table_structure_factory()
    assert factory.classes[TableStructureOptions] is OnnxTableStructureModel
    assert not any(name.startswith("docling_ibm_models") for name in sys.modules)


def test_ort_tableformer_predictor_returns_docling_payload_shape():
    from medical_redactor_onnx.paths import tableformer_dir
    from medical_redactor_onnx.tableformer_predictor import OrtTFPredictor

    predictor = OrtTFPredictor(tableformer_dir(require=True))
    result = predictor.multi_table_predict(
        {
            "width": 448,
            "height": 448,
            "image": _make_table_image(),
            "tokens": [],
        },
        [[0, 0, 448, 448]],
        do_matching=False,
    )

    assert len(result) == 1
    table = result[0]
    assert set(table) == {"tf_responses", "predict_details"}
    assert table["predict_details"]["num_rows"] > 0
    assert table["predict_details"]["num_cols"] > 0
    assert table["predict_details"]["prediction"]["rs_seq"]
    assert table["tf_responses"]
    assert {"bbox", "row_span", "col_span", "start_row_offset_idx", "start_col_offset_idx"} <= set(
        table["tf_responses"][0]
    )


def test_ort_tableformer_clamps_bbox_sticking_past_page_edge():
    # Layout can emit a bbox with a slightly negative top; the unclamped
    # upstream slice would produce an empty crop and abort the page.
    from medical_redactor_onnx.paths import tableformer_dir
    from medical_redactor_onnx.tableformer_predictor import OrtTFPredictor

    predictor = OrtTFPredictor(tableformer_dir(require=True))
    result = predictor.multi_table_predict(
        {
            "width": 448,
            "height": 448,
            "image": _make_table_image(),
            "tokens": [],
        },
        [[2, -6, 448, 448]],
        do_matching=False,
    )

    assert len(result) == 1
    assert result[0]["tf_responses"]


def test_ort_tableformer_skips_fully_degenerate_bbox():
    from medical_redactor_onnx.paths import tableformer_dir
    from medical_redactor_onnx.tableformer_predictor import OrtTFPredictor

    predictor = OrtTFPredictor(tableformer_dir(require=True))
    result = predictor.multi_table_predict(
        {
            "width": 448,
            "height": 448,
            "image": _make_table_image(),
            "tokens": [],
        },
        [[0, -20, 448, -4]],
        do_matching=False,
    )

    assert len(result) == 1
    assert result[0]["tf_responses"] == []
    assert result[0]["predict_details"] == {}


def _draw_lab_table(rows: int, cols: int, span: tuple[int, int, int, int]) -> np.ndarray:
    """An invented lab table with one merged cell: (row, column, height, width)."""
    header = ["Vizsgalat", "Eredmeny", "Egyseg", "Referencia"]
    body = ["GGT", "45", "U/l", "0-55"]
    top, left, height, width = span
    img = Image.new("RGB", (cols * 130 + 20, rows * 28 + 20), "white")
    draw = ImageDraw.Draw(img)
    for r in range(rows):
        for c in range(cols):
            in_span = top <= r < top + height and left <= c < left + width
            if in_span and (r, c) != (top, left):
                continue
            h, w = (height, width) if in_span else (1, 1)
            x, y = 10 + c * 130, 10 + r * 28
            draw.rectangle([x, y, x + w * 130, y + h * 28], outline="black")
            text = "Lelet" if in_span else (header if r == 0 else body)[c]
            draw.text((x + 8 + (w - 1) * 55, y + 8 + (h - 1) * 14), text, fill="black")
    return np.asarray(img)


@pytest.mark.parametrize(
    ("rows", "span", "expected"),
    [
        # A merged header cell: "lcel" continues the cell to the right.
        (4, (0, 1, 1, 3), ["ched ched lcel lcel"] + ["fcel fcel fcel fcel"] * 3),
        # A cell over two rows and two columns. The model answers "xcel" below the
        # header here, and the original corrects it to "lcel" in every line.
        (
            6,
            (2, 1, 2, 2),
            [
                "ched ched ched ched",
                "fcel fcel fcel fcel",
                "fcel fcel lcel fcel",
                "fcel ecel lcel fcel",
                "fcel fcel fcel fcel",
                "fcel fcel fcel fcel",
            ],
        ),
    ],
    ids=["merged header", "merged block"],
)
def test_table_tags_stay_equal_to_the_original_decode_loop(rows, span, expected):
    # onnx-tableformer/test_parity.py needs torch, so the normal run checks this.
    from medical_redactor_onnx.paths import tableformer_dir
    from medical_redactor_onnx.tableformer_predictor import OrtTFPredictor

    try:
        model_dir = tableformer_dir(require=True)
    except FileNotFoundError:
        pytest.skip("the table model files are not here")
    predictor = OrtTFPredictor(model_dir)

    image = predictor._prepare_image(_draw_lab_table(rows, 4, span))
    tags, classes, boxes = predictor.model.predict(image)

    names = predictor._get_html_tags(tags)
    assert " ".join(names) == " ".join(f"{line} nl" for line in expected)
    # A merged row of cells has one box, so "lcel" and "nl" have none.
    cells = sum(name not in ("lcel", "nl") for name in names)
    assert len(classes) == len(boxes) == cells


def test_redactor_build_docling_converter_registers_table_model():
    from docling.datamodel.pipeline_options import TableStructureOptions
    from docling.models.factories import get_table_structure_factory

    from medical_redactor_onnx.docling_table_model import OnnxTableStructureModel
    from redactor import build_docling_converter

    build_docling_converter()

    assert get_table_structure_factory().classes[TableStructureOptions] is OnnxTableStructureModel


def test_redactor_build_docling_converter_uses_onnx_layout_options():
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import LayoutObjectDetectionOptions, RapidOcrOptions
    from redactor import build_docling_converter

    converter = build_docling_converter()
    options = converter.format_to_options[InputFormat.PDF].pipeline_options

    assert isinstance(options.layout_options, LayoutObjectDetectionOptions)
    assert isinstance(options.ocr_options, RapidOcrOptions)
    assert options.ocr_options.backend == "onnxruntime"


def test_windows_converter_uses_pdfium_backend(monkeypatch):
    from docling.backend.pypdfium2_backend import PyPdfiumDocumentBackend
    from docling.datamodel.base_models import InputFormat

    import redactor

    monkeypatch.setattr(redactor, "_is_windows", lambda: True)
    converter = redactor.build_docling_converter()

    assert (
        converter.format_to_options[InputFormat.PDF].backend
        is PyPdfiumDocumentBackend
    )


def test_windows_converter_preflights_layout_model_cache(monkeypatch):
    from pathlib import Path

    from huggingface_hub import constants
    from huggingface_hub.file_download import repo_folder_name

    import redactor

    checked = []
    monkeypatch.setattr(redactor, "_is_windows", lambda: True)
    monkeypatch.setattr(
        "huggingface_hub.file_download.are_symlinks_supported",
        lambda cache_dir: checked.append(Path(cache_dir)) or False,
    )

    redactor.build_docling_converter()

    assert checked == [
        Path(constants.HF_HUB_CACHE)
        / repo_folder_name(
            repo_id="docling-project/docling-layout-heron-onnx",
            repo_type="model",
        )
    ]


def test_onnx_docling_converter_extracts_markdown_table(generated_medical_pdf):
    from redactor import build_docling_converter, convert_pdf

    markdown = convert_pdf(str(generated_medical_pdf), build_docling_converter())

    assert "GGT" in markdown
    assert "Na+" in markdown
    assert "|" in markdown


def test_windows_stream_path_converts_unicode_pdf(
    generated_medical_pdf, tmp_path, monkeypatch
):
    import shutil

    import redactor

    unicode_pdf = tmp_path / "Kovács-Szűcs Ádám lelet.pdf"
    shutil.copyfile(generated_medical_pdf, unicode_pdf)
    monkeypatch.setattr(redactor, "_is_windows", lambda: True)

    markdown = redactor.convert_pdf(
        str(unicode_pdf), redactor.build_docling_converter()
    )

    assert "GGT" in markdown
    assert "Na+" in markdown
    assert "|" in markdown


def test_failed_table_step_is_reported_as_partial(tmp_path, monkeypatch):
    # The real pipeline, with the table step failing on page 2 of an invented PDF.
    # Docling then drops the whole page and returns the rest with no exception.
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    import redactor
    from medical_redactor_onnx.docling_table_model import OnnxTableStructureModel

    pdf = tmp_path / "ket-oldal.pdf"
    pdf_canvas = canvas.Canvas(str(pdf), pagesize=A4)
    pdf_canvas.drawString(60, 760, "Elso oldal szovege.")
    pdf_canvas.showPage()
    pdf_canvas.drawString(60, 760, "Masodik oldal szovege.")
    pdf_canvas.showPage()
    pdf_canvas.save()

    real_predict_tables = OnnxTableStructureModel.predict_tables

    def fail_on_page_two(self, conv_res, pages):
        if any(page.page_no == 2 for page in pages):
            raise RuntimeError("invented table failure")
        return real_predict_tables(self, conv_res, pages)

    monkeypatch.setattr(OnnxTableStructureModel, "predict_tables", fail_on_page_two)
    converter = redactor.build_docling_converter()

    markdown, problems = redactor.convert_pdf_detailed(str(pdf), converter)

    assert "Elso oldal" in markdown
    assert "Masodik oldal" not in markdown
    assert problems == ["Page 2: invented table failure"]
    with pytest.raises(redactor.PartialConversionError, match="Page 2"):
        redactor.convert_pdf(str(pdf), converter)


def test_failed_table_page_loses_only_that_page(tmp_path, monkeypatch):
    # Docling drops every page in a failed table batch. Its default batch of 4
    # lost pages 2 to 5 of this invented PDF for one failure on page 2.
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    import redactor
    from medical_redactor_onnx.docling_table_model import OnnxTableStructureModel

    pdf = tmp_path / "hat-oldal.pdf"
    pdf_canvas = canvas.Canvas(str(pdf), pagesize=A4)
    for page in range(1, 7):
        pdf_canvas.drawString(60, 760, f"Oldal {page} szovege.")
        pdf_canvas.showPage()
    pdf_canvas.save()

    real_predict_tables = OnnxTableStructureModel.predict_tables

    def fail_on_page_two(self, conv_res, pages):
        if any(page.page_no == 2 for page in pages):
            raise RuntimeError("invented table failure")
        return real_predict_tables(self, conv_res, pages)

    monkeypatch.setattr(OnnxTableStructureModel, "predict_tables", fail_on_page_two)
    converter = redactor.build_docling_converter()

    markdown, problems = redactor.convert_pdf_detailed(str(pdf), converter)

    kept = [page for page in range(1, 7) if f"Oldal {page} " in markdown]
    assert kept == [1, 3, 4, 5, 6]
    assert problems == ["Page 2: invented table failure"]
