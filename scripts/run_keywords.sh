#!/usr/bin/env bash
# fetch_keywords.py 的封装：自动确保 venv，把 -f / --file / -o / --output / --cookies-* 的相对路径
# 基于用户当前 cwd 解析为绝对路径，再调用 Python 脚本。
set -euo pipefail

SKILL_DIR="$(cd "$(dirname "$0")/.." && pwd)"
VENV_DIR="$SKILL_DIR/.venv"

if [ ! -f "$VENV_DIR/.deps_installed" ]; then
  bash "$SKILL_DIR/scripts/setup.sh"
fi

# shellcheck disable=SC1091
source "$VENV_DIR/bin/activate"

USER_CWD="$PWD"
abs() {
  case "$1" in
    /*) printf '%s' "$1" ;;
    *)  printf '%s/%s' "$USER_CWD" "$1" ;;
  esac
}

ARGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    -f|--file|-o|--output|--cookies-youtube|--cookies-bilibili)
      ARGS+=("$1" "$(abs "$2")")
      shift 2
      ;;
    -f=*|--file=*|-o=*|--output=*|--cookies-youtube=*|--cookies-bilibili=*)
      key="${1%%=*}"
      val="${1#*=}"
      ARGS+=("$key=$(abs "$val")")
      shift
      ;;
    *)
      ARGS+=("$1")
      shift
      ;;
  esac
done

exec python "$SKILL_DIR/scripts/fetch_keywords.py" "${ARGS[@]}"
