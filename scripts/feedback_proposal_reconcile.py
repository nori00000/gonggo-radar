#!/usr/bin/env python3
"""Retry owner-approved proposal merges after hosted CI completes."""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from alert.feedback import connect, write_report  # noqa: E402
from alert.proposal_approval import reconcile  # noqa: E402


def main():
    db = connect(os.environ.get("GONGGO_FEEDBACK_DB", "data/feedback.db"))
    try:
        for week, state, reason in reconcile(db):
            print(f"{week}: {state} {reason}")
            if state in ("merged", "merge", "conductor_review"):
                write_report(db, week)
    finally:
        db.close()


if __name__ == "__main__":
    main()
