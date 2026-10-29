# backend：业务后端与设备接入

A 维护的 Python FastAPI 业务服务。2026-10-27 已按用户确认的 BE01—BE06 建立本地脚手架：Python 3.12、FastAPI、Uvicorn、Pydantic、同步 SQLAlchemy/PyMySQL、Alembic、服务端 Cookie 会话、Argon2、结构化日志与 pytest/Ruff。当前没有接入真实 AgentArts 工作流。

## 本地启动

在本目录运行，完整配置和 Docker 替代方式见[本地启动说明](docs/本地启动与联调.md)。已有 `.env` 会保留，密码不显示在命令输出中。

```powershell
uv sync --locked
uv run python -m scripts.init_local_env
.\scripts\mysql_local.ps1 -Action Install
.\scripts\mysql_local.ps1 -Action Start
uv run alembic upgrade head
uv run python -m scripts.seed
uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000 --no-access-log
```

Windows ZIP MySQL 仅在 `.local` 下安装和保存数据，不注册系统服务，监听 `127.0.0.1:3307`。关闭实例用 `.\scripts\mysql_local.ps1 -Action Stop`。有可用 Docker 引擎时可选 compose，二者不要同时占用同一端口。

默认本地 [Swagger UI](http://127.0.0.1:8000/docs)。账号名与随机密码在被 Git 忽略的 `.env` 的 `AF_SEED_ACCOUNT/AF_SEED_PASSWORD`；执行 seed 后才创建账号，不在源码保存真实密码。

## 已实现与后续范围

| 接口 | 规范 | 行为 |
| --- | --- | --- |
| GET `/healthz` | O01 | 进程存活，不连接云端 |
| GET `/readyz` | O02 | MySQL 查询及 Alembic 版本检查 |
| POST `/api/v1/session` | W01 | 测试账号登录，来源检查与数据库限流，返回 CSRF token |
| GET `/api/v1/session` | W02 | 有效服务端会话与家庭摘要 |
| POST `/api/v1/session/logout` | W03 | Origin + CSRF、撤销会话、清理 Cookie，重复退出幂等 |
| GET `/api/v1/inventory` | W07 | 本家庭库存、全范围名称／分类筛选、到期／营养／图片与精度信息 |
| GET `/api/v1/tasks/{task_id}` | W09 | 授权任务查询，区分查询与原任务 request_id |
| GET `/api/v1/updates` | W13 | 原生 SSE，读取 MySQL 已提交状态，有限连接与会话复查 |
| POST `/api/v1/inventory/{lot_id}/corrections` 及 `/photos` | 页面增量 | 已入库批次资料修正、照片证据、版本／幂等、库存调整流水 |
| GET `/api/v1/media/{photo_id}` | 页面增量 | Cookie 授权图片；本地适配，生产 OBS 未接入时 503 |
| GET `/api/v1/profile` | W12 | 家庭画像、默认／个性化、来源、待确认推测与默认参考 |
| GET `/api/v1/recipes`、`/{recipe_id}`、`/export` | 页面增量 | 真实历史、分页／详情及分页 JSON 导出 |
| POST `/api/v1/recipes/{recipe_id}/corrections`、`/feedback`、`/deletion` | 页面增量 | 纠错、状态反馈、软删除及审计；不自动计入摄入 |
| GET／POST `/api/v1/intakes`，GET `/summary`，POST `/{intake_id}/corrections`、`/deletion` | 页面增量 | 实际份量流水、冰箱外补录、全范围精确营养汇总及纠错 |
| GET `/api/v1/chat/conversations`、`/{agent}/{route_id}`，POST `/{agent}/{route_id}/pin` | 历史协调 | 家庭隔离、助手筛选、八位路由 ID、消息分页与版本置顶 |

2026-10-28 当前为 **24 个路径、26 个 method/path 操作**。SSE 推送 task.updated/inventory.updated/profile.updated/recipes.updated，结果仍按任务／快照查询，不承诺历史补发。完整字段及前端接线见[页面接口增量](../../docs/接口规范/前端页面接口增量_20261028.md)。

尚未实现 W04—W06、W08、W10—W11、T/R 云端映射、OBS、完整出入库事件写账、提案确认、worker 领取／执行及独立 scheduler。聊天历史和菜谱历史存储不会凭空生成已接受菜谱或模型回复；没有开放绕过审核的任意创建接口。这些功能仍属原方案，没有公开创建假任务或伪审核的接口。

## 检查与入口

```powershell
uv run ruff check --config pyproject.toml . ../sql/migrations
uv run ruff format --check --config pyproject.toml . ../sql/migrations
uv run pytest -q
uv run alembic check
uv run python -m scripts.export_openapi --check
```

pytest 的 MySQL 用例清理 **AF_TEST_DATABASE_URL 指向且库名以 `_test` 结尾的隔离库**内脚手架表的数据，不要放入真实数据。无需 MySQL 的检查可单独运行 `uv run pytest tests/test_foundation.py -q`。

[启动与联调](docs/本地启动与联调.md) · [实现与验证记录](docs/后端脚手架实现与验证_20261027.md) · [实现的 OpenAPI](docs/openapi_v0.1.json)

PR3 C01/C02 修复继续保留，0001／0002 历史迁移未改写。当前 head 为 `20261028_0004`，本轮验证和边界见[页面后端实现记录](docs/前端页面后端实现与联调_20261028.md)。已有库执行 upgrade head 后重启自己的 API 进程；此前 42／60 项测试记录保留当时事实。

## 职责边界（包括后续业务实现）

2026-10-28 用户要求 Agent 完全不在本轮实现，仅保留接口。当前新增 [devices／vision 预留契约](../../docs/接口规范/YOLO与识图模型接口预留_20261028.md)：没有事件 HTTP 路由、YOLO／识图模型调用或后台执行器，不增加已实现的 24 路径／26 操作。方案见[后端实施基线](../../docs/方案/后端实现方案_已确认边界与实施基线_20261028.md)和[中转／MCP 细化建议](../../docs/方案/后端中转服务器与MCP实现细化_建议待确认_20261028.md)；relay、connector、AgentArts 仍未实施。

- 用户、设备与云端工具鉴权；事件、补录、库存、提案、确认、健康与历史 API。
- Pydantic 校验、Service／Repository、SQLAlchemy 模型、事务、幂等与版本约束。
- 调用已发布 AgentArts 的 adapter、结果校验和受鉴权业务工具。
- 持久任务、worker、独立 scheduler、SSE 状态通知与失败恢复。
- A 负责的摄像头、候选检测、跟踪和事件上报代码，归入本模块的设备／边缘子目录；边缘程序与云端 API 可有不同运行环境，目录归属不表示运行在同一进程。
- 本模块对应的单元、接口和业务回归测试。

[sql](../sql/README.md) 集中保存数据库脚本和结构变更资料。唯一迁移在 `apps/sql/migrations`，本目录 `alembic.ini` 引用它，不在 API 启动时自动建表或升级。业务模型和数据库连接属于本模块。平台节点、提示词及知识资产属于 [agents](../agents/README.md)。

## 实现与交付

沿既定 MySQL + FastAPI 路线实现，前端只调用用户 API，AgentArts 访问受鉴权工具，模型不直接执行 SQL。接口依据为 [v0.1](../../docs/接口规范/接口规范_v0.1.md)，本周顺序见 [一周日程](../../docs/开发/业务端MVP_一周日程.md)。此前搭建回合仅本地保存；本次 2026-10-29 用户已明确授权检查、修复、提交推送并创建 PR，见[更新检查记录](../../docs/开发/feature_backend_更新检查与修复_20261029.md)。正式元数据只登记已有迁移的业务表，不自动登记桥接草稿表；当前业务 head 仍为 `20261028_0004`。

所有测试版、个人实现、实验及正式变更先推送任务分支再 PR；**只有 A 可以合并任何分支／PR**。A 的改动仍由 B 或 C 作为非作者复现和审查。云凭据、真实用户资料、数据库备份和私有图片链接不提交。详见 [CONTRIBUTING](../../CONTRIBUTING.md)。
