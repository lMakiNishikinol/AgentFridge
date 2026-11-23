# MCP 中转镜像。构建上下文为仓库根：
#   docker build -f apps/relay/Dockerfile -t agentfridge-relay .
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_DEFAULT_TIMEOUT=120 \
    PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple

COPY apps/backend/deploy/cloud/requirements/relay.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt

COPY packages/bridge-contracts /build/bridge-contracts
RUN pip install --no-deps /build/bridge-contracts

COPY apps/relay /app
COPY apps/sql/migrations/relay_postgresql /sql/migrations/relay_postgresql
WORKDIR /app
EXPOSE 8010
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8010/ready', timeout=3).read()"
CMD ["uvicorn", "relay_app.main:app", "--host", "0.0.0.0", "--port", "8010", "--no-access-log"]
