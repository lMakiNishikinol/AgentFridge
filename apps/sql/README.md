# sql：MySQL 结构与数据库脚本

A 维护数据库相关源码、初始化和脱敏测试数据。MySQL 是既定数据库。2026-10-27 已建立 `migrations/` 初始迁移和 `local/` 测试库初始化；运行数据留在本地忽略目录或 Docker 数据卷，不放本目录。

## 放什么

- 结构与版本迁移、初始化脚本、必要的查询或维护脚本。
- 脱敏种子／测试数据，以及可重复执行条件和清理说明。
- 数据字典、约束与迁移影响的实现说明；正式接口文字仍集中在 docs。

表结构迁移的唯一来源为 `migrations/`，由 backend/alembic.ini 引用。进入 backend 执行 `uv run alembic upgrade head`，不维护第二套业务建表 SQL。`local/001_test_database.sql` 仅供 Docker 首次准备隔离测试库/权限，Windows ZIP 方式由本地脚本完成。SQLAlchemy 模型、连接与运行事务在 [backend](../backend/README.md)，命令和验证边界见[本地说明](../backend/docs/本地启动与联调.md)。

当前 head：`20261027_0002`，新增精确枚举 CHECK，不改写已推送的初始迁移。升级会先检查旧异常值并在任何 DDL 前拒绝该类数据；不会自动清洗或删除记录。[PR3 修复记录](../../docs/pr/PR3_后端对齐修复与前端待办_20261027.md)说明实际测试、逐表 DDL 与恢复限制。

脚本交付说明目标环境、顺序、是否幂等、数据影响、验证及恢复限制。未经实际执行，不能写“升级／回退已通过”。测试数据与真实家庭数据隔离，不上传真实备份、连接密码或私有图片信息。

测试版 SQL、个人查询、迁移实验也要先推送分支，再创建 PR；**只有 A 可以合并任何分支／PR**。无正式用途的试写脚本保留在 [rubbish 分支](../rubbish/README.md)。规则见 [CONTRIBUTING](../../CONTRIBUTING.md)。
