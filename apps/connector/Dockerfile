# 本地 connector 镜像。构建上下文为仓库根：
#   docker build -f apps/connector/Dockerfile -t agentfridge-connector .
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_DEFAULT_INDEX=https://mirrors.aliyun.com/pypi/simple \
    UV_INDEX_URL=https://mirrors.aliyun.com/pypi/simple

RUN pip install --no-cache-dir --index-url https://mirrors.aliyun.com/pypi/simple uv

# 保持与仓库一致的相对布局，uv.lock 里的 path 依赖 ../../packages/bridge-contracts 才能解析
WORKDIR /src
COPY packages/bridge-contracts /src/packages/bridge-contracts
COPY apps/connector /src/apps/connector

WORKDIR /src/apps/connector
# 本机直连 files.pythonhosted.org 只有约 12KB/s，构建期把 lock 里的下载地址换到阿里云镜像；
# 仓库里的 uv.lock 不动，uv 仍按 lock 里的 sha256 逐个校验。
RUN sed -i 's#https://files.pythonhosted.org/#https://mirrors.aliyun.com/pypi/#' uv.lock \
    && uv sync --frozen --no-dev

# 直接用 venv 的解释器运行，CMD 保持 python 调用形式
ENV PATH="/src/apps/connector/.venv/bin:$PATH"
CMD ["python", "-m", "connector_app"]
