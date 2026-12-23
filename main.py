import os
import sys
import logging
import traceback
from pathlib import Path

# Route file dialogs through the XDG desktop portal so the desktop's own
# file picker (Dolphin on KDE, Nautilus on GNOME, ...) is used instead of
# Qt's built-in dialog. PySide6 bundles its own Qt, so distro theme plugins
# like plasma-integration can't load into it; the portal is the
# desktop-agnostic path. Qt falls back to its own dialog if no portal runs.
if sys.platform.startswith("linux"):
    os.environ.setdefault("QT_QPA_PLATFORMTHEME", "xdgdesktopportal")

from app_info import is_windows
from diagnostics import configure_file_logging

configure_file_logging()

from gui.app import create_app
from gui.background import BackgroundTask, quit_now
from gui.main_window import MainWindow


def run() -> int:
    app = create_app(sys.argv)
    window = MainWindow()
    window.show()
    exit_code = app.exec()
    # A task that still runs when Python ends would crash the program.
    if not BackgroundTask.stop_and_wait_for_all():
        quit_now(exit_code)
    return exit_code


def selftest() -> int:
    """Headless check that a frozen bundle has everything wired: heavy
    imports resolve, the platform PDF backend initializes, the converter
    builds, and (if model artifacts are installed) the ONNX NER pipeline
    runs. No GUI, no display needed."""
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PictureDescriptionVlmEngineOptions
    from docling.models.factories import get_picture_description_factory
    from medical_redactor_onnx import paths
    from medical_redactor_onnx.download import load_model_specs
    from redactor import build_docling_converter

    # Below, a manifest that the bundle lacks would look like missing models.
    load_model_specs()
    print("selftest: model manifest OK")

    converter = build_docling_converter()
    picture_factory = get_picture_description_factory()
    if PictureDescriptionVlmEngineOptions not in picture_factory.classes:
        raise RuntimeError("docling built-in plugin registry is incomplete")
    print("selftest: docling plugin registry OK")

    pdf_backend = converter.format_to_options[InputFormat.PDF].backend
    if is_windows():
        from docling.backend.pypdfium2_backend import PyPdfiumDocumentBackend

        if pdf_backend is not PyPdfiumDocumentBackend:
            raise RuntimeError(f"unexpected Windows PDF backend: {pdf_backend}")
        print("selftest: Windows PDFium backend OK")
    else:
        from docling_parse.pdf_parser import DoclingPdfParser

        DoclingPdfParser()
        print("selftest: docling PDF parser resources OK")
    print("selftest: docling converter OK")
    try:
        model_dir = paths.hubert_ner_dir(require=True)
    except FileNotFoundError:
        print(f"selftest: NER models not installed at {paths.get_model_dir()} "
              "(expected for a lean bundle), NER check skipped")
        return 0
    from medical_redactor_onnx.ner_onnx import OnnxNerPipeline

    entities = OnnxNerPipeline(model_dir)("Teszt Béláné Budapesten él.")
    print(f"selftest: NER OK ({len(entities)} entities)")
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    if "--release-verify" in sys.argv:
        logger = logging.getLogger("release_verification")
        try:
            argument_index = sys.argv.index("--release-verify") + 1
            work_dir = Path(sys.argv[argument_index])
            from release_harness import run_release_verification

            sys.exit(run_release_verification(work_dir))
        except Exception:
            logger.exception("Installed release verification failed")
            traceback.print_exc()
            # Not "raise": the Windows build has no console, so it shows an error
            # box and waits for a click that never comes on a build server.
            sys.exit(1)
    sys.exit(run())
