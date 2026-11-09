# relay：独立 PostgreSQL／MCP 中转

与 `apps/backend` 分离的 FastAPI／官方 MCP SDK 工程，拥有独立依赖、配置、数据库角色与 Alembic 链；共享 DTO 来自 `packages/bridge-contracts`，不导入手机业务 ORM。

数据库已切换 PostgreSQL 17 + Psycopg 3。按[PostgreSQL 本地说明](../backend/docs/PostgreSQL迁移与本地启动_20261109.md)准备数据库后，在本目录运行：

```powershell
uv sync --locked
uv run alembic upgrade head
uv run alembic check
uv run python -m pytest -q
uv run uvicorn relay_app.main:app --host 127.0.0.1 --port 8010 --no-access-log
```

迁移在 `apps/sql/migrations/relay_postgresql`，head `20261109_relay_pg_0001`；`/ready` 检查版本，不自动建表。生产要求 CA 并使用 verify-full。

现有 B01—B07 和 `/mcp` 为基础实现；真实 PostgreSQL 用例覆盖迁移匹配、领取响应恢复、并发单槽、空领取重放及凭据隔离。完整手机 connector、业务工具、公网部署和 AgentArts 兼容性仍未验收。中转不运行 Agent、YOLO 或识图模型。实际证据见[开发记录](../../docs/开发/开发与联调记录.md#postgres-migration)。
