#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

pkg update
pkg install -y python git openssh tmux cronie termux-api

python -m pip config set global.index-url https://pypi.tuna.tsinghua.edu.cn/simple
python -m pip config set global.trusted-host pypi.tuna.tsinghua.edu.cn

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$SCRIPT_DIR"

if [ -d packages/bridge-contracts ]; then
  BRIDGE_DIR=packages/bridge-contracts
else
  BRIDGE_DIR=../../../../packages/bridge-contracts
fi

# Termux 本身是 Android 应用级隔离环境；直接 editable 安装便于手机端更新源码，
# 避免 venv 复制解释器路径并增加存储与升级复杂度。
pip install -e "$BRIDGE_DIR"
pip install -e .

cat <<'EOF'

安装完成。后续可执行：
  1. 电脑传入批次：scp batch.json <termux-user>@<phone-ip>:~/batch.json
  2. 手机聚合：python -m night_local.cli --batch ~/batch.json --out ~/result.json
  3. 编辑定时任务：crontab -e
     0 2 * * * cd "$HOME/agentfridge-termux-bundle" && python -m night_local.cli --batch input.json --out result.json
  4. 启动 cron：crond

相机权限、后台保活和电池优化不属于本包范围。
EOF
