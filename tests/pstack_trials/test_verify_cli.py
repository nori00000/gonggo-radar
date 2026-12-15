import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
VERIFY = "tools/verify-gonggo/verify.py"


def _run(*args):
    return subprocess.run(
        [sys.executable, VERIFY, *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )


def test_adapter_help():
    result = _run("--help")
    assert result.returncode == 0
    assert "--out-dir" in result.stdout


def test_adapter_requires_out_dir():
    result = _run()
    assert result.returncode == 2
