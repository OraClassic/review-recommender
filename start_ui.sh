#!/usr/bin/env bash
# 체험단 스카우트 웹 UI 실행 (macOS·Linux)
#   ./start_ui.sh                  → http://127.0.0.1:8765 자동 오픈
#   ./start_ui.sh --host 0.0.0.0   → 같은 Wi-Fi 스마트폰에서도 접속
#   ./start_ui.sh --no-browser --port 18765
set -euo pipefail
cd "$(dirname "$0")"

if command -v python3 >/dev/null 2>&1; then
  PY=python3
elif command -v python >/dev/null 2>&1; then
  PY=python
else
  echo "Python 3 가 필요합니다. https://www.python.org/downloads/ 에서 설치하세요." >&2
  exit 1
fi

exec "$PY" web_ui.py "$@"
