#!/usr/bin/env python3
"""Isolated, one-shot public collection and weekly digest render for pstack."""

from __future__ import annotations

import argparse
from contextlib import redirect_stdout
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[2]
SOURCE = "forest_press"
ALLOWED_HOSTS = frozenset({"www.forest.go.kr", "forest.go.kr"})


def clean_environment(work_dir: Path) -> None:
    """Discard inherited credentials before importing any application module."""
    kept = {key: os.environ[key] for key in ("PATH", "LANG", "LC_ALL", "SSL_CERT_FILE")
            if key in os.environ}
    os.environ.clear()
    os.environ.update(kept)
    os.environ["HOME"] = str(work_dir)
    os.environ["TMPDIR"] = str(work_dir)
    os.chdir(work_dir)
    sys.path.insert(0, str(ROOT))


def install_network_guard() -> dict[str, int]:
    """Allow only HTTPS reads to declared hosts, including at the socket layer."""
    import requests

    attempts = {"telegram": 0, "writes": 0, "blocked_hosts": 0}
    original_send = requests.sessions.Session.send
    original_getaddrinfo = socket.getaddrinfo
    original_socket = socket.socket
    allowed_addresses: set[str] = set()

    def reject_host(host: str) -> None:
        attempts["blocked_hosts"] += 1
        if host == "api.telegram.org":
            attempts["telegram"] += 1
        raise RuntimeError("Unlisted network host blocked")

    def guarded_send(session, request, **kwargs):
        host = (urlsplit(request.url).hostname or "").lower().rstrip(".")
        if host not in ALLOWED_HOSTS or urlsplit(request.url).scheme != "https":
            reject_host(host)
        if request.method.upper() not in ("GET", "HEAD"):
            attempts["writes"] += 1
            raise RuntimeError("Non-read HTTP request blocked")
        return original_send(session, request, **kwargs)

    def guarded_getaddrinfo(host, *args, **kwargs):
        normalized = host.lower().rstrip(".") if isinstance(host, str) else ""
        if normalized not in ALLOWED_HOSTS:
            reject_host(normalized)
        answers = original_getaddrinfo(host, *args, **kwargs)
        allowed_addresses.update(str(answer[4][0]) for answer in answers)
        return answers

    class GuardedSocket(original_socket):
        def _check_destination(self, address):
            if self.family != socket.AF_UNIX:
                destination = str(address[0]) if isinstance(address, tuple) else ""
                if destination not in allowed_addresses:
                    reject_host(destination)

        def connect(self, address):
            self._check_destination(address)
            return super().connect(address)

        def connect_ex(self, address):
            self._check_destination(address)
            return super().connect_ex(address)

    def blocked_popen(*_args, **_kwargs):
        attempts["subprocess"] += 1
        raise RuntimeError("Child process blocked during verification")

    attempts["subprocess"] = 0
    requests.sessions.Session.send = guarded_send
    socket.getaddrinfo = guarded_getaddrinfo
    socket.socket = GuardedSocket
    subprocess.Popen = blocked_popen
    return attempts


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tree_identity() -> tuple[str, bool, str | None]:
    """Bind evidence to a clean HEAD; hash dirty status and tracked diff only."""
    command = ["git", "-C", str(ROOT)]
    head = subprocess.check_output([*command, "rev-parse", "HEAD"], text=True).strip()
    status = subprocess.check_output([*command, "status", "--porcelain", "-z",
                                      "--untracked-files=all"])
    if not status:
        return head, False, None
    diff = subprocess.check_output([*command, "diff", "--binary", "HEAD", "--"])
    return head, True, hashlib.sha256(status + diff).hexdigest()


def write_result(out_dir: Path, result: dict) -> None:
    (out_dir / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def run(out_dir: Path) -> dict:
    if out_dir.resolve().is_relative_to(ROOT):
        raise ValueError("output directory must be outside the repository")
    if out_dir.exists() and any(out_dir.iterdir()):
        raise ValueError("output directory must be new or empty")
    out_dir.mkdir(parents=True, exist_ok=True)
    out_dir = out_dir.resolve()
    clean_environment(out_dir)

    head, dirty, diff_hash = tree_identity()
    result = {"schema_version": 1, "commit_sha": head, "dirty": dirty,
              "dirty_tree_sha256": diff_hash, "verifiable": not dirty,
              "pass": False, "steps": [], "artifacts": {}, "telegram_calls": 0}
    result["steps"].append({"name": "worktree_clean", "pass": not dirty})
    if dirty:
        write_result(out_dir, result)
        return result
    db_path = out_dir / "collection.sqlite3"
    digest_path = out_dir / "weekly-digest.md"
    db = None
    attempts = {"telegram": 0, "writes": 0}
    try:
        # config.get_config calls load_dotenv; override it before importing alert.
        import dotenv
        dotenv.load_dotenv = lambda *_args, **_kwargs: False
        attempts = install_network_guard()

        from alert.analyzer import KeywordAnalyzer
        from alert.crawlers.forest_press import ForestPressCrawler
        from alert.db import Database
        from alert.digest.composer import compose_digest_data, render_markdown
        from alert.main import _finalize_periods

        crawler = ForestPressCrawler()
        if not crawler.is_enabled():
            raise RuntimeError("public collection source disabled")
        items = crawler.safe_fetch()
        errors = crawler.fetch_error_summary()
        if errors or not items:
            raise RuntimeError("public collection returned no items or reported errors")
        db = Database(db_path=db_path)
        analyzer = KeywordAnalyzer(db=db)
        for item in items:
            db.insert_announcement(analyzer.analyze(_finalize_periods(SOURCE, item)))
        db.close()
        db = None
        result["steps"].append({"name": "collect_once", "pass": True,
                                "source": SOURCE, "items": len(items)})
        iso = __import__("datetime").date.today().isocalendar()
        week = f"{iso.year}-W{iso.week:02d}"
        data = compose_digest_data(db_path=str(db_path), week_str=week)
        candidates = sum(len(items) for items in data["sections"].values()) + len(data["holds"])
        if not candidates:
            raise RuntimeError("weekly digest found no collection candidates")
        digest_path.write_text(render_markdown(data), encoding="utf-8")
        result["steps"].append({"name": "weekly_digest_render", "pass": True,
                                "week": week, "candidates": candidates,
                                "bytes": digest_path.stat().st_size})
        result["artifacts"] = {
            "collection_db": {"path": db_path.name, "sha256": sha256(db_path)},
            "weekly_digest": {"path": digest_path.name, "sha256": sha256(digest_path)},
        }
    except Exception as exc:
        result["steps"].append({"name": "verification", "pass": False,
                                "error_type": type(exc).__name__})
    finally:
        if db is not None:
            db.close()
        result["telegram_calls"] = attempts["telegram"]
        result["steps"].append({"name": "network_guard", "pass": not any(attempts.values()),
                                "telegram_calls": attempts["telegram"],
                                "write_attempts": attempts["writes"],
                                "blocked_hosts": attempts["blocked_hosts"],
                                "subprocess_attempts": attempts["subprocess"]})
        result["pass"] = all(step["pass"] for step in result["steps"]) and len(result["steps"]) == 4
        write_result(out_dir, result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()
    try:
        with redirect_stdout(sys.stderr):
            result = run(args.out_dir)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
