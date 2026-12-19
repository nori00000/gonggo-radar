#!/usr/bin/env python3
"""Write the weekly feedback proposal without changing production rules."""

import argparse
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from alert.feedback import connect, write_report  # noqa: E402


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
        path = write_report(db, week, args.out_dir)
    finally:
        db.close()
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
