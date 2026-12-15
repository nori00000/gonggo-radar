#!/usr/bin/env python3
"""Single Telegram callback adapter for the existing HQ poller (stdin JSON)."""

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from alert.feedback import connect, write_report  # noqa: E402
from alert.proposal_approval import ingest, reconcile  # noqa: E402
from scripts.notify_digest import _post, resolve_target, resolve_token  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=os.environ.get("GONGGO_FEEDBACK_DB", "data/feedback.db"))
    parser.add_argument("--owner-id", type=int, required=True)
    parser.add_argument("--chat-id", type=int)
    parser.add_argument("--thread-id", type=int)
    parser.add_argument("--no-ack", action="store_true", help="offline test mode")
    parser.add_argument("--no-reconcile", action="store_true", help="offline test mode")
    args = parser.parse_args(argv)
    chat_id, thread_id = (args.chat_id, args.thread_id) if args.chat_id is not None and args.thread_id is not None else resolve_target()
    update = json.load(sys.stdin)
    db = connect(args.db)
    try:
        result = ingest(db, update, owner_id=args.owner_id,
                        chat_id=chat_id, thread_id=thread_id)
        if result == "approved_pending" and not args.no_reconcile:
            reconcile(db)
        if result in ("approved_pending", "held", "rejected"):
            week = db.execute("SELECT week FROM proposal_decisions WHERE update_id=?",
                              (update["update_id"],)).fetchone()[0]
            write_report(db, week)
    finally:
        db.close()
    callback_id = (update.get("callback_query") or {}).get("id")
    if callback_id and not args.no_ack:
        _post(resolve_token(), "answerCallbackQuery", {
            "callback_query_id": callback_id,
            "text": "결정이 기록되었습니다" if result in ("approved_pending", "held", "rejected")
                    else "승인 카드 확인이 필요합니다",
        })
    print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
