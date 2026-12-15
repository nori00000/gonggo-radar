#!/usr/bin/env python3
"""Render and install the five gonggo-radar launchd jobs from repo templates."""

import argparse
import os
import plistlib
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape


JOBS = ("collect", "digest", "health", "monthly", "feedback")
REPO = Path(__file__).resolve().parent.parent


def render(name: str, *, operating_root: Path, home: Path, cards_enabled: bool) -> bytes:
    source = REPO / "launchd" / f"com.gonggo-radar.{name}.plist"
    text = source.read_text()
    text = text.replace("__GONGGO_ROOT__", escape(str(operating_root)))
    text = text.replace("__GONGGO_HOME__", escape(str(home)))
    text = text.replace("__GONGGO_FEEDBACK_CARDS_ENABLED__", "1" if cards_enabled else "0")
    if "__GONGGO_" in text:
        raise ValueError(f"unrendered placeholder: {name}")
    payload = text.encode()
    data = plistlib.loads(payload)
    if data.get("Label") != f"com.gonggo-radar.{name}":
        raise ValueError(f"wrong launchd label: {name}")
    return payload


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, check=False)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--render-only", type=Path, metavar="DIRECTORY")
    args = parser.parse_args()
    home = Path.home()
    operating_root = Path(os.environ.get("GONGGO_OPERATING_ROOT", home / "projects/gonggo-radar")).resolve()
    setting = os.environ.get("GONGGO_FEEDBACK_CARDS_ENABLED", "0")
    if setting not in ("0", "1"):
        parser.error("GONGGO_FEEDBACK_CARDS_ENABLED must be 0 or 1")
    cards_enabled = setting == "1"
    rendered = {name: render(name, operating_root=operating_root, home=home,
                             cards_enabled=cards_enabled) for name in JOBS}
    if args.render_only:
        args.render_only.mkdir(parents=True, exist_ok=True)
        for name, payload in rendered.items():
            (args.render_only / f"com.gonggo-radar.{name}.plist").write_bytes(payload)
        return 0

    if not (operating_root / "venv/bin/python").is_file():
        parser.error("operating Python environment missing")
    if not (operating_root / "alert/data/announcements.db").is_file():
        parser.error("operating announcement DB missing")
    agents = home / "Library/LaunchAgents"
    agents.mkdir(parents=True, exist_ok=True)
    backup = agents / f"gonggo-backup-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    backup.mkdir()
    uid = str(os.getuid())
    loaded = {}
    for name in JOBS:
        label = f"com.gonggo-radar.{name}"
        target = agents / f"{label}.plist"
        if target.exists():
            shutil.copy2(target, backup / target.name)
        loaded[name] = run("launchctl", "print", f"gui/{uid}/{label}").returncode == 0

    try:
        for name in JOBS:
            if loaded[name]:
                result = run("launchctl", "bootout", f"gui/{uid}",
                             str(agents / f"com.gonggo-radar.{name}.plist"))
                if result.returncode:
                    raise RuntimeError(f"bootout failed: {name}: {result.stderr.strip()}")
        for name, payload in rendered.items():
            target = agents / f"com.gonggo-radar.{name}.plist"
            with tempfile.NamedTemporaryFile(dir=agents, delete=False) as temp:
                temp.write(payload)
                staged = Path(temp.name)
            staged.replace(target)
            result = run("launchctl", "bootstrap", f"gui/{uid}", str(target))
            if result.returncode:
                raise RuntimeError(f"bootstrap failed: {name}: {result.stderr.strip()}")
    except Exception:
        for name in JOBS:
            target = agents / f"com.gonggo-radar.{name}.plist"
            if run("launchctl", "print", f"gui/{uid}/com.gonggo-radar.{name}").returncode == 0:
                run("launchctl", "bootout", f"gui/{uid}", str(target))
            old = backup / target.name
            if old.exists():
                shutil.copy2(old, target)
                if loaded[name]:
                    run("launchctl", "bootstrap", f"gui/{uid}", str(target))
            else:
                target.unlink(missing_ok=True)
        raise
    print(f"installed {len(JOBS)} jobs; backup={backup}; cards={'on' if cards_enabled else 'off'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
