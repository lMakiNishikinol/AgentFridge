#!/usr/bin/env bash
# 把 AgentArts 运行时切到当前代码并同步全部环境变量。
#
#   sudo bash scripts/deploy_agentarts.sh <runtime.env> <tag>
#
# 为什么不用 `agentarts launch` 自己的构建：CLI 会用自己的 Dockerfile 模板，模板里的
# pip 走 pypi 直连，本项目服务器到 files.pythonhosted.org 基本不通（实测 ~12KB/s），
# 构建必然失败。这里改为构建仓库自带的 Dockerfile → 用 SWR SDK 取临时登录凭据推送 →
# `launch --skip-build`，与手工步骤等价且可重跑。
set -eu

ENV_FILE=${1:?用法: deploy_agentarts.sh <runtime.env> <tag>}
TAG=${2:?缺少镜像 tag}
STAGE=${AGENTARTS_STAGE:-/opt/agentarts/stage}
REPO=${AGENTARTS_REPO:-/opt/agentfridge/repo}
CLI=${AGENTARTS_CLI:-/opt/agentarts/venv/bin/agentarts}
PY=${AGENTARTS_PY:-/opt/agentarts/venv/bin/python}
ORG=${AGENTARTS_SWR_ORG:-agentarts-cnso2-dbe4693f-org}
REPO_NAME=${AGENTARTS_SWR_REPO:-agentfridge}
AGENT=${AGENTARTS_AGENT:-agentfridge}
REGION=${AGENTARTS_REGION:-cn-southwest-2}
IMAGE="swr.${REGION}.myhuaweicloud.com/${ORG}/${REPO_NAME}:${TAG}"

export HUAWEICLOUD_SDK_AK=$(sudo grep ^HUAWEICLOUD_SDK_AK= /opt/agentfridge/env/backend.env | cut -d= -f2- | tr -d '\r')
export HUAWEICLOUD_SDK_SK=$(sudo grep ^HUAWEICLOUD_SDK_SK= /opt/agentfridge/env/backend.env | cut -d= -f2- | tr -d '\r')
export AGENTARTS_REGION=$REGION

# 1) 构建镜像（自包含目录：CLI 只认当前目录的 Dockerfile）
#    运行时 arch=arm64（create_agent 时固定，SDK 改不了），所以必须交叉构建 arm64；
#    buildx 用 docker driver 走本机镜像库，先把臂版基础镜像拉到本地可避开 docker.io 超时。
bash "$REPO/apps/agents/deploy/agentarts/prepare.sh" "$REPO" "$STAGE"
sudo chown -R ubuntu:ubuntu "$STAGE"
sudo docker buildx use default >/dev/null 2>&1 || true
sudo docker buildx build --platform linux/arm64 -f "$STAGE/Dockerfile" \
  -t "agentfridge:${TAG}" --load "$STAGE"

# 2) SWR 登录（临时凭据由 SDK 生成，AK/SK 不上命令行）
"$PY" - "$IMAGE" <<'PY'
import subprocess, sys
from agentarts.sdk.service.swr_client import SWRClient
image = sys.argv[1]
server, user, password = SWRClient("cn-southwest-2").create_swr_secret()
if not user or not password:
    raise SystemExit("SWR 凭据获取失败")
subprocess.run(["sudo", "docker", "login", "-u", user, "-p", password, server], check=True, capture_output=True)
subprocess.run(["sudo", "docker", "tag", f"agentfridge:{image.rsplit(':', 1)[1]}", image], check=True)
subprocess.run(["sudo", "docker", "push", image], check=True)
print("pushed", image)
PY

# 3) 环境变量：按清单逐条写入（同键覆盖）
cd "$STAGE"
# prepare.sh 会重建 stage 目录（含 CLI 配置），所以整份配置必须在这一步重新写齐。
"$CLI" config --name "$AGENT" --entrypoint "fridge_agents.orchestration.transport.serve:main" \
  --region "$REGION" --dependency-file requirements.txt \
  --swr-org "$ORG" --swr-repo "$REPO_NAME" </dev/null
while IFS= read -r line; do
  case "$line" in ''|\#*) continue ;; esac
  key=${line%%=*}
  value=${line#*=}
  [ -n "$key" ] || continue
  "$CLI" config set-env "$key" "$value" >/dev/null
  echo "set $key (${#value} chars)"
done < <(sudo cat "$ENV_FILE")

# 4) 指向已推送镜像并更新运行时
"$CLI" config set runtime.artifact_source.url "$IMAGE"
"$CLI" launch --agent "$AGENT" --mode cloud --skip-build
