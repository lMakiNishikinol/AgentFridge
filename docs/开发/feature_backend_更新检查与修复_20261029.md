# feature/backend 更新检查与修复

> 2026-10-29，北京时间。用户明确要求检查测试本次更新、修复 Bug 并提交 PR。本记录对应分支起点 `15b6b359320417358c57ff43e1a9ae43c1b9b0c1` 及其后的本次修复；最终提交以 PR head 为准。未增加产品功能、部署路线或工时预算，RE01 等待确认项仍待确认。

## 1. 检查范围与结论

本次检查 `feature/backend` 相对 `main` 的更新，覆盖业务后端、前端库存读取与 SSE、共享桥接协议和中转草稿边界。分支原更新包含 201 个文件，既有代码和文档均已提交；开始检查时工作区与暂存区为空。

修复后，后端 **127 项**、前端 **43 项**、中转边界 **6 项**测试通过，共 **176 项**；另通过真实浏览器登录、库存展示、两标签页 SSE 更新和退出同步。Ruff、前端 Lint、类型检查、生产构建、业务迁移差异及两个 Schema 快照检查均通过。

这些结果证明的是本地业务和列明的边界，不表示 AgentArts、完整 relay／connector、手机或生产部署已经验收。

## 2. 已修复的问题

| 编号 | 修复前现象／依据 | 本次修复 | 回归证据 |
| --- | --- | --- | --- |
| B01 | 后端 pyproject 已声明本地 bridge-contracts 和直接 cryptography 依赖，uv.lock 未同步；所有 `uv run --locked` 被阻止 | 按现有声明更新锁文件，未新增 Agent／模型 SDK | backend `uv lock --check` 及锁定环境测试可执行 |
| B02 | app.db.models 自动导入 7 张桥接草稿表，正式业务迁移只有 0001—0004，模型与已建表不一致 | 从正式元数据登记中移除草稿导入，保留草稿源码，未补建未确认表或改写迁移 | 独立进程导入旧草稿可重现 7 个 add_table 差异；正式元数据与真实测试库表集相等，alembic check 无差异 |
| B03 | 库存修正和识图 DTO 接受空格／制表符作为已知数量的单位；库存请求实际返回 200 并写入无效单位 | 单位统一去除首尾空白，空白值拒绝；null 继续表示未知 | 真实 MySQL 修正返回 422，原数量／单位／版本不变；识图参数和合法单位清理测试 |
| B04 | 前端读取 W07 后主动丢弃后端已提供的日期、照片、营养、备注与长期标记，并忽略已有风险 | 映射现有接口增量，保留精确时刻、仅日期与未知；显示风险待核对，不伪造到期时间 | DTO 回归；真实页面显示到期、0 kcal／未知蛋白质、用户备注与独立风险提示 |
| B05 | 后端已发 recipes.updated，前端未监听，当前菜谱／摄入视图缓存无法因该通知失效 | 复用唯一 SSE 连接，增加既有事件及当前身份查询失效 | QueryClient 回归：当前身份失效、其他家庭与库存缓存不受影响 |
| B06 | 中转边界用 UTF-8 解码 HTTP 头；畸形 Host 解析异常返回 500 | 使用 ASGI 标准 Header 解码，畸形 Host 返回 400 HOST_REJECTED | 原始 ASGI 字节头与 TestClient Host 边界测试 |
| B07 | 中转租约凭据含非 ASCII 字符时 compare_digest 抛 TypeError | 比较前拒绝不符合字符集的租约凭据，返回既有 403 LEASE_INVALID | 租约检查单元测试；数据库访问使用替身，未声称真实命令交付通过 |
| B08 | 共享 JSON DTO 接受嵌套 NaN／Infinity，后续严格 JSON 摘要无法序列化 | 在共享模型校验阶段拒绝非有限数值 | NaN、正／负 Infinity 三项嵌套数据回归 |

同时按现有 Ruff 规则整理草稿导入、格式和 FastAPI 依赖标注，补充共享包 Python 缓存忽略规则。协议业务字段、路由数量和迁移 head 没有变化。

## 3. 实际测试记录

| 检查 | 结果与范围 |
| --- | --- |
| 后端原用例基线 | MySQL 启动、锁文件和元数据问题处理后，原 121 项通过 |
| 新增业务回归 | `tests/test_backend_update_regressions.py` 6 项通过；修复前单位相关 5 项失败 |
| 后端最终全量 | `uv run --locked python -m pytest -q --tb=short --maxfail=1`：127 passed，79.68s；真实 MySQL、Uvicorn/TCP 与历史迁移测试均执行 |
| 前端最终全量 | `npm test`：43 passed；新增 2 项在修复前失败，修复后通过 |
| 中转边界 | `uv run --locked python -m pytest -q --tb=short --maxfail=1`：6 passed，1.50s；仅原始 ASGI／TestClient、DTO 和带数据库替身的凭据边界 |
| 锁文件 | backend／relay 的 `uv lock --check` 通过；relay 使用已有环境和已声明依赖 |
| Python 静态检查 | backend／共享迁移／relay／bridge-contracts 的 Ruff check 和 format --check 通过，111 个 Python 文件格式一致 |
| 前端工程检查 | `npm run lint`、TypeScript、Vite 生产构建通过 |
| 业务迁移 | alembic check：No new upgrade operations detected；未增加或重写 SQL migration |
| OpenAPI | export_openapi --check 一致，业务仍为 24 个路径／26 个操作 |
| 视觉预留 Schema | export_integration_contracts --check 一致；仍为 DTO／禁用接口，没有新增实际接收路由 |

首轮全量测试中工作区 MySQL 未启动，产生 75 个连接类 setup error；这属于环境未就绪，不计为 75 个业务 Bug。之后启动工作区实例再完成上述真实回归，没有切换 SQLite、跳过 MySQL 或把失败写成通过。

## 4. 浏览器与代理实测

使用 Playwright CLI 的独立浏览器会话，Vite 5173 将 `/api` 代理到临时 Uvicorn 8001。API 仅连接隔离 `_test` 数据库，临时家庭与测试账号由本轮创建，没有读取或输出开发账号密码。

1. 访问登录页，真实 POST session 登录成功后进入应用。
2. 打开 `/fridge`，显示真实测试批次：数量、保存时间、明确到期时间、保存风险待核对、0 kcal 与未知蛋白质；展开后可见用户备注。
3. 同一身份打开第二个冰箱标签页。独立 Python 进程提交批次名称和 inventory_version 更新后，两页均自动显示新名称，没有点击刷新。
4. 从第一页退出，两页均进入登录页。未将断线直接伪装为登录失败；注销后的会话检查返回 401 属于预期。
5. 登录后库存页未出现控制台运行错误。截图、快照和临时脚本保存在 backend/.local，不进入提交。

浏览器／临时 API／Vite 已结束，临时家庭、用户、批次和会话已清理；工作区 MySQL 原本停止，本次测试结束后恢复停止状态。现有开发库、.env、密码和其他端口进程未修改。

## 5. 交接与边界

- 本次只修复现有代码，不实现 Agent、模型、相机、YOLO、W04 受理、T/R 调用或完整 connector。
- relay 仍为未完整交付的草稿：尚无提交的 relay 初始迁移，未验收独立数据库、命令持久化／恢复、手机连接器或真实 MCP／AgentArts 链路。边界用例通过不能替代上述验证。
- 前端库存读取修复不等于库存编辑、菜谱历史／摄入、画像细分和聊天历史已全部接线；原明确抛 PendingContractError 的适配器未改成假成功。
- RE01 的存储、SDK 共同协议、授权／HMAC 租约和参数仍待确认；格式整理、锁文件与错误处理修复不代表这些建议获批。
- 无生产部署、云资源／平台资产变更、硬件采购或 8h／FPS 测试。后端与前端原有历史验证数字保留当时含义。
- 按用户本次明确授权提交并推送 `feature/backend`，PR 使用已确认正文结构；独立 Issue 未提供，不编造编号。非作者批准、合并和部署仍是后续独立动作，仅 A 可以合并。

## 6. 复现命令

先按 [后端启动说明](../../apps/backend/docs/本地启动与联调.md) 配置隔离测试库并启动工作区 MySQL；不要将真实资料保存在 `_test` 库。

```powershell
# apps/backend
uv sync --locked
uv run --locked python -m pytest -q --tb=short --maxfail=1
uv run --locked alembic check
uv run --locked python -m scripts.export_openapi --check
uv run --locked python -m scripts.export_integration_contracts --check

# apps/frontend
npm ci
npm run lint
npm test
npm run build

# apps/relay：仅原型边界测试，不需要 relay 数据库或云端凭据
uv sync --locked
uv run --locked python -m pytest -q --tb=short --maxfail=1
```
