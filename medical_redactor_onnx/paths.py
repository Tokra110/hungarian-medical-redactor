"""Which model files the app needs, and the folder where they are."""

from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path

import app_info


MODEL_DIR_ENV = "MEDICAL_REDACTOR_MODEL_DIR"
_LOGGER = logging.getLogger(__name__)

HUBERT_NER = "hubert-ner-onnx"
TABLEFORMER = "tableformer-onnx"

# Model name (also its folder) -> its files. models_manifest.json adds the size
# and the hash of each file; make_models_manifest.py writes it from this list.
MODEL_FILES: dict[str, tuple[str, ...]] = {
    HUBERT_NER: (
        "model.onnx",
        "config.json",
        "tokenizer.json",
        "tokenizer_config.json",
        "special_tokens_map.json",
        "vocab.txt",
        "labels.json",
    ),
    TABLEFORMER: (
        "encoder.onnx",
        "encoder.onnx.data",
        "decoder_step.onnx",
        "decoder_step.onnx.data",
        "bbox_decoder.onnx",
        "bbox_decoder.onnx.data",
        "word_map.json",
        "tm_config.json",
    ),
}
TABLEFORMER_REQUIRED_FILES = MODEL_FILES[TABLEFORMER]


def get_model_dir() -> Path:
    override = os.environ.get(MODEL_DIR_ENV)
    if override:
        return Path(override).expanduser().resolve()
    if app_info.is_frozen():
        if app_info.is_windows():
            target = app_info.install_dir() / "models"
            legacy = app_info.user_data_dir() / "models"
            if legacy.is_dir() and not target.exists():
                try:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(legacy), str(target))
                    _LOGGER.info("Migrated legacy model directory beside the executable")
                except OSError:
                    _LOGGER.exception("Could not migrate the legacy model directory")
                    return legacy
            return target
        # System-wide Linux bundles keep mutable models in per-user data.
        return app_info.user_data_dir() / "models"
    return app_info.ROOT / "models"


def _artifact_dir(name: str, require: bool) -> Path:
    path = get_model_dir() / name
    if require:
        # Imported here because download.py imports this module.
        from .download import load_model_specs, missing_files

        spec = next(spec for spec in load_model_specs() if spec.name == name)
        missing = missing_files(spec)
        if missing:
            missing_list = ", ".join(missing)
            raise FileNotFoundError(f"Missing {name} artifact(s) in {path}: {missing_list}")
    return path


def tableformer_dir(require: bool = False) -> Path:
    return _artifact_dir(TABLEFORMER, require)


def hubert_ner_dir(require: bool = False) -> Path:
    return _artifact_dir(HUBERT_NER, require)
