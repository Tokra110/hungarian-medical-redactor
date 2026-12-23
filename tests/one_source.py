"""Helpers for the one-source guards (tests/test_one_source_*.py).

A guard fails when a fact, a rule or a style gets a second source. Its message
names the place and the one source to use, so the fix is clear without a search.
"""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_SKIP = {".venv", "vendor", "tests", "build", "dist", "models", "plans", "__pycache__"}


def app_files() -> list[Path]:
    """Every Python file of the app and its scripts, without vendored code and tests."""
    return sorted(
        path
        for path in ROOT.rglob("*.py")
        if not _SKIP & set(path.relative_to(ROOT).parts)
    )


def read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


def docstrings(module: ast.Module) -> set[int]:
    """The ids of the docstring nodes, so that a guard on strings can skip them."""
    found = set()
    for node in ast.walk(module):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            first = node.body[0] if node.body else None
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                found.add(id(first.value))
    return found


def strings(path: Path):
    """(line, text) of every string literal in a file, docstrings left out."""
    module = tree(path)
    skip = docstrings(module)
    for node in ast.walk(module):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip:
            yield node.lineno, node.value


def where(path: Path, line: int) -> str:
    return f"{path.relative_to(ROOT)}:{line}"


def report(problems: list[str], use: str) -> None:
    """Fail with every place and the one source to use instead."""
    assert not problems, "\n".join([*problems, f"Use instead: {use}"])
