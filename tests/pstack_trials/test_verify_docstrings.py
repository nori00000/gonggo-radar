import ast
from pathlib import Path

VERIFY_PATH = Path(__file__).resolve().parents[2] / "tools" / "verify-gonggo" / "verify.py"


def _tree() -> ast.Module:
    return ast.parse(VERIFY_PATH.read_text(encoding="utf-8"))


def test_adapter_module_has_docstring():
    assert ast.get_docstring(_tree())


def test_adapter_entry_points():
    names = [n.name for n in _tree().body if isinstance(n, ast.FunctionDef)]
    assert "run" in names
    assert "main" in names
