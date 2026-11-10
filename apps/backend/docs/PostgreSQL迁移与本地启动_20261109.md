# PostgreSQL 迁移与本地启动

> 2026-11-09：已完成 PostgreSQL 代码切换与旧数据导入。开发库 6 条、测试库 7 条记录逐表验证一致，两份迁移后备份已实际恢复校验。项目内旧数据库运行文件及迁移已退役；仓库外私有备份保留。真实模型和公网部署不在本轮范围。

## 1. 准备配置和数据库

在 `E:\workingland\huawei_ICT\AgentFridge\apps\backend` 运行：

```powershell
uv sync --locked
uv run python -m scripts.init_local_env
```

使用 Python 3.12、PostgreSQL 17、SQLAlchemy/Psycopg 3、Alembic。`.env.example` 仅占位；生成的 `.env` 被 Git 忽略，不要输出或分享。初始化工具现在仅支持 PostgreSQL，已有配置原样保留；不再包含旧数据库切换或安装逻辑。

默认 PostgreSQL 为 `127.0.0.1:5433`，DSN 为 `postgresql+psycopg://账号:密码@主机:端口/数据库`。首次生成时可传 `--port`。已有其他 PostgreSQL 时直接配置自己的空开发库／隔离测试库，无需运行以下数据库管理脚本。

### Windows ZIP（本机验证方式）

```powershell
.\scripts\postgres_local.ps1 -Action Install
.\scripts\postgres_local.ps1 -Action Start
.\scripts\postgres_local.ps1 -Action Status
```

Install 使用 [EDB 官方二进制入口](https://www.enterprisedb.com/download-postgresql-binaries)提供的 HTTPS 地址，固定 17.11-5 ZIP，约 364 MiB；检查归档 CRC 和解压路径，不声称完成发布者签名校验。安装与数据分别保存在 `.local/postgres-17.11-5`、`.local/postgres-data`，不注册系统服务、不修改 PATH。Start 使用 UTF-8、C locale、SCRAM-SHA-256、回环监听；不会重置既有密码或清库。

```powershell
.\scripts\postgres_local.ps1 -Action Stop
```

正常停止保留数据。项目内已移除旧数据库程序、数据目录、安装包、初始化及迁移脚本，当前只维护 PostgreSQL。

### Docker Compose

需要已运行的 Docker 引擎，和 ZIP 方式二选一：

```powershell
docker compose up -d --wait
uv run python -m scripts.provision_postgres
```

使用 `postgres:17`、独立 `postgres_data` 卷、回环端口。`docker compose stop` 保留数据。当前机器使用 ZIP 验证，未运行 Docker 容器。

Provision 只创建本项目数据库和普通角色，不修改已有密码或接管其他所有者的数据库。业务 `agentfridge`／`agentfridge_test` 与中转 `agentfridge_relay`／`agentfridge_relay_test` 使用不同角色；撤销数据库 PUBLIC 权限。`POSTGRES_PASSWORD` 仅用于本地初始化，业务 DSN 使用非超级用户。

## 2. 业务迁移与启动

```powershell
uv run alembic upgrade head
uv run alembic current
uv run alembic check
uv run python -m scripts.seed
uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000 --no-access-log
```

业务迁移目录 `apps/sql/migrations/postgresql`，head `20261109_pg_0001`，包含现有页面表和约束。未实现的 bridge 草稿表继续排除于正式业务 metadata。API 启动不建表、不自动迁移。seed 使用私有 `.env` 中的本地账号和密码，重复运行不重置密码；生产禁止 seed。

原 0001—0004 及旧脚本已归档至仓库外私有备份，不在当前迁移树内。已将旧 DATETIME 按原项目 UTC 语义转为 TIMESTAMPTZ，保留 ID、关联、密码哈希、会话、限流、JSON 与 Decimal 语义。原业务库为空的库存／菜谱／图片等表迁入后仍为空，未插入示例业务数据。downgrade 会删表，只用于隔离测试库。

导入工具为 `scripts.database_snapshot`：读取不依赖旧驱动的私有类型化快照。`inspect` 输出表计数和内容摘要，`verify --snapshot 私有文件` 核对完整内容；`import` 还必须提供备份后记录的 `--expected-target-digest`，目标发生变化时拒绝覆盖。整批导入、外键约束和导入后比对在同一事务中完成，出错全部回滚。不要对已迁移的数据重复执行测试库清理测试；pytest 会重置 `_test` 库。

迁移与备份位置、数据条数及清理限制见[完整迁移记录](../../../docs/开发/开发与联调记录.md#postgres-full-migration)。旧 MySQL 正常停机；递归删除被工具自动审查阻止，原文件已移至仓库外备份区而非物理擦除。

## 3. 数据与并发语义

- 时间使用 TIMESTAMPTZ(6)，拒绝无时区输入并返回 UTC；数量保留 Numeric 精度。
- 标识与凭据使用 C 排序规则，枚举精确匹配；页面名称搜索使用 ILIKE 并转义用户通配符。
- 读事务保留 REPEATABLE READ 快照；持家庭锁的业务写事务用 READ COMMITTED，按家庭→幂等→业务行的顺序锁定。
- 登录限流使用 ON CONFLICT DO UPDATE RETURNING；纯数据库事务遇到 SQLSTATE 40001／40P01 时有界重试，不重放包含文件操作的业务 handler。
- 连接池设置 UTC、语句和锁等待超时；配置 `AF_DB_SSL_CA` 时使用 verify-full。生产仍需 HTTPS、Secure Cookie 和证书。

实现依据：[SQLAlchemy PostgreSQL／Psycopg 支持](https://docs.sqlalchemy.org/en/20/dialects/postgresql.html#module-sqlalchemy.dialects.postgresql.psycopg)、[PostgreSQL 时间类型](https://www.postgresql.org/docs/17/datatype-datetime.html)、[Psycopg 事务管理](https://www.psycopg.org/psycopg3/docs/basic/transactions.html)。读写隔离级别的拆分是本项目为保持快照和幂等行为所作的实现选择。

## 4. 独立中转

在 `apps/relay` 运行：

```powershell
uv sync --locked
uv run alembic upgrade head
uv run alembic check
uv run python -m pytest -q
uv run uvicorn relay_app.main:app --host 127.0.0.1 --port 8010 --no-access-log
```

中转拥有独立 `.env`、账号、依赖和 `apps/sql/migrations/relay_postgresql` 迁移链，head `20261109_relay_pg_0001`，版本表 `relay_alembic_version`。本地初始化工具在 relay 配置不存在时生成它。健康接口为 `/health`／`/ready`。生产数据库要求 CA，连接用 verify-full。中转只保存授权、命令和交付事实，不复制业务库存权威。

## 5. 验证与前端

在 backend 执行：

```powershell
uv run ruff check . ../sql/migrations/postgresql
uv run ruff format --check . ../sql/migrations/postgresql
uv run python -m pytest -q
uv run python -m scripts.export_openapi --check
```

测试只清理 `_test` 后缀隔离库，不放真实资料。前端继续通过 Vite 代理访问 `/api/v1`，Origin、Cookie／CSRF、Idempotency-Key 和 HTTP 字段不变，无需增加数据库驱动。模型、Agent、YOLO、手机 connector 和真实公网链路的实现状态分别记载，不因数据库切换而视为完成。

本轮证据见[开发与联调记录](../../../docs/开发/开发与联调记录.md#postgres-migration)。当前基础设施按任务分支和 PR 交付，共同基线的离线发布检查见开发记录。
