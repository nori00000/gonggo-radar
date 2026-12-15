#!/usr/bin/env python3
"""Create one weekly data-only draft PR and an owner-bound Telegram approval card."""

import argparse
import json
import os
import secrets
import subprocess
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from alert.feedback import connect  # noqa: E402
from alert.proposal_approval import (  # noqa: E402
    GithubGate, RULE_FILE, REPO, ensure_tables, merge_eligibility, register,
)
from alert.proposal_generation import propose  # noqa: E402
from alert.rule_weights import load_weights  # noqa: E402
from scripts.notify_digest import _post, resolve_target, resolve_token  # noqa: E402


def _run(*args, cwd=None):
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def create_pr(root, week, payload, changes):
    branch = f"feedback-rules-{week}"
    existing = json.loads(_run("gh", "pr", "list", "-R", REPO, "--head", branch,
                               "--state", "open", "--json", "number,headRefOid"))
    if existing:
        return existing[0]["number"], existing[0]["headRefOid"]
    _run("git", "fetch", "origin", "main", cwd=root)
    with tempfile.TemporaryDirectory(prefix="gonggo-feedback-") as directory:
        checkout = Path(directory)
        _run("git", "worktree", "add", "-b", branch, str(checkout), "origin/main", cwd=root)
        try:
            target = checkout / RULE_FILE
            target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
            _run("git", "add", RULE_FILE, cwd=checkout)
            _run("git", "commit", "-m", f"data: feedback rule proposal {week}", cwd=checkout)
            head = _run("git", "rev-parse", "HEAD", cwd=checkout)
            _run("git", "push", "-u", "origin", branch, cwd=checkout)
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".md") as body:
                body.write(f"## {week} 피드백 규칙 제안\n\n")
                body.write("변경 파일: `alert/rules/feedback_weights.json`\n\n")
                for category, name, old, new in changes:
                    body.write(f"- {category} / {name}: {old:.2f} → {new:.2f}\n")
                body.write("\nTelegram 소유자 승인과 해당 커밋의 초록 CI 뒤에만 squash 병합합니다.\n")
                body.flush()
                url = _run("gh", "pr", "create", "-R", REPO, "--draft", "--base", "main",
                           "--head", branch, "--title", f"{week} 피드백 규칙 조정안",
                           "--body-file", body.name, cwd=checkout)
            return int(url.rstrip("/").rsplit("/", 1)[-1]), head
        finally:
            _run("git", "worktree", "remove", "--force", str(checkout), cwd=root)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=os.environ.get("GONGGO_FEEDBACK_DB", "data/feedback.db"))
    parser.add_argument("--week")
    parser.add_argument("--create-pr", action="store_true")
    args = parser.parse_args(argv)
    previous = date.today() - timedelta(days=7)
    year, number, _ = previous.isocalendar()
    week = args.week or f"{year}-W{number:02d}"
    db = connect(args.db)
    try:
        ensure_tables(db)
        payload, changes = propose(db, week, load_weights())
        if not changes:
            print(f"{week}: 제안할 가중치 변경 없음")
            return 0
        print(f"{week}: {len(changes)}개 데이터 가중치 제안")
        if not args.create_pr:
            return 0
        if db.execute("SELECT 1 FROM proposals WHERE week=?", (week,)).fetchone():
            print("이미 등록된 제안")
            return 0
        root = Path(__file__).resolve().parent.parent
        pr_number, head = create_pr(root, week, payload, changes)
        gate = GithubGate()
        info, files, data = gate.inspect(pr_number)
        expected = {"head_sha": head, "week": week}
        action, reason = merge_eligibility(expected, info, files, data)
        if action == "conductor_review":
            raise RuntimeError(f"제안 PR 검증 실패: {reason}")
        token = secrets.token_urlsafe(15)
        chat_id, thread_id = resolve_target()
        bot_token = resolve_token()
        buttons = {"inline_keyboard": [[
            {"text": "승인", "callback_data": f"grpr:a:{token}"},
            {"text": "보류", "callback_data": f"grpr:h:{token}"},
            {"text": "거절", "callback_data": f"grpr:r:{token}"},
        ]]}
        ok, result, error = _post(bot_token, "sendMessage", {
            "chat_id": chat_id, "message_thread_id": thread_id,
            "text": f"{week} 규칙 제안 PR #{pr_number}\nhttps://github.com/{REPO}/pull/{pr_number}",
            "reply_markup": json.dumps(buttons, ensure_ascii=False),
            "disable_web_page_preview": True,
        })
        if not ok or not isinstance(result.get("message_id"), int):
            raise RuntimeError(f"제안 카드 전송 실패: {error}")
        register(db, week=week, pr_number=pr_number, head_sha=head,
                 chat_id=chat_id, thread_id=thread_id,
                 message_id=result["message_id"], token=token)
        print(f"PR #{pr_number}: 승인 카드 기록 완료")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
