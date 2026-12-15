#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"
exec "${GONGGO_PYTHON:-${ROOT}/venv/bin/python}" scripts/feedback_report.py \
  --db "${GONGGO_FEEDBACK_DB:-data/feedback.db}" --previous-week
