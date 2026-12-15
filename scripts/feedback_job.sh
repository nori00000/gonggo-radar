#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"
PYTHON="${GONGGO_PYTHON:-${ROOT}/venv/bin/python}"
"${PYTHON}" scripts/feedback_report.py \
  --db "${GONGGO_FEEDBACK_DB:-data/feedback.db}" --previous-week
if [[ "${GONGGO_PROPOSAL_PR_ENABLED:-0}" == "1" ]]; then
  "${PYTHON}" scripts/feedback_proposal.py \
    --db "${GONGGO_FEEDBACK_DB:-data/feedback.db}" --create-pr
fi
