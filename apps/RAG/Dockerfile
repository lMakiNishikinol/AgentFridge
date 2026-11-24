# RAG 检索 API 镜像（Milvus Lite 本地文件模式，不跑 etcd/minio）。
# 构建上下文为仓库根：
#   docker build -f apps/RAG/Dockerfile -t agentfridge-rag .
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_DEFAULT_TIMEOUT=120 \
    PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple \
    RAG_MILVUS_URI=/data/af_rag.db \
    RAG_DATA_DIR=/data \
    PYTHONPATH=/app

COPY apps/backend/deploy/cloud/requirements/rag.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt

COPY packages/bridge-contracts /build/bridge-contracts
RUN pip install --no-deps /build/bridge-contracts

COPY apps/RAG/recipe_rag /app/recipe_rag
COPY apps/RAG/init_milvus.py /app/init_milvus.py

WORKDIR /app
EXPOSE 8092
CMD ["python", "-m", "recipe_rag", "serve", "--host", "0.0.0.0", "--port", "8092"]
