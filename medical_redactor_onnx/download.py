"""Decide which model files are missing, and download them.

models_manifest.json lists the files. Qt-free so it can be unit-tested and
reused outside the GUI; the models dialog wraps it in a background task. Files
are streamed to a ".part" file, sha256-verified, then renamed into place, so an
interrupted or corrupted download never leaves a half-written artifact behind.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import ssl
import threading
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import certifi

import app_info
from gui.i18n import TranslatedError, t

from .paths import get_model_dir

MANIFEST_PATH = app_info.ROOT / "models_manifest.json"

_CHUNK_BYTES = 1 << 20
_TIMEOUT_SECONDS = 30
# A cancelled download can need a moment to end. A new one waits for it,
# because both write the same ".part" file.
_download_lock = threading.Lock()

# What a broken network, a cut reply or a full or read-only disk raises.
_FAILURES = (OSError, http.client.HTTPException)


class DownloadCancelled(Exception):
    """Raised when the caller's should_cancel() hook returns True."""


class DownloadError(TranslatedError):
    """Raised on network failures, missing configuration, or checksum mismatch."""


@dataclass(frozen=True)
class FileSpec:
    name: str
    bytes: int
    sha256: str


@dataclass(frozen=True)
class ModelSpec:
    name: str
    base_url: str | None
    files: tuple[FileSpec, ...]

    @property
    def title(self) -> str:
        """The name that a user reads, in the language of the app."""
        return t(f"model_{self.name}")

    @property
    def total_bytes(self) -> int:
        return sum(f.bytes for f in self.files)


def load_model_specs(manifest_path: Path = MANIFEST_PATH) -> list[ModelSpec]:
    manifest = json.loads(manifest_path.read_text())
    specs = []
    for entry in manifest["models"]:
        specs.append(
            ModelSpec(
                name=entry["name"],
                base_url=entry.get("base_url"),
                files=tuple(
                    FileSpec(f["name"], f["bytes"], f["sha256"])
                    for f in entry.get("files", ())
                ),
            )
        )
    return specs


def missing_files(spec: ModelSpec) -> list[str]:
    """The files of a model that are absent or have the wrong size.

    The one answer to "is this model installed". The hash is checked only at
    the download, because it reads hundreds of MB.
    """
    model_dir = get_model_dir() / spec.name
    missing = []
    for file in spec.files:
        try:
            complete = (model_dir / file.name).stat().st_size == file.bytes
        except OSError:
            complete = False
        if not complete:
            missing.append(file.name)
    return missing


def file_sha256(path: Path) -> str:
    with open(path, "rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def download_model(
    spec: ModelSpec,
    progress: Callable[[int, int], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> None:
    """Download every missing file of one model into the model dir.

    progress(done_bytes, total_bytes) is called after each chunk. Files
    already present with the expected size are skipped, so a partially
    completed model only fetches what is missing.
    """
    if not spec.base_url:
        raise DownloadError("err_no_source", model=spec.name)
    if not spec.files:
        raise DownloadError("err_no_files", model=spec.name)

    while not _download_lock.acquire(timeout=0.2):
        if should_cancel and should_cancel():
            raise DownloadCancelled()
    try:
        _download_missing(spec, progress, should_cancel)
    except _FAILURES as e:  # outside a single file, such as the folder of the model
        raise _download_error(spec.name, e) from e
    finally:
        _download_lock.release()


def _download_error(name: str, error: Exception) -> DownloadError:
    return DownloadError("err_download", file=name, detail=str(error) or type(error).__name__)


def _download_missing(
    spec: ModelSpec,
    progress: Callable[[int, int], None] | None,
    should_cancel: Callable[[], bool] | None,
) -> None:
    target_dir = get_model_dir() / spec.name
    target_dir.mkdir(parents=True, exist_ok=True)

    missing = missing_files(spec)
    total = spec.total_bytes
    done = 0
    for file in spec.files:
        if file.name not in missing:
            done += file.bytes
            if progress:
                progress(done, total)
            continue
        target = target_dir / file.name
        done = _download_file(spec.base_url, file, target, done, total, progress, should_cancel)


def _https_context() -> ssl.SSLContext:
    """The certificates of the system, and the ones that the app carries with it.

    The Linux package is built on Ubuntu and looks for the system's certificates
    where Ubuntu keeps them. Fedora and others keep them in another place.
    """
    context = ssl.create_default_context()
    context.load_verify_locations(certifi.where())
    return context


def _download_file(
    base_url: str,
    file: FileSpec,
    target: Path,
    done: int,
    total: int,
    progress: Callable[[int, int], None] | None,
    should_cancel: Callable[[], bool] | None,
) -> int:
    url = f"{base_url.rstrip('/')}/{file.name}"
    part = target.parent / (target.name + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": app_info.APP_ID})
    try:
        with urllib.request.urlopen(
            request, timeout=_TIMEOUT_SECONDS, context=_https_context()
        ) as resp:
            with open(part, "wb") as out:
                while True:
                    if should_cancel and should_cancel():
                        raise DownloadCancelled()
                    chunk = resp.read(_CHUNK_BYTES)
                    if not chunk:
                        break
                    out.write(chunk)
                    done += len(chunk)
                    if progress:
                        progress(min(done, total), total)
        if file_sha256(part) != file.sha256:
            raise DownloadError("err_checksum", file=file.name)
        part.replace(target)
    except _FAILURES as e:
        raise _download_error(file.name, e) from e
    finally:
        part.unlink(missing_ok=True)  # already gone when all went well
    return done
