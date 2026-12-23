"""The runtime has no forbidden package. The list is in scripts/check_dependencies.py."""

from scripts.check_dependencies import is_forbidden, problems


def test_no_forbidden_package_is_installed_or_required():
    assert problems() == []


def test_the_list_catches_the_full_packages_but_not_the_slim_ones():
    for name in ("torch", "nvidia-cublas-cu12", "docling", "docling_ibm_models", "PySide6"):
        assert is_forbidden(name), name
    for name in ("docling-slim", "docling-core", "PySide6_Essentials", "onnxruntime"):
        assert not is_forbidden(name), name
