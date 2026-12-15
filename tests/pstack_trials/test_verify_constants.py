"""Check verify-gonggo adapter source and host allowlist constants."""

import importlib.util
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
VERIFY_PATH = REPO_ROOT / "tools" / "verify-gonggo" / "verify.py"


def _load_verify():
    spec = importlib.util.spec_from_file_location("pstack_verify_gonggo", VERIFY_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


verify = _load_verify()


def test_source_constant():
    assert verify.SOURCE == "forest_press"


def test_allowed_hosts():
    assert verify.ALLOWED_HOSTS == frozenset({"www.forest.go.kr", "forest.go.kr"})
    assert "api.telegram.org" not in verify.ALLOWED_HOSTS
