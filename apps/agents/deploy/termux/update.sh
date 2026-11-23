#!/data/data/com.termux/files/usr/bin/bash
# Termux 自动热更新：读 manifest → 比对版本 → 校验 sha256 → 原子替换（可回滚）
# 用法：./update.sh            # 有新版则更新
#       ./update.sh --check    # 只检查
#       ./update.sh --auto     # 定时任务用，静默写日志
#       ./update.sh --rollback # 回滚到上一版本
set -u

ENV_FILE="$HOME/.agentfridge/agentfridge.env"
[ -f "$ENV_FILE" ] && . "$ENV_FILE"
: "${AF_MANIFEST_URL:=http://111.231.89.95/download/termux/manifest.json}"
: "${AF_TERMUX_DIR:=$HOME/agentfridge}"
export AF_MANIFEST_URL AF_TERMUX_DIR

LOG_DIR="$HOME/.agentfridge"
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/update.log"

MODE="update"
for arg in "$@"; do
  case "$arg" in
    --check) MODE="check" ;;
    --auto) MODE="auto" ;;
    --rollback) MODE="rollback" ;;
  esac
done

cd "$AF_TERMUX_DIR" 2>/dev/null || { echo "未找到安装目录 $AF_TERMUX_DIR，请先运行 install.sh"; exit 1; }

run() {
  if [ "$MODE" = "check" ]; then
    python -m night_local.update --check-only
  elif [ "$MODE" = "rollback" ]; then
    python -m night_local.update --rollback
  else
    python -m night_local.update
  fi
}

if [ "$MODE" = "auto" ]; then
  {
    echo "=== $(date '+%F %T') 自动更新 ==="
    run
  } >> "$LOG" 2>&1
else
  run
fi
