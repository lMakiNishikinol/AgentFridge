# AgentArts 高代码运行时镜像。
# 构建须与目标运行时同架构：docker buildx build --platform linux/arm64 -f apps/agents/Dockerfile .
FROM python:3.12-slim

WORKDIR /app

# 本地共享包先装，避免 agents 的构建依赖它们。
COPY packages/bridge-contracts /build/bridge-contracts
COPY packages/nutrition-core /build/nutrition-core
RUN pip install --no-cache-dir --no-deps /build/bridge-contracts /build/nutrition-core

COPY apps/agents/requirements.lock.txt /build/agents/requirements.lock.txt
RUN pip install --no-cache-dir -r /build/agents/requirements.lock.txt agentarts-sdk==0.1.10

# 代码与 data/ 同目录安装：AGENTFRIDGE_WORKSPACE=/app 时 catalog 相对路径成立。
COPY apps/agents /app
RUN pip install --no-cache-dir --no-deps /app

RUN useradd --create-home --uid 10001 app \
    && mkdir -p /data/checkpoints /data/tool-state /app/.local/media \
    && chown -R app:app /app/.local /data

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    AGENTFRIDGE_WORKSPACE=/app \
    AGENTFRIDGE_RUNTIME_FACTORY=fridge_agents.deploy.factory:build \
    AGENTFRIDGE_CATALOG=data/nutrition/fridge-common.catalog.json \
    AGENTFRIDGE_CHECKPOINT_DIR=/data/checkpoints \
    AGENTFRIDGE_TOOL_STATE_DIR=/data/tool-state \
    AGENTFRIDGE_MEDIA_DIR=.local/media

# 非 root：/data 为持久卷挂载点，/app/.local 为工作区内的可写临时区。
USER app

EXPOSE 8080

# 探活走 SDK 的 /invocations 入口；SDK 实际路径与端口在发布前用真实镜像核对一次。
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/', timeout=3).read()"

CMD ["python", "-m", "fridge_agents.orchestration.serve"]
