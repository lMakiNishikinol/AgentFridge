# AOCI 项目认知与使用

AOCI 为开发智能体保存随仓库版本化的系统认知：文件和数据表的职责、依赖、公开契约及修改时必须守住的约束。当前项目使用官方 AOCI-CODE v0.2.0-rc2；治理根为 AgentFridge Git 仓库。

## 入口与范围

正式资产由 AOCI 工具管理：仓库根的 aoci.txt 声明组成，aoci.meta.txt 定义字典和 FRAS 规则，aoci.code.txt 保存文件条目；启用数据库认知后另有 aoci.database.txt。不要手写工具状态、收据或 aligned 声明。

[试用索引](AOCI试用索引.md)保留有限范围的人工系统地图，不能替代正式 Whole-Index。正式索引是否完整、源码是否漂移、数据库证据是否当前，以实时 Guide 和 verify/check 的实际结果为准。安装诊断 Doctor 通过只表示环境可用。

本项目沿初始化时的 production 受管范围建设全量索引：逐项创作具有 index 角色的对象；测试资料、生成产物等按机器规则观察或排除，不将其冒充已逐项索引。机密配置、备份和业务行数据不进入认知资产。

AOCI 用于开发协作，与业务 PostgreSQL 的查询索引、菜谱 Milvus 检索分别维护。它不进入菜谱检索结果，不改变 AgentArts、MCP 中转及本地 connector 的业务职责。

## 日常使用

其他合作者从仓库根目录加载正式资产，跨机器安装、Codex MCP 登记和只读数据库复核步骤见 [团队接入说明](../../AOCI/团队接入.md)。仓库 `AOCI/` 是审阅交付副本，不能作为另一套正式运行根；其内容和历史对齐证明均须核对当前版本。

新对话先遵循仓库 AGENTS.md 和 aoci_rules。正式认知可用时通过 aoci_overview 完整交付并按实时合同确认；不完整时按 Guide 建设。压缩后按运行合同重新加载，少量搜索不能替代 Whole-Index。

修改业务对象后，完成适当验证，再调用 aoci_maintain。基于当前候选真实源码独立创作完整批次，通过 aoci_update_entry 原子提交；remaining 非零继续，repair_required 仅修明确 Finding，stopped 按真实写入与恢复证据处理。不要为消除待办而猜写、套模板、缩减覆盖或强制扫描重置基线。

需要检查状态时，以实际稳定二进制运行：

```powershell
$Aoci = 'C:/Users/yamatomaya/.local/share/aoci/0.2.0-rc2/aoci.exe'
$Repo = 'E:/workingland/huawei_ICT/AgentFridge'
& $Aoci --repo $Repo index agent guide --agent codex --json
& $Aoci --repo $Repo verify --json
& $Aoci --repo $Repo check --json
& $Aoci --repo $Repo ui --detach --json
```

面板只监听本机回环；访问令牌保留在本地运行状态，不写仓库。多人可并行读取证据与创作，由一个协调者完整提交当前机器批次，避免 CAS 版本冲突。

## 本机安装与宿主

官方 Windows amd64 发布包 v0.2.0-rc2，二进制报告 commit 51ca8c2286e7a3eff2fcedc22099951d43264494。安装采用官方 Basic 校验：发布包 SHA-256 与二进制身份；未声称完成 Cosign 发布者认证或全供应链验证。

发布包 SHA-256：a07fe6bc6476887ce411ebc58ed8633020e0ad964bf6303ddf608bee9787b2bc。

Codex 已登记用户级 aoci MCP，并在被忽略的 .codex/config.toml 中保留项目配置。二者使用本机宿主桥接脚本 C:/Users/yamatomaya/.local/share/aoci/agentfridge_host.py，由 apps/backend/.venv/Scripts/python.exe 运行，最终调用上述固定二进制。宿主脚本和本机路径不作为团队可移植配置提交；新机器需按官方安装步骤接入。

## PostgreSQL 结构证据

原配置的127.0.0.1:5433由另一个校园项目的 Docker 数据库占用。本轮保留该服务和原业务 .env，在127.0.0.1:5434启动 AgentFridge 既有 PostgreSQL17.11 数据目录，并设置 default_transaction_read_only=on。业务库 agentfridge 与独立 relay 库 agentfridge_relay 的 public 结构分别只读核对到26与8张表；不读取业务行、不初始化新库、不迁移、不修改密码。

5434实例仅供结构采集。原业务API仍使用自身 .env；AOCI可达不能证明API已连通或所有迁移已应用。关闭或恢复正常业务运行前须核对本项目数据目录、端口及只读启动参数，不操作校园项目容器。

桥接脚本从既有 backend/relay 环境文件读取连接串，在子进程内构造 AOCI_AGENTFRIDGE_BUSINESS_DSN 和 AOCI_AGENTFRIDGE_RELAY_DSN，改用专用端口并强制只读选项。密码不写入索引或 Codex 配置；AOCI_AGENTFRIDGE_LOCAL_PORT 可覆盖专用端口。

数据库认知采用官方 source → snapshot → baseline accept → cognition bootstrap → Guide/MCP 创作流程；配置只保存环境变量名，证据只含结构。后续 DDL 变化需重新采集并核对漂移，不能用 ORM 或迁移文件替代实际结构。

## 来源

[官方说明](https://github.com/aoci-spec/aoci-code/blob/v0.2.0-rc2/README.zh-CN.md) · [固定版本安装指南](https://github.com/aoci-spec/aoci-code/blob/v0.2.0-rc2/docs/install.md)。命令和合同以安装版本的实时工具返回为准。
