"""core and ml must never import the interface or Qt."""

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "photo_sorter"
FORBIDDEN = ("photo_sorter.ui", "PySide6", "PyQt5", "PyQt6")


@pytest.mark.parametrize("package", ["core", "ml", "config"])
def test_no_ui_imports(package):
    offenders = []
    for path in (SRC / package).rglob("*.py"):
        tree = ast.parse(path.read_text("utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            offenders += [f"{path.name}: {n}" for n in names if n.startswith(FORBIDDEN)]
    assert offenders == []
