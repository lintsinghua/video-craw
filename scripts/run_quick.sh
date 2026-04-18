#!/usr/bin/env bash
# quick_fetch.py 的封装：自动确保 venv，再透传所有参数给 quick_fetch.py
set -euo pipefail

SKILL_DIR="$(cd "$(dirname "$0")/.." && pwd)"
VENV_DIR="$SKILL_DIR/.venv"

if [ ! -f "$VENV_DIR/.deps_installed" ]; then
  bash "$SKILL_DIR/scripts/setup.sh"
fi

# shellcheck disable=SC1091
source "$VENV_DIR/bin/activate"

# 不切目录：让 --output ./xxx 等相对路径相对用户的 cwd 解析
exec python "$SKILL_DIR/scripts/quick_fetch.py" "$@"
