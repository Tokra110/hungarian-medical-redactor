"""Tests for the manifest-driven model downloader (no Qt involved)."""

import hashlib
import http.server
import threading

import pytest

from medical_redactor_onnx.download import (
    DownloadCancelled,
    DownloadError,
    FileSpec,
    ModelSpec,
    download_model,
)


@pytest.fixture
def served_dir(tmp_path):
    """Serve tmp_path/source over local HTTP; yield (source_dir, base_url)."""
    source = tmp_path / "source" / "test-model"
    source.mkdir(parents=True)

    handler = lambda *args, **kwargs: http.server.SimpleHTTPRequestHandler(
        *args, directory=str(tmp_path / "source"), **kwargs
    )
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield source, f"http://127.0.0.1:{server.server_address[1]}/test-model"
    server.shutdown()


def _spec(source, base_url, files):
    file_specs = []
    for name in files:
        data = (source / name).read_bytes()
        file_specs.append(FileSpec(name=name, bytes=len(data), sha256=hashlib.sha256(data).hexdigest()))
    return ModelSpec(name="test-model", base_url=base_url, files=tuple(file_specs))


def test_downloads_verifies_and_installs(tmp_path, monkeypatch, served_dir):
    source, base_url = served_dir
    monkeypatch.setenv("MEDICAL_REDACTOR_MODEL_DIR", str(tmp_path / "models"))
    (source / "model.onnx").write_bytes(b"weights" * 1000)
    (source / "labels.json").write_bytes(b'{"0": "O"}')
    spec = _spec(source, base_url, ["model.onnx", "labels.json"])

    events = []
    download_model(spec, progress=lambda done, total: events.append((done, total)))

    target = tmp_path / "models" / "test-model"
    assert (target / "model.onnx").read_bytes() == b"weights" * 1000
    assert (target / "labels.json").exists()
    assert not list(target.glob("*.part"))
    assert events[-1] == (spec.total_bytes, spec.total_bytes)


def test_checksum_mismatch_discards_file(tmp_path, monkeypatch, served_dir):
    source, base_url = served_dir
    monkeypatch.setenv("MEDICAL_REDACTOR_MODEL_DIR", str(tmp_path / "models"))
    (source / "model.onnx").write_bytes(b"corrupted content")
    spec = ModelSpec(
        name="test-model",
        base_url=base_url,
        files=(FileSpec(name="model.onnx", bytes=17, sha256="0" * 64),),
    )

    with pytest.raises(DownloadError, match="is damaged and was removed: model.onnx"):
        download_model(spec)

    target = tmp_path / "models" / "test-model"
    assert not (target / "model.onnx").exists()
    assert not list(target.glob("*.part"))


def test_existing_complete_file_is_skipped(tmp_path, monkeypatch, served_dir):
    source, base_url = served_dir
    model_dir = tmp_path / "models" / "test-model"
    model_dir.mkdir(parents=True)
    monkeypatch.setenv("MEDICAL_REDACTOR_MODEL_DIR", str(tmp_path / "models"))
    (source / "model.onnx").write_bytes(b"payload")
    spec = _spec(source, base_url, ["model.onnx"])
    # Pre-place a file with the right size but different content: it must be
    # left alone (size check only — presence implies a prior verified install).
    (model_dir / "model.onnx").write_bytes(b"locally!"[:7])

    download_model(spec)
    assert (model_dir / "model.onnx").read_bytes() == b"locally"


def test_cancel_leaves_no_partial_file(tmp_path, monkeypatch, served_dir):
    source, base_url = served_dir
    monkeypatch.setenv("MEDICAL_REDACTOR_MODEL_DIR", str(tmp_path / "models"))
    (source / "model.onnx").write_bytes(b"x" * 4_000_000)
    spec = _spec(source, base_url, ["model.onnx"])

    with pytest.raises(DownloadCancelled):
        download_model(spec, should_cancel=lambda: True)

    target = tmp_path / "models" / "test-model"
    assert not (target / "model.onnx").exists()
    assert not list(target.glob("*.part"))


def test_no_base_url_raises(tmp_path, monkeypatch):
    monkeypatch.setenv("MEDICAL_REDACTOR_MODEL_DIR", str(tmp_path / "models"))
    spec = ModelSpec(
        name="test-model",
        base_url=None,
        files=(FileSpec(name="model.onnx", bytes=1, sha256="0" * 64),),
    )
    with pytest.raises(DownloadError, match="no download source"):
        download_model(spec)


def test_no_files_raises():
    spec = ModelSpec(name="test-model", base_url="http://127.0.0.1:9", files=())
    with pytest.raises(DownloadError, match="no file list"):
        download_model(spec)


def test_network_error_names_the_file_in_the_language_of_the_app(
    tmp_path, monkeypatch, served_dir
):
    source, base_url = served_dir
    monkeypatch.setenv("MEDICAL_REDACTOR_MODEL_DIR", str(tmp_path / "models"))
    monkeypatch.setattr("gui.i18n._lang", "hu")
    (source / "model.onnx").write_bytes(b"payload")
    spec = _spec(source, base_url, ["model.onnx"])
    (source / "model.onnx").unlink()

    with pytest.raises(DownloadError) as exc:
        download_model(spec)

    assert str(exc.value).startswith("Could not download model.onnx.")
    assert exc.value.user_text().startswith("Nem sikerült letölteni: model.onnx.")


def test_new_download_waits_for_a_cancelled_one(tmp_path, monkeypatch, served_dir):
    """Both write the same .part file, so they must not run at the same time."""
    from medical_redactor_onnx import download

    source, base_url = served_dir
    monkeypatch.setenv("MEDICAL_REDACTOR_MODEL_DIR", str(tmp_path / "models"))
    (source / "model.onnx").write_bytes(b"payload")
    spec = _spec(source, base_url, ["model.onnx"])

    with download._download_lock:
        second = threading.Thread(target=download_model, args=(spec,))
        second.start()
        second.join(0.3)
        assert second.is_alive()
        with pytest.raises(DownloadCancelled):
            download_model(spec, should_cancel=lambda: True)
        assert download.missing_files(spec) == ["model.onnx"]
    second.join(10)
    assert download.missing_files(spec) == []


def test_disk_error_is_a_download_error(tmp_path, monkeypatch, served_dir):
    source, base_url = served_dir
    (source / "model.onnx").write_bytes(b"payload")
    spec = _spec(source, base_url, ["model.onnx"])

    # A file stands where the folder of the models must be.
    (tmp_path / "models").write_text("x")
    monkeypatch.setenv("MEDICAL_REDACTOR_MODEL_DIR", str(tmp_path / "models"))
    with pytest.raises(DownloadError) as exc:
        download_model(spec)
    assert exc.value.key == "err_download"

    # The last rename fails, because a folder has the name of the file.
    monkeypatch.setenv("MEDICAL_REDACTOR_MODEL_DIR", str(tmp_path / "other"))
    (tmp_path / "other" / "test-model" / "model.onnx").mkdir(parents=True)
    with pytest.raises(DownloadError) as exc:
        download_model(spec)
    assert exc.value.key == "err_download"
    assert not list((tmp_path / "other").rglob("*.part"))


def test_cut_reply_is_a_download_error(tmp_path, monkeypatch):
    import http.client

    from medical_redactor_onnx import download

    class CutReply:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self, _size):
            raise http.client.IncompleteRead(b"")

    monkeypatch.setenv("MEDICAL_REDACTOR_MODEL_DIR", str(tmp_path))
    monkeypatch.setattr(download.urllib.request, "urlopen", lambda *a, **k: CutReply())
    spec = ModelSpec("test-model", "http://127.0.0.1:9", (FileSpec("model.onnx", 1, "0" * 64),))
    with pytest.raises(DownloadError) as exc:
        download_model(spec)
    assert exc.value.key == "err_download"
    assert not list(tmp_path.rglob("*.part"))


def test_manifest_entries_have_hashes_and_sizes():
    from medical_redactor_onnx.download import load_model_specs

    for spec in load_model_specs():
        for f in spec.files:
            assert len(f.sha256) == 64
            assert f.bytes > 0


def test_the_download_knows_certificates_when_the_system_has_none(monkeypatch):
    # The Linux package, built on Ubuntu, finds no certificates on Fedora.
    import ssl

    from medical_redactor_onnx import download

    monkeypatch.setenv("SSL_CERT_FILE", "/nonexistent")
    monkeypatch.setenv("SSL_CERT_DIR", "/nonexistent")
    assert not ssl.create_default_context().get_ca_certs()

    context = download._https_context()

    assert len(context.get_ca_certs()) > 50
    assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED


def test_the_download_uses_those_certificates(monkeypatch, tmp_path):
    from medical_redactor_onnx import download

    seen = []

    def no_network(*_args, **options):
        seen.append(options["context"])
        raise OSError("no network in a test")

    monkeypatch.setenv("MEDICAL_REDACTOR_MODEL_DIR", str(tmp_path))
    monkeypatch.setattr(download, "_https_context", lambda: "ours")
    monkeypatch.setattr(download.urllib.request, "urlopen", no_network)
    spec = ModelSpec("test-model", "https://example.com", (FileSpec("model.onnx", 1, "0" * 64),))
    with pytest.raises(DownloadError):
        download_model(spec)

    assert seen == ["ours"]
