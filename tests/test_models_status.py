from conftest import install_fake_models


def test_all_missing_in_empty_model_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("MEDICAL_REDACTOR_MODEL_DIR", str(tmp_path))
    from gui.models_dialog import all_models_ready, model_statuses

    statuses = model_statuses()
    assert [s.name for s in statuses] == ["hubert-ner-onnx", "tableformer-onnx"]
    assert all(not s.ready and s.missing for s in statuses)
    assert not all_models_ready()


def test_ready_when_required_files_exist(tmp_path, monkeypatch):
    monkeypatch.setenv("MEDICAL_REDACTOR_MODEL_DIR", str(tmp_path))
    install_fake_models(tmp_path)

    from gui.models_dialog import all_models_ready, model_statuses

    assert all(s.ready for s in model_statuses())
    assert all_models_ready()


def _wait_until(qapp, condition):
    import time

    end = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < end, "timeout"
        qapp.processEvents()


def _dialog(monkeypatch, tmp_path, download):
    """The dialog with a fake download, and the warnings that it shows."""
    from gui import models_dialog

    monkeypatch.setenv("MEDICAL_REDACTOR_MODEL_DIR", str(tmp_path))
    monkeypatch.setattr(models_dialog, "download_model", download)
    warnings = []
    monkeypatch.setattr(
        models_dialog.parts, "warn", lambda _p, title, text: warnings.append((title, text))
    )
    return models_dialog.ModelsDialog(), warnings


def test_progress_ends_at_the_size_of_the_label(qapp, monkeypatch, tmp_path):
    from gui.i18n import t

    def download(spec, progress, should_cancel):
        progress(spec.total_bytes, spec.total_bytes)
        should_cancel.__self__.wait(10)  # stay until the test has looked

    dialog, _ = _dialog(monkeypatch, tmp_path, download)
    row = dialog._rows[0]
    row.button.click()
    _wait_until(qapp, lambda: row.progress_bar.value() > 0)

    assert row.progress_bar.value() == row.progress_bar.maximum()
    size = row.progress_bar.maximum()
    assert row.size_label.text() == t("size_mb", mb=size)
    # The numbers stand beside the bar, on the ground of the window.
    assert row.progress_label.text() == t("progress_mb", done=size, total=size)
    assert row.progress_label.isVisibleTo(dialog) and not row.progress_bar.isTextVisible()
    row.button.click()  # cancel
    _wait_until(qapp, lambda: dialog._worker is None)
    assert row.button.isEnabled()


def test_missing_source_is_a_warning_with_the_folder(qapp, monkeypatch, tmp_path):
    from dataclasses import replace

    from gui.i18n import t
    from medical_redactor_onnx.download import download_model

    def download(spec, **kwargs):
        download_model(replace(spec, base_url=None), **kwargs)

    dialog, warnings = _dialog(monkeypatch, tmp_path, download)
    row = dialog._rows[0]
    row.button.click()
    _wait_until(qapp, lambda: warnings)

    [(title, text)] = warnings
    assert title == t("dl_failed_title")
    assert t("err_no_source", model=row.status.name) in text
    assert str(tmp_path / row.status.name) in text


def test_close_during_download_returns_at_once_and_ignores_late_signals(
    qapp, monkeypatch, tmp_path
):
    import threading

    from gui.background import BackgroundTask
    from medical_redactor_onnx.download import DownloadError

    started, release = threading.Event(), threading.Event()

    def download(spec, progress, should_cancel):
        progress(5_000_000, spec.total_bytes)
        started.set()
        release.wait(10)
        assert should_cancel()
        raise DownloadError("err_checksum", file="model.onnx")

    dialog, warnings = _dialog(monkeypatch, tmp_path, download)
    row = dialog._rows[0]
    row.button.click()
    assert started.wait(10)
    task = dialog._worker

    dialog.reject()  # returns while the download still runs
    assert task.isRunning() and task.stopping
    qapp.processEvents()  # the progress signal was sent before the close
    assert row.progress_bar.value() == 0

    release.set()
    _wait_until(qapp, lambda: task not in BackgroundTask._running)
    assert warnings == []


def test_any_error_ends_the_download_with_a_warning(qapp, monkeypatch, tmp_path):
    def download(spec, progress, should_cancel):
        raise RuntimeError("invented failure")

    dialog, warnings = _dialog(monkeypatch, tmp_path, download)
    row = dialog._rows[0]
    row.button.click()
    _wait_until(qapp, lambda: warnings)

    assert "invented failure" in warnings[0][1]
    assert dialog._worker is None and row.button.isEnabled()
    assert not row.progress_bar.isVisibleTo(dialog)
