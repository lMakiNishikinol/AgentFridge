# AgentArts 高代码运行时镜像（CLI 构建上下文 = 本目录）。
#
# `agentarts launch --mode cloud` 只认当前目录的 Dockerfile，并把当前目录当作
# 构建上下文，所以这里使用 prepare.sh 生成的自包含目录结构，而不是仓库根上下文。
#
# 与平台模板保持一致的部分不要删：`DOCKER_CONTAINER=true`、非 root 的 appuser(1000)、
# `chmod -R a+rX /app`。少了这些，沙箱注册阶段会一直等不到容器就绪。
FROM python:3.12-slim

ENV DOCKER_CONTAINER=true \
    HUAWEICLOUD_SDK_REGION=cn-southwest-2 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_DEFAULT_TIMEOUT=120 \
    PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple \
    PYTHONPATH=/app/src \
    AGENTFRIDGE_WORKSPACE=/app \
    AGENTFRIDGE_RUNTIME_FACTORY=fridge_agents.deploy.factory:build \
    AGENTFRIDGE_CATALOG=data/nutrition/fridge-common.catalog.json \
    AGENTFRIDGE_CHECKPOINT_DIR=/tmp/checkpoints \
    AGENTFRIDGE_TOOL_STATE_DIR=/tmp/tool-state \
    AGENTFRIDGE_MEDIA_DIR=.local/media

RUN groupadd -g 1000 appuser && \
    useradd -u 1000 -g 1000 -m -s /bin/bash appuser

COPY requirements.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt

# 本地共享包按路径安装；依赖已由上一步覆盖。
COPY packages/bridge-contracts /build/bridge-contracts
COPY packages/nutrition-core /build/nutrition-core
RUN pip install --no-deps /build/bridge-contracts /build/nutrition-core

COPY src /app/src
COPY data /app/data

# 运行时无持久卷：检查点与工具登记落在 /tmp，重启即失效。
RUN mkdir -p /app/.local/media /tmp/checkpoints /tmp/tool-state && \
    chown -R appuser:appuser /app /tmp/checkpoints /tmp/tool-state && \
    chmod -R a+rX /app

WORKDIR /app
EXPOSE 8080
USER appuser
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import socket;socket.create_connection(('127.0.0.1',8080),3)" || exit 1
CMD ["python", "-m", "fridge_agents.orchestration.transport.serve"]
