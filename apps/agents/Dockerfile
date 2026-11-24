FROM python:3.12-slim
WORKDIR /app
COPY packages/bridge-contracts /build/bridge-contracts
COPY packages/nutrition-core /build/nutrition-core
RUN pip install --no-cache-dir --no-deps /build/bridge-contracts /build/nutrition-core
COPY apps/agents/requirements.lock.txt /build/agents/requirements.lock.txt
RUN pip install --no-cache-dir -r /build/agents/requirements.lock.txt agentarts-sdk==0.1.10
COPY apps/agents /build/agents
RUN pip install --no-cache-dir --no-deps /build/agents
ENV PYTHONUNBUFFERED=1
CMD ["python", "-m", "fridge_agents.orchestration.transport.serve"]
