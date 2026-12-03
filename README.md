# AgentFridge · 智能冰箱饮食助手

面向华为 ICT 创新赛第二赛题的三人项目，记录食物进出与库存，连接剩菜利用、菜谱规划、饮食偏好和健康管理。当前为两周智能体开发阶段。[智能体功能需求](docs/方案/智能体功能需求.md)

**状态（2026-11-24）：已有本地前后端工程，业务 OpenAPI 为 27 路径／29 操作（2026-10-29 记为 24／26，属当轮口径，现行值见[文档导航](docs/README.md)）。视觉 W04—W06 已注册并有单家庭、单冰箱的真实批次证据；AgentArts 运行时因账号工作空间未授权尚未创建，公网 MCP／connector 全链、真实联调与发布仍未验收。** 仓库：[lMakiNishikinol/AgentFridge](https://github.com/lMakiNishikinol/AgentFridge)。目录、草稿或方案存在不代表功能已经实现。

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
│   ├── agents/              # A/B/C 的云端高代码、图、提示词、映射与发布证据
│   ├── backend/             # FastAPI、adapter、worker、设备／视觉接入
│   ├── frontend/            # React / Vite 页面与 API client
│   ├── relay/               # 独立 MCP 中转工程草稿，不承担业务库存权威
│   ├── rubbish/             # main 仅留说明；试写代码保存在分支，不进入正式交付
│   ├── sql/                 # PostgreSQL 结构变更、初始化和脱敏测试脚本
│   └── store/               # 资料、来源索引及允许共享的小样本
├── packages/bridge-contracts/ # 共享桥接契约草稿
└── docs/
    ├── README.md            # 唯一文档导航，区分当前文档和历史记录
    ├── 方案/                # 智能体功能需求、待确认建议
    ├── 协作/                # GitHub 操作指南
    ├── 学习/                # B / C 的 AgentArts 学习与实施路线
    ├── 开发/                # 部署指南与联调记录
    ├── 接口规范/            # 已确认接口设计基线
    └── 归档/                # 固定 Git 提交的原稿索引
```

`agents` 保存既定云端 AgentArts 资产；业务服务和平台 adapter 在 backend，不增加一套独立 Agent Web 服务。`sql` 保存数据库相关源码，`store` 保存资料，运行中的业务数据与图片仍使用 PostgreSQL／OBS。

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
| 业务后端与数据库 | A：Python FastAPI、Pydantic、SQLAlchemy、Alembic、PostgreSQL |
| 网页前端 | A：React／Vite、SSE 状态通知 |
| 视觉与设备 | A：Python、OpenCV、轻量 YOLO、ByteTrack；YOLO 与运动／跟踪筛候选，云端视觉识别具体食品 |
| AgentArts 高代码 | Python＋LangChain／LangGraph，部署 AgentArts 运行时；A：主入口、协作开发与单体编排规划；B：①图像识别、②食品分析；C：③健康画像、④饮食建议、⑤夜间整合及独立复核 |
| 图片与后台任务 | OBS；独立 worker／scheduler、PostgreSQL 任务表 |

前端只调用用户 API，AgentArts 经公网 MCP 中转与本地 connector 调用受鉴权 T 工具，业务后端负责事务、权限、版本和用户确认，不实现 Agent。当前路线与部署步骤见[统一指南](docs/开发/AgentArts高代码部署与云地联动.md)；服务器存储、SDK 共同协议、授权和参数仍待确认。运行与测试说明按各工程当前文档读取。
