"""The installed launchd templates must point at the single operating checkout."""

import importlib.util
import plistlib
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "install_all_schedules", ROOT / "scripts/install-all-schedules.py")
installer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(installer)


def test_all_jobs_render_operating_checkout_without_old_path(tmp_path):
    operating = tmp_path / "projects/gonggo-radar"
    for name in installer.JOBS:
        payload = installer.render(name, operating_root=operating,
                                   home=tmp_path, cards_enabled=False)
        data = plistlib.loads(payload)
        assert data["Label"] == f"com.gonggo-radar.{name}"
        assert data["WorkingDirectory"] == str(operating)
        assert b"__GONGGO_" not in payload
        assert str(tmp_path / "gonggo-radar").encode() not in payload
    digest = plistlib.loads(installer.render(
        "digest", operating_root=operating, home=tmp_path,
        cards_enabled=True))
    assert digest["EnvironmentVariables"]["GONGGO_FEEDBACK_CARDS_ENABLED"] == "1"
