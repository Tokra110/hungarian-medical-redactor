import json

import pytest


def test_main_window_constructs_offscreen(qapp, tmp_path, monkeypatch):
    # Point at an empty model dir: the window must construct and show the
    # missing-models banner instead of crashing.
    monkeypatch.setenv("MEDICAL_REDACTOR_MODEL_DIR", str(tmp_path))
    from gui import settings

    config_path = tmp_path / "settings.json"
    config_path.write_text('{"language": "en"}')
    monkeypatch.setattr(settings, "CONFIG_PATH", config_path)
    from gui.main_window import MainWindow

    w = MainWindow()
    assert w.windowTitle() == "Medical document anonymizer"
    assert w.queue.rowCount() == 0
    assert w.missing_banner.isVisibleTo(w)
    assert w.model_chip.text() == "Download models"
    assert w.output_btn.text() == "Output: beside originals"


@pytest.mark.parametrize(
    ("language", "title"),
    [("hu", "Orvosi dokumentum anonimizáló"), ("en", "Medical document anonymizer")],
)
def test_window_starts_in_both_languages(qapp, tmp_path, monkeypatch, language, title):
    monkeypatch.setenv("MEDICAL_REDACTOR_MODEL_DIR", str(tmp_path))
    from gui import i18n, settings
    from gui.app import create_app

    config_path = tmp_path / "settings.json"
    config_path.write_text(json.dumps({"language": language}), encoding="utf-8")
    monkeypatch.setattr(settings, "CONFIG_PATH", config_path)
    monkeypatch.setattr(i18n, "_lang", i18n.get_language())  # put it back after the test
    from gui.main_window import MainWindow

    app = create_app([])
    window = MainWindow()
    window.show()
    app.processEvents()
    assert window.isVisible()
    assert window.windowTitle() == title
    window.close()


def test_main_module_has_qt_entry_point():
    import main

    assert callable(main.run)
    src = open(main.__file__, encoding="utf-8").read()
    assert "tkinter" not in src
    assert "gui.main_window" in src


def test_selftest_fails_without_the_manifest(monkeypatch):
    """It must not take a bundle without the manifest for one without models."""
    import main
    from medical_redactor_onnx import download

    def missing():
        raise FileNotFoundError("models_manifest.json")

    monkeypatch.setattr(download, "load_model_specs", missing)
    with pytest.raises(FileNotFoundError, match="models_manifest.json"):
        main.selftest()
