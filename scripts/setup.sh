#!/usr/bin/env bash
# 首次运行时为 video-craw skill 创建 venv 并安装依赖。
# 幂等：venv 已存在且依赖已装则秒退。
set -euo pipefail

SKILL_DIR="$(cd "$(dirname "$0")/.." && pwd)"
VENV_DIR="$SKILL_DIR/.venv"
REQ_FILE="$SKILL_DIR/requirements.txt"
STAMP="$VENV_DIR/.deps_installed"

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "[warn] 未检测到 ffmpeg，请先安装：" >&2
  echo "  macOS:  brew install ffmpeg" >&2
  echo "  Ubuntu: sudo apt install ffmpeg" >&2
fi

PY_BIN="${VIDEO_CRAW_PYTHON:-python3}"

if [ ! -d "$VENV_DIR" ]; then
  echo "[setup] 创建虚拟环境: $VENV_DIR"
  "$PY_BIN" -m venv "$VENV_DIR"
fi

# shellcheck disable=SC1091
source "$VENV_DIR/bin/activate"

REQ_HASH=$(shasum -a 256 "$REQ_FILE" | awk '{print $1}')
if [ ! -f "$STAMP" ] || [ "$(cat "$STAMP" 2>/dev/null)" != "$REQ_HASH" ]; then
  echo "[setup] 安装依赖 (pip install -r requirements.txt)"
  python -m pip install --upgrade pip >/dev/null
  python -m pip install -r "$REQ_FILE"
  echo "$REQ_HASH" > "$STAMP"
else
  echo "[setup] 依赖已是最新，跳过"
fi

echo "[setup] OK. venv: $VENV_DIR"
