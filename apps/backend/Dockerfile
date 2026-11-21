# 业务后端镜像。构建上下文为仓库根：
#   docker build -f apps/backend/Dockerfile -t agentfridge-backend .
# 依赖来自 uv.lock 导出的带 hash 清单（apps/backend/deploy/cloud/requirements/backend.txt）。
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_DEFAULT_TIMEOUT=120 \
    PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple

COPY apps/backend/deploy/cloud/requirements/backend.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt

# 本地共享包各自安装；依赖已由上一步覆盖。
COPY packages/bridge-contracts /build/bridge-contracts
COPY packages/nutrition-core /build/nutrition-core
RUN pip install --no-deps /build/bridge-contracts /build/nutrition-core

COPY apps/backend /app
# alembic.ini 的 script_location 是 %(here)s/../sql/migrations/postgresql。
COPY apps/sql/migrations/postgresql /sql/migrations/postgresql
WORKDIR /app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3).read()"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
