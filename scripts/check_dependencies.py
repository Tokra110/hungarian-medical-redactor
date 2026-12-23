#!/usr/bin/env python3
"""Check that no forbidden package is installed or named in requirements.txt.

The one list of forbidden packages. setup.sh runs this file, the tests import it.
"""

import importlib.metadata as metadata
import re
import sys
from pathlib import Path

REQUIREMENTS = Path(__file__).resolve().parents[1] / "requirements.txt"

# The PyTorch stack, and the full packages that pull it in or make the release
# much larger. The app uses docling-slim, PySide6-Essentials and onnxruntime.
FORBIDDEN = frozenset(
    {
        "torch",
        "torchvision",
        "triton",
        "docling",
        "docling-ibm-models",
        "pyside6",
        "pyside6-addons",
        "onnx",
        "onnxscript",
    }
)
FORBIDDEN_PREFIXES = ("nvidia-",)


def normalize(name: str) -> str:
    """Package names ignore case, and "-", "_" and "." mean the same."""
    return re.sub(r"[-_.]+", "-", name).lower()


def is_forbidden(name: str) -> bool:
    name = normalize(name)
    return name in FORBIDDEN or name.startswith(FORBIDDEN_PREFIXES)


def required_names(text: str) -> list[str]:
    """The package names in the text of a requirements file."""
    names = (re.match(r"\s*([A-Za-z0-9][\w.-]*)", line) for line in text.splitlines())
    return [match[1] for match in names if match]


def installed_names() -> list[str]:
    # A broken installation can have no name.
    names = (dist.metadata["Name"] for dist in metadata.distributions())
    return [name for name in names if name]


def problems() -> list[str]:
    found = {f"installed: {name}" for name in installed_names() if is_forbidden(name)}
    required = required_names(REQUIREMENTS.read_text(encoding="utf-8"))
    found |= {f"{REQUIREMENTS.name}: {name}" for name in required if is_forbidden(name)}
    return sorted(found)


if __name__ == "__main__":
    found = problems()
    if found:
        sys.exit("Forbidden packages:\n  " + "\n  ".join(found))
    print("No forbidden packages found.")
