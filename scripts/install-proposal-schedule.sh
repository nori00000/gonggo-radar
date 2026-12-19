#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OPERATING_ROOT="${GONGGO_OPERATING_ROOT:-${HOME}/projects/gonggo-radar}"
SOURCE="${ROOT}/launchd/com.gonggo-radar.proposal.plist"
TARGET="${HOME}/Library/LaunchAgents/com.gonggo-radar.proposal.plist"
if [[ ! -f "${OPERATING_ROOT}/scripts/proposal_job.sh" ]]; then
  echo "운영 경로에 scripts/proposal_job.sh가 없습니다: ${OPERATING_ROOT}" >&2
  exit 1
fi
mkdir -p "${HOME}/Library/LaunchAgents" "${HOME}/Library/Logs/gonggo-radar"
python3 - "${SOURCE}" "${TARGET}" "${OPERATING_ROOT}" "${HOME}" <<'PY'
from pathlib import Path
from sys import argv
from xml.sax.saxutils import escape

source, target, operating_root, home = map(Path, argv[1:])
rendered = source.read_text().replace("__GONGGO_ROOT__", escape(str(operating_root)))
rendered = rendered.replace("__GONGGO_HOME__", escape(str(home)))
target.write_text(rendered)
PY
plutil -lint "${TARGET}"
launchctl bootout "gui/$(id -u)" "${TARGET}" 2>/dev/null || :
launchctl bootstrap "gui/$(id -u)" "${TARGET}"
