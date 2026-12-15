#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"
exec "${GONGGO_PYTHON:-${ROOT}/venv/bin/python}" scripts/feedback_proposal_reconcile.py
