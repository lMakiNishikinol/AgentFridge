#!/usr/bin/env bash
# 生成 AgentArts 运行时环境变量清单（服务器侧执行）。
#
#   sudo bash scripts/make_runtime_env.sh [输出文件]
#
# 值全部取自部署侧 env 文件，不在这里重复写密钥：
#   env/rag.env         → 百炼/DeepSeek 密钥与地址、RAG 令牌
#   env/backend.env     → 家庭 ID、媒体服务令牌
#   env/runtime-mcp.env → MCP 端点与 grant 令牌（由 connector 部署时登记）
set -eu

BASE=${AGENTFRIDGE_HOME:-/opt/agentfridge}
OUT=${1:-$BASE/env/runtime.env}
PUBLIC=${PUBLIC_ORIGIN:-http://<SERVER_HOST>}
PUBLIC_HOST=${PUBLIC#*://}
PUBLIC_HOST=${PUBLIC_HOST%%/*}

read_env() {
  sudo grep -m1 "^$2=" "$1" | cut -d= -f2- | tr -d '\r'
}

BAILIAN_BASE_URL=$(read_env "$BASE/env/rag.env" BAILIAN_BASE_URL)
DASHSCOPE_API_KEY=$(read_env "$BASE/env/rag.env" DASHSCOPE_API_KEY)
DEEPSEEK_BASE_URL=$(read_env "$BASE/env/rag.env" DEEPSEEK_BASE_URL)
DEEPSEEK_MODEL=$(read_env "$BASE/env/rag.env" DEEPSEEK_MODEL)
DEEPSEEK_API_KEY=$(read_env "$BASE/env/rag.env" DEEPSEEK_API_KEY)
RAG_API_TOKEN=$(read_env "$BASE/env/rag.env" RAG_API_TOKEN)
# ④ 网页扩展端口：可选；缺失时运行时保持 disabled，不会伪造联网成功。
TAVILY_API_KEY=$(read_env "$BASE/env/rag.env" TAVILY_API_KEY 2>/dev/null || true)
HOUSEHOLD=$(read_env "$BASE/env/backend.env" AF_CONNECTOR_HOUSEHOLD_ID)
MEDIA_TOKEN=$(read_env "$BASE/env/backend.env" AF_SERVICE_MEDIA_TOKEN)
MCP_ENDPOINT=$(read_env "$BASE/env/runtime-mcp.env" AGENTFRIDGE_MCP_ENDPOINT)
MCP_TOKEN=$(read_env "$BASE/env/runtime-mcp.env" AGENTFRIDGE_MCP_TOKEN)
# 独立复核令牌：reviewer 角色 grant，供主图内联复核的 T05 使用。
REVIEW_MCP_TOKEN=$(read_env "$BASE/env/runtime-mcp.env" AGENTFRIDGE_REVIEW_MCP_TOKEN 2>/dev/null || true)
# ⑤ 写回令牌：night 角色 grant，供按批 T02→T04→T05→T07 使用。
NIGHT_MCP_TOKEN=$(read_env "$BASE/env/runtime-mcp.env" AGENTFRIDGE_NIGHT_MCP_TOKEN 2>/dev/null || true)
SERVICE_TOKEN=$(read_env "$BASE/env/backend.env" AF_CONNECTOR_BUSINESS_TOKEN)
# 运行时按前端「模型设置」取连接；与后端同一服务令牌。
SETTINGS_TOKEN=$(read_env "$BASE/env/backend.env" AF_SERVICE_MODEL_SETTINGS_TOKEN)

# 下面三个令牌缺任何一个都不会在运行时报错，只会静默降级（不复核 / 只提取不写回 / 首轮模型 401），
# 所以必须在生成阶段就失败：⑤ 写回与独立复核各用一套独立 grant（night / reviewer）。
if [ -z "$REVIEW_MCP_TOKEN" ]; then
  echo "错误：$BASE/env/runtime-mcp.env 缺少 AGENTFRIDGE_REVIEW_MCP_TOKEN" >&2
  echo "      独立复核依赖它；缺失会让主图内联复核的 T05 静默跳过，提案不带复核结论。" >&2
  exit 1
fi
if [ -z "$NIGHT_MCP_TOKEN" ]; then
  echo "错误：$BASE/env/runtime-mcp.env 缺少 AGENTFRIDGE_NIGHT_MCP_TOKEN" >&2
  echo "      ⑤ 写回依赖它；缺失会让 T02→T04→T05→T07 整条写回链静默降级为只提取不写回。" >&2
  exit 1
fi
if [ -z "$SETTINGS_TOKEN" ]; then
  echo "错误：$BASE/env/backend.env 缺少 AF_SERVICE_MODEL_SETTINGS_TOKEN" >&2
  echo "      模型设置接口要这个令牌；写空会让首轮模型调用直接 401。" >&2
  exit 1
fi

# ⑤ 写回默认真写；只有显式要求演练时才用外部变量改成 1（回执里会明说未写回）。
NIGHT_COMMIT_DRYRUN=${AGENTFRIDGE_NIGHT_COMMIT_DRYRUN:-0}

# 平台 IAM 已认证；容器若拿不到终端用户头，退回固定身份（单家庭 MVP）。
REGISTRY=$(printf '{"platform-iam":{"household_id":"%s","entries":["R01","R02","night","resume"]}}' "$HOUSEHOLD")

tmp=$(mktemp)
cat >"$tmp" <<EOF
AGENTFRIDGE_WORKSPACE=/app
AGENTFRIDGE_RUNTIME_FACTORY=fridge_agents.deploy.factory:build
AGENTFRIDGE_CATALOG=data/nutrition/fridge-common.catalog.json
AGENTFRIDGE_CHECKPOINT_DIR=/tmp/checkpoints
AGENTFRIDGE_TOOL_STATE_DIR=/tmp/tool-state
AGENTFRIDGE_BIND_HOST=0.0.0.0
AGENTFRIDGE_BIND_PORT=8080
AGENTFRIDGE_IDENTITY_FIELD=x-hw-agentgateway-user-id
AGENTFRIDGE_DEFAULT_IDENTITY=platform-iam
AGENTFRIDGE_DEV_REGISTRY=$REGISTRY
AGENTFRIDGE_MODEL_BASE_URL=$BAILIAN_BASE_URL
AGENTFRIDGE_MODEL_API_KEY=$DASHSCOPE_API_KEY
AGENTFRIDGE_VISION_MODEL=qwen3.8-flash
AGENTFRIDGE_MEDIA_DIR=.local/media
AGENTFRIDGE_MEDIA_HOSTS=$PUBLIC_HOST
AGENTFRIDGE_MEDIA_ALLOW_HTTP=1
AGENTFRIDGE_MEDIA_GRANT_URL=$PUBLIC
AGENTFRIDGE_MEDIA_SERVICE_TOKEN=$MEDIA_TOKEN
AGENTFRIDGE_MCP_ENDPOINT=$MCP_ENDPOINT
AGENTFRIDGE_MCP_TOKEN=$MCP_TOKEN
AGENTFRIDGE_REVIEW_MCP_TOKEN=$REVIEW_MCP_TOKEN
AGENTFRIDGE_MCP_PROTOCOL_VERSION=2025-06-18
AGENTFRIDGE_MCP_TIMEOUT=120
# night 用独立 night grant，端点/协议/超时与主 MCP 相同。
AGENTFRIDGE_NIGHT_MCP_ENDPOINT=$MCP_ENDPOINT
AGENTFRIDGE_NIGHT_MCP_TOKEN=$NIGHT_MCP_TOKEN
AGENTFRIDGE_NIGHT_MCP_PROTOCOL_VERSION=2025-06-18
AGENTFRIDGE_NIGHT_MCP_TIMEOUT=120
AGENTFRIDGE_RAG_URL=$PUBLIC/rag
AGENTFRIDGE_RAG_ALLOW_HTTP=1
# ④ 要的是候选池：关掉 relevance 闸门取 top-k，再由规划模型判可行与缺料。
AGENTFRIDGE_RECIPE_MIN_RELEVANCE=0
RAG_API_TOKEN=$RAG_API_TOKEN
# ④ 走 planning 正式装配（T01 + RAG + Tavily）；不再注入旧 MEAL_SERVICES。
TAVILY_API_KEY=$TAVILY_API_KEY
AGENTFRIDGE_HEALTH_ENABLED=1
AGENTFRIDGE_NIGHT_ENABLED=1
# ⑤ 证据批由后端真实表组装；写回默认真写，1 才演练（演练会在回执里明说未写回）。
AGENTFRIDGE_NIGHT_EVIDENCE_PROVIDER=fridge_agents.deploy.night_evidence:build_evidence_provider
AGENTFRIDGE_NIGHT_EVIDENCE_URL=$PUBLIC
AGENTFRIDGE_NIGHT_EVIDENCE_TOKEN=$SERVICE_TOKEN
AGENTFRIDGE_NIGHT_WINDOW_DAYS=7
AGENTFRIDGE_NIGHT_COMMIT_DRYRUN=$NIGHT_COMMIT_DRYRUN
AGENTFRIDGE_QUERY_ENABLED=1
AGENTFRIDGE_MODEL_SETTINGS_URL=$PUBLIC/api/v1/settings/models/runtime
AGENTFRIDGE_MODEL_SETTINGS_TOKEN=$SETTINGS_TOKEN
DEEPSEEK_BASE_URL=$DEEPSEEK_BASE_URL
DEEPSEEK_MODEL=$DEEPSEEK_MODEL
DEEPSEEK_API_KEY=$DEEPSEEK_API_KEY
DEEPSEEK_TIMEOUT=120
EOF

sudo install -m 600 -o root -g root "$tmp" "$OUT"
rm -f "$tmp"
echo "written:$OUT"
sudo sed -E 's/(TOKEN|API_KEY)=.*/\1=<hidden>/' "$OUT"
