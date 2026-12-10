#!/usr/bin/env bash
# 生成 AgentArts CLI 可用的自包含构建目录。
#
#   bash apps/agents/deploy/agentarts/prepare.sh <仓库根> <目标目录>
#
# CLI 以「当前目录」为构建上下文且只读当前目录下的 Dockerfile，
# 因此不能直接用仓库根的 apps/agents/Dockerfile。
set -eu

REPO=${1:-/opt/agentfridge/repo}
STAGE=${2:-/opt/agentarts/stage}

if [ ! -d "$REPO/apps/agents/src/fridge_agents" ]; then
  echo "找不到 $REPO/apps/agents/src/fridge_agents" >&2
  exit 1
fi

rm -rf "$STAGE"
mkdir -p "$STAGE/packages" "$STAGE/src" "$STAGE/data/nutrition"

cp -r "$REPO/packages/bridge-contracts" "$STAGE/packages/"
cp -r "$REPO/packages/nutrition-core" "$STAGE/packages/"
cp -r "$REPO/apps/agents/src/fridge_agents" "$STAGE/src/"
cp "$REPO/apps/agents/data/nutrition/fridge-common.catalog.json" "$STAGE/data/nutrition/"
cp "$REPO/apps/agents/deploy/agentarts/Dockerfile" "$STAGE/Dockerfile"
cp "$REPO/apps/agents/deploy/agentarts/requirements.txt" "$STAGE/requirements.txt"

find "$STAGE" -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null || true
find "$STAGE" -name "*.pyc" -delete 2>/dev/null || true

echo "stage ready: $STAGE"
du -sh "$STAGE"
