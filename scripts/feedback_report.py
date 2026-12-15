#!/usr/bin/env python3
"""Write the weekly feedback proposal without changing production rules."""

import argparse
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from alert.feedback import connect, report  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default="data/feedback.db")
    parser.add_argument("--out-dir", default="docs/feedback")
    parser.add_argument("--week")
    parser.add_argument("--previous-week", action="store_true")
    args = parser.parse_args(argv)
    day = date.today() - timedelta(days=7 if args.previous_week else 0)
    year, week_num, _ = day.isocalendar()
    week = args.week or f"{year}-W{week_num:02d}"
    db = connect(args.db)
    try:
        body = report(db, week)
    finally:
        db.close()
    path = Path(args.out_dir) / f"{week}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    print(path)
    print(body)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
