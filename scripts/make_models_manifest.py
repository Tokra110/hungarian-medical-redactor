#!/usr/bin/env python
"""Regenerate models_manifest.json from the local model artifacts.

Hashes every file of medical_redactor_onnx.paths.MODEL_FILES in the model
folder and writes name/bytes/sha256 entries so the in-app downloader can verify
what it fetches. Run this after re-exporting ONNX artifacts and before
uploading them to a new release tag (--tag).

Existing base_url values are preserved unless --tag or --base-url is given.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app_info import REPOSITORY  # noqa: E402
from medical_redactor_onnx.download import (  # noqa: E402
    MANIFEST_PATH,
    file_sha256,
    load_model_specs,
)
from medical_redactor_onnx.paths import MODEL_FILES, get_model_dir  # noqa: E402


def release_url(tag: str) -> str:
    return f"https://github.com/{REPOSITORY}/releases/download/{tag}"


def build_manifest(base_url: str | None) -> dict:
    # A release has one flat namespace: refuse to build a manifest that
    # would make two models fetch the same asset.
    all_files = [f for files in MODEL_FILES.values() for f in files]
    duplicates = {f for f in all_files if all_files.count(f) > 1}
    if duplicates:
        raise SystemExit(f"Filename collision across models: {sorted(duplicates)}")

    base_urls: dict[str, str | None] = {}
    if MANIFEST_PATH.exists():
        base_urls = {spec.name: spec.base_url for spec in load_model_specs()}

    models = []
    for name, filenames in MODEL_FILES.items():
        files = []
        for filename in filenames:
            path = get_model_dir() / name / filename
            if not path.exists():
                raise SystemExit(f"Missing artifact: {path}. Export the models first.")
            files.append(
                {
                    "name": filename,
                    "bytes": path.stat().st_size,
                    "sha256": file_sha256(path),
                }
            )
        models.append({"name": name, "base_url": base_url or base_urls.get(name), "files": files})
    return {"models": models}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument(
        "--tag",
        metavar="models-vN",
        help=f"The files are assets of this release of {REPOSITORY}.",
    )
    source.add_argument(
        "--base-url",
        help="The files are in this folder of another host, all models together.",
    )
    args = parser.parse_args()
    base_url = release_url(args.tag) if args.tag else args.base_url
    manifest = build_manifest(base_url.rstrip("/") if base_url else None)

    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2) + "\n")
    for model in manifest["models"]:
        print(f"{model['name']}: {len(model['files'])} files, {model['base_url']}")
    print(f"Wrote {MANIFEST_PATH}")


if __name__ == "__main__":
    main()
