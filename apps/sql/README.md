# sql：PostgreSQL 迁移与数据库脚本

当前仅维护 PostgreSQL。业务数据迁移和迁移后备份恢复验证已完成；旧数据库运行文件和旧迁移已退役至仓库外私有备份。

| 服务 | 当前迁移目录 | 当前 head | 版本表 |
| --- | --- | --- | --- |
| 本地业务 backend | `migrations/postgresql` | `20261109_pg_0001` | `alembic_version` |
| 独立 relay 中转 | `migrations/relay_postgresql` | `20261109_relay_pg_0001` | `relay_alembic_version` |

分别从 backend／relay 执行 Alembic，各自只发现对应链。应用启动不建表、不迁移，数据库及账号分离。业务基线只登记已实现的页面表，bridge 草稿继续排除。

开发库 6 条、测试库 7 条源记录已保留原 ID、密码哈希、版本和关系导入。所有 15 张业务表逐表计数及内容摘要一致；两份迁移后 PostgreSQL 备份均已实际恢复到临时库并验证。初始化只生成 PostgreSQL 配置，不再提供旧驱动兼容路径。

运行数据、私有快照、密码、SQL 导出及备份不进入本目录。唯一表结构来源为上述迁移；数据导入／校验工具为 backend 的 `scripts.database_snapshot`，要求明确目标摘要以防覆盖并发变更。降级迁移会删表，不能作为数据恢复方案。完整步骤见[启动说明](../backend/docs/PostgreSQL迁移与本地启动_20261109.md)，实际结果及清理限制见[完整迁移记录](../../docs/开发/开发与联调记录.md#postgres-full-migration)。

本轮仅本地处理，未提交、推送或创建 PR。
