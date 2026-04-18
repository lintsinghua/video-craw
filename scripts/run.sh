#!/usr/bin/env bash
# 调用 fetch_audio.py 的统一入口；自动确保 venv 就绪，然后透传所有参数。
# 用法示例:
#   scripts/run.sh -c /path/to/config.yaml
#   scripts/run.sh -c /path/to/config.yaml --dry-run
#   scripts/run.sh -c /path/to/config.yaml --person "周杰伦" -v
set -euo pipefail

SKILL_DIR="$(cd "$(dirname "$0")/.." && pwd)"
VENV_DIR="$SKILL_DIR/.venv"

if [ ! -f "$VENV_DIR/.deps_installed" ]; then
  bash "$SKILL_DIR/scripts/setup.sh"
fi

# shellcheck disable=SC1091
source "$VENV_DIR/bin/activate"

# 把用户传给 -c / --config 的相对路径转为绝对路径（基于用户当前 cwd），
# 然后再 cd 到 SKILL_DIR，让 config 内的相对路径（如 ./downloads）落到 skill 子目录。
USER_CWD="$PWD"
ARGS=()
i=0
while [ $# -gt 0 ]; do
  case "$1" in
    -c|--config)
      cfg="$2"
      case "$cfg" in
        /*) ;; # 已是绝对路径
        *) cfg="$USER_CWD/$cfg" ;;
      esac
      ARGS+=("$1" "$cfg")
      shift 2
      ;;
    -c=*|--config=*)
      cfg="${1#*=}"
      case "$cfg" in
        /*) ;;
        *) cfg="$USER_CWD/$cfg" ;;
      esac
      ARGS+=("${1%%=*}=$cfg")
      shift
      ;;
    *)
      ARGS+=("$1")
      shift
      ;;
  esac
done

cd "$SKILL_DIR"
exec python fetch_audio.py "${ARGS[@]}"
