# backend：业务后端与设备接入

A 维护的 Python FastAPI 业务服务。2026-11-09 用户已确认数据库改为 PostgreSQL；切换记录见[数据库变更记录](../../docs/开发/开发与联调记录.md#postgres-migration)。基础脚手架沿 BE01—BE06，当前依赖为：Python 3.12、FastAPI、Uvicorn、Pydantic、同步 SQLAlchemy/Psycopg 3、Alembic、服务端 Cookie 会话、Argon2、结构化日志与 pytest/Ruff。当前没有接入真实 AgentArts 工作流。

## AgentArts 对话记忆（可选）

`AF_MEMORY_ENABLED=false` 为默认值；启用时还必须提供 `AF_MEMORY_SPACE_ID` 和
`AF_MEMORY_API_KEY`。后端不声明 `agentarts-sdk` 依赖，适配器仅在实际使用时惰性导入；
SDK 缺失或云端异常均按非权威辅助数据 fail-open，不影响聊天主流程。

当前已注册的 chat 路由只有历史读取与置顶，没有 W08 发送消息或模型回复调用点，
因此本轮只提供 `get_conversation_memory()` 可注入依赖，不伪造接线。后续应在 W08/聊天
worker 中于规划前调用 `last_k`/`search`，并在权威聊天消息与成功回复持久化后调用
`append`；Memory 不能替代 PostgreSQL 聊天记录、画像或业务事务。

## 本地启动

在本目录运行，完整配置和 Docker 替代方式见[本地启动说明](docs/PostgreSQL迁移与本地启动_20261109.md)。已有 `.env` 会保留，密码不显示在命令输出中。

```powershell
uv sync --locked
uv run python -m scripts.init_local_env
.\scripts\postgres_local.ps1 -Action Install
.\scripts\postgres_local.ps1 -Action Start
uv run alembic upgrade head
uv run python -m scripts.seed
uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000 --no-access-log
```

Windows ZIP PostgreSQL 17 仅在 `.local` 下安装和保存数据，不注册系统服务，监听 `127.0.0.1:5433`。关闭实例用 `.\scripts\postgres_local.ps1 -Action Stop`。有可用 Docker 引擎时可选 compose，二者不要同时占用同一端口。

默认本地 [Swagger UI](http://127.0.0.1:8000/docs)。账号名与随机密码在被 Git 忽略的 `.env` 的 `AF_SEED_ACCOUNT/AF_SEED_PASSWORD`；执行 seed 后才创建账号，不在源码保存真实密码。

## 已实现与后续范围

| 接口 | 规范 | 行为 |
| --- | --- | --- |
| GET `/healthz` | O01 | 进程存活，不连接云端 |
| GET `/readyz` | O02 | PostgreSQL 查询及 Alembic 版本检查 |
| POST `/api/v1/session` | W01 | 测试账号登录，来源检查与数据库限流，返回 CSRF token |
| GET `/api/v1/session` | W02 | 有效服务端会话与家庭摘要 |
| POST `/api/v1/session/logout` | W03 | Origin + CSRF、撤销会话、清理 Cookie，重复退出幂等 |
| GET `/api/v1/inventory` | W07 | 本家庭库存、全范围名称／分类筛选、到期／营养／图片与精度信息 |
| GET `/api/v1/tasks/{task_id}` | W09 | 授权任务查询，区分查询与原任务 request_id |
| GET `/api/v1/updates` | W13 | 原生 SSE，读取 PostgreSQL 已提交状态，有限连接与会话复查 |
| POST `/api/v1/inventory/{lot_id}/corrections` 及 `/photos` | 页面增量 | 已入库批次资料修正、照片证据、版本／幂等、库存调整流水 |
| GET `/api/v1/media/{photo_id}` | 页面增量 | Cookie 授权图片；本地适配，生产 OBS 未接入时 503 |
| GET `/api/v1/profile` | W12 | 家庭画像、默认／个性化、来源、待确认推测与默认参考 |
| GET `/api/v1/recipes`、`/{recipe_id}`、`/export` | 页面增量 | 真实历史、分页／详情及分页 JSON 导出 |
| POST `/api/v1/recipes/{recipe_id}/corrections`、`/feedback`、`/deletion` | 页面增量 | 纠错、状态反馈、软删除及审计；不自动计入摄入 |
| GET／POST `/api/v1/intakes`，GET `/summary`，POST `/{intake_id}/corrections`、`/deletion` | 页面增量 | 实际份量流水、冰箱外补录、全范围精确营养汇总及纠错 |
| GET `/api/v1/chat/conversations`、`/{agent}/{route_id}`，POST `/{agent}/{route_id}/pin` | 历史协调 | 家庭隔离、助手筛选、八位路由 ID、消息分页与版本置顶 |

2026-10-28 当前为 **24 个路径、26 个 method/path 操作**。SSE 推送 task.updated/inventory.updated/profile.updated/recipes.updated，结果仍按任务／快照查询，不承诺历史补发。完整字段及前端接线见[页面接口增量](../../docs/接口规范/接口规范_v0.1.md#web-pages)。

尚未实现 W04—W06、W08、W10—W11、T/R 云端映射、OBS、完整出入库事件写账、提案确认、worker 领取／执行及独立 scheduler。聊天历史和菜谱历史存储不会凭空生成已接受菜谱或模型回复；没有开放绕过审核的任意创建接口。这些功能仍属原方案，没有公开创建假任务或伪审核的接口。

## 检查与入口

```powershell
uv run ruff check --config pyproject.toml . ../sql/migrations/postgresql
uv run ruff format --check --config pyproject.toml . ../sql/migrations/postgresql
uv run pytest -q
uv run alembic check
uv run python -m scripts.export_openapi --check
```

pytest 的 PostgreSQL 用例清理 **AF_TEST_DATABASE_URL 指向且库名以 `_test` 结尾的隔离库**内脚手架表的数据，不要放入真实数据。无需 PostgreSQL 的检查可单独运行 `uv run pytest tests/test_foundation.py -q`。

[启动与联调](docs/PostgreSQL迁移与本地启动_20261109.md) · [实现与验证记录](docs/后端脚手架实现与验证_20261027.md) · [实现的 OpenAPI](docs/openapi_v0.1.json)

PR3 C01/C02 修复继续保留。旧数据库数据已完整导入并校验；原 MySQL 运行文件和 0001—0004 已退役至仓库外私有备份，当前只维护 PostgreSQL。业务 head 为 `20261109_pg_0001`，最新验证见[完整迁移记录](../../docs/开发/开发与联调记录.md#postgres-full-migration)。此前测试记录保留当时事实。

## 职责边界（包括后续业务实现）

2026-10-28 用户要求 Agent 完全不在本轮实现，仅保留接口。当前新增 [devices／vision 预留契约](../../docs/接口规范/跨业务通信契约_v0.2.md#vision-reservation)：没有事件 HTTP 路由、YOLO／识图模型调用或后台执行器，不增加已实现的 24 路径／26 操作。方案见[后端实施基线](../../docs/开发/AgentArts高代码部署与云地联动.md#backend-boundary)和[中转／MCP 细化建议](../../docs/方案/智能冰箱技术路线与创新建议_待确认.md#relay-options)；relay、connector、AgentArts 仍未实施。

- 用户、设备与云端工具鉴权；事件、补录、库存、提案、确认、健康与历史 API。
- Pydantic 校验、Service／Repository、SQLAlchemy 模型、事务、幂等与版本约束。
- 调用已发布 AgentArts 的 adapter、结果校验和受鉴权业务工具。
- 持久任务、worker、独立 scheduler、SSE 状态通知与失败恢复。
- A 负责的摄像头、候选检测、跟踪和事件上报代码，归入本模块的设备／边缘子目录；边缘程序与云端 API 可有不同运行环境，目录归属不表示运行在同一进程。
- 本模块对应的单元、接口和业务回归测试。

[sql](../sql/README.md) 集中保存数据库脚本和结构变更资料。当前业务迁移在 `apps/sql/migrations/postgresql`，本目录 `alembic.ini` 引用它，不在 API 启动时自动建表或升级。业务模型和数据库连接属于本模块。平台节点、提示词及知识资产属于 [agents](../agents/README.md)。

## 实现与交付

沿既定 PostgreSQL + FastAPI 路线实现，前端只调用用户 API，AgentArts 访问受鉴权工具，模型不直接执行 SQL。接口依据为 [v0.1](../../docs/接口规范/接口规范_v0.1.md)。本次 2026-11-09 数据库改动仅本地保存，不提交、推送或创建 PR；历史检查见[更新检查记录](../../docs/开发/开发与联调记录.md#backend-validation)。正式元数据只登记已有迁移的业务表，不自动登记桥接草稿表；当前 PostgreSQL 业务 head 为 `20261109_pg_0001`。

所有测试版、个人实现、实验及正式变更先推送任务分支再 PR；**只有 A 可以合并任何分支／PR**。A 的改动仍由 B 或 C 作为非作者复现和审查。云凭据、真实用户资料、数据库备份和私有图片链接不提交。详见 [CONTRIBUTING](../../CONTRIBUTING.md)。
