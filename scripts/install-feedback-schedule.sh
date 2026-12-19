#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SOURCE="${ROOT}/launchd/com.gonggo-radar.feedback.plist"
TARGET="${HOME}/Library/LaunchAgents/com.gonggo-radar.feedback.plist"
OPERATING_ROOT="${GONGGO_OPERATING_ROOT:-${HOME}/projects/gonggo-radar}"
if [[ ! -f "${OPERATING_ROOT}/scripts/feedback_job.sh" ]]; then
  echo "운영 경로에 scripts/feedback_job.sh가 없습니다: ${OPERATING_ROOT}" >&2
  exit 1
fi
mkdir -p "${HOME}/Library/LaunchAgents" "${HOME}/Library/Logs/gonggo-radar"
python3 - "${SOURCE}" "${TARGET}" "${OPERATING_ROOT}" "${HOME}" <<'PY'
from pathlib import Path
from sys import argv
from xml.sax.saxutils import escape
import os

source, target, operating_root, home = map(Path, argv[1:])
template = source.read_text()
rendered = template.replace("__GONGGO_ROOT__", escape(str(operating_root)))
rendered = rendered.replace("__GONGGO_HOME__", escape(str(home)))
rendered = rendered.replace("__GONGGO_PROPOSAL_ENABLED__",
                            "1" if os.environ.get("GONGGO_PROPOSAL_PR_ENABLED") == "1" else "0")
target.write_text(rendered)
PY
plutil -lint "${TARGET}"
launchctl bootout "gui/$(id -u)" "${TARGET}" 2>/dev/null || :
launchctl bootstrap "gui/$(id -u)" "${TARGET}"
