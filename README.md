# AgentFridge · 智能冰箱饮食助手

面向华为 ICT 创新赛第二赛题的三人项目：记录食物进出与库存，连接剩菜利用、菜谱规划、饮食偏好和健康管理。完整 F01—F12 范围见[技术栈与功能摘要](docs/方案/智能冰箱技术栈与功能_精简版.md)，已确认约束见[固定实施方案](docs/方案/智能冰箱项目实施方案_六周.md)。

**状态（2026-10-29）：已有本地前后端工程，业务 OpenAPI 为 24 路径／26 操作；视觉为契约预留。正式路线已改为 AgentArts 高代码云端部署，MCP 中转／connector、云端发布和全链验收仍需实际证据。** 仓库：[lMakiNishikinol/AgentFridge](https://github.com/lMakiNishikinol/AgentFridge)。目录、草稿或方案存在不代表功能已经实现。

## 从这里开始

- 开发前先读[正式协作规范](CONTRIBUTING.md)，再按[三人 GitHub 操作指南](docs/协作/GitHub操作指南_三人协作.md)操作。
- 查任务、接口、学习路线和资料说明，统一进入[文档导航](docs/README.md)。
- 查代码／资产放置位置，进入 [apps 说明](apps/README.md)及各目录 README。

## 目录结构

```text
AgentFridge/
├── README.md
├── CONTRIBUTING.md          # 正式协作规范
├── apps/
│   ├── agents/              # B/C 的云端高代码、图、提示词、映射与发布证据
│   ├── backend/             # FastAPI、adapter、worker、设备／视觉接入
│   ├── frontend/            # React / Vite 页面与 API client
│   ├── relay/               # 独立 MCP 中转工程草稿，不承担业务库存权威
│   ├── rubbish/             # main 仅留说明；试写代码保存在分支，不进入正式交付
│   ├── sql/                 # MySQL 结构变更、初始化和脱敏测试脚本
│   └── store/               # 资料、来源索引及允许共享的小样本
├── packages/bridge-contracts/ # 共享桥接契约草稿
└── docs/
    ├── README.md            # 唯一文档导航，区分当前文档和历史记录
    ├── 方案/                # 固定方案、功能摘要、待确认建议
    ├── 协作/                # GitHub 操作指南
    ├── 学习/                # B / C 的 AgentArts 学习与实施路线
    ├── 开发/                # 实施日程与后续实际运行说明
    ├── 接口规范/            # 已确认接口设计基线
    └── 归档/                # 已完成的检查和历史确认记录，不作为当前操作入口
```

`agents` 保存既定云端 AgentArts 资产；业务服务和平台 adapter 在 backend，不增加一套独立 Agent Web 服务。`sql` 保存数据库相关源码，`store` 保存资料，运行中的业务数据与图片仍使用 MySQL／OBS。

## 提交、审查与合并

**所有内容先提交并推送任务分支，再创建 PR。测试版本、个人开发／个人产出、实验性内容、rubbish、SQL、资料和文档都适用，不得直接推送 main。**

- **只有 A（用户／项目负责人、仓库所有者）可以合并任何分支或 PR，包括合入非 main 分支。B/C 可以提交、推送、讨论和 Review，不可以合并或启用自动合并。**
- A 自己的 PR 仍由 B 或 C 非作者审查；最终由 A 使用 Squash and merge 合入 main。
- rubbish 代码只在独立分支保存，用标明“不合并”的 Draft PR 留痕；main 只保留目录说明。可用成果另开正式 PR，不整包带入废弃代码。
- 需要跨分支同步或解决合并冲突时，由 A 执行合并，作者配合确认内容。B/C 可正常 Clone、Fetch 和快进同步同一分支；出现分叉先停下沟通。
- Git 合并、后端部署、AgentArts 发布和真实联调分别记录；未执行的验证、模拟结果如实标注。

这些是正式团队规则；GitHub 远端权限与保护设置尚未按本次要求配置或验证，不能将文档声明视为平台已强制拦截。

## 技术栈与分工

| 层次 | 技术／负责人 |
| --- | --- |
| 业务后端与数据库 | A：Python FastAPI、Pydantic、SQLAlchemy、Alembic、MySQL |
| 网页前端 | A：React／Vite、SSE 状态通知 |
| 视觉与设备 | A：Python、OpenCV、轻量 YOLO、ByteTrack；YOLO 与运动／跟踪筛候选，云端视觉识别具体食品 |
| AgentArts 高代码 | Python＋LangChain／LangGraph，部署 AgentArts 运行时；B：识图、菜谱、入口与发布；C：知识、健康、夜间记忆、复核与评测 |
| 图片与后台任务 | OBS；独立 worker／scheduler、MySQL 任务表 |

前端只调用用户 API，AgentArts 经公网 MCP 中转与本地 connector 调用受鉴权 T 工具，业务后端负责事务、权限、版本和用户确认，不实现 Agent。当前路线与部署步骤见[统一指南](docs/开发/AgentArts高代码部署与云地联动.md)；服务器存储、SDK 共同协议、授权和参数仍按 RE01 待确认。运行与测试说明按各工程当前文档读取。

## 周期与文档状态

三人每人每周 20h，前三周完成 MVP，每人 60h（54h 任务 + 6h 缓冲）；后三周另计同等容量，用于扩充、独立评测与比赛交付，六周合计 360 人时。学习、实现、文档、审查、联调及缓冲都计入预算。

暂按 2026-10-24 开工、2026-11-13 MVP、2026-12-04 六周结束，属于开工假设，正式比赛提交节点另核对。N01—N06 与 G01—G06 已批准；本次用户明确的目录及提交／合并规则已生效，此前 G07—G12 补充建议仍单列[待确认](docs/方案/智能冰箱技术路线与创新建议_待确认.md)。条件预案仅按原触发条件执行，不能据此默认为取消功能。
