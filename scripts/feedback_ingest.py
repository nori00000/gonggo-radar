#!/usr/bin/env python3
"""Single-update adapter for the existing HQ Telegram poller (stdin JSON)."""

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from alert.feedback import connect, ingest  # noqa: E402
from scripts.notify_digest import resolve_target  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=os.environ.get("GONGGO_FEEDBACK_DB", "data/feedback.db"))
    parser.add_argument("--owner-id", type=int, required=True)
    parser.add_argument("--chat-id", type=int)
    parser.add_argument("--thread-id", type=int)
    args = parser.parse_args(argv)
    if args.chat_id is None or args.thread_id is None:
        chat_id, thread_id = resolve_target()
    else:
        chat_id, thread_id = args.chat_id, args.thread_id
    update = json.load(sys.stdin)
    db = connect(args.db)
    try:
        result = ingest(db, update, owner_id=args.owner_id,
                        chat_id=chat_id, thread_id=thread_id)
    finally:
        db.close()
    print(result)
    return 0 if result in ("saved", "duplicate", "ignored", "unknown_card", "denied") else 2


if __name__ == "__main__":
    raise SystemExit(main())
