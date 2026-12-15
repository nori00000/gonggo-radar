#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SOURCE="${ROOT}/launchd/com.gonggo-radar.feedback.plist"
TARGET="${HOME}/Library/LaunchAgents/com.gonggo-radar.feedback.plist"
mkdir -p "${HOME}/Library/LaunchAgents" "${HOME}/Library/Logs/gonggo-radar"
cp "${SOURCE}" "${TARGET}"
launchctl bootout "gui/$(id -u)" "${TARGET}" 2>/dev/null || :
launchctl bootstrap "gui/$(id -u)" "${TARGET}"
