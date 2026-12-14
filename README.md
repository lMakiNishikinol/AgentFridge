# AgentFridge｜鲜知家庭智能冰箱

面向华为 ICT 中国创新赛赛题 2 的家庭食材与饮食助理。围着冰箱做五件事：记录取放、查食品与营养、规划一餐、处理剩菜、从行为里学偏好。智能体用 AgentArts 高代码运行时（Python + LangChain + LangGraph）编排，业务操作经 MCP 工具受控调用，业务事实与画像以 PostgreSQL 为准。

在线体验：<http://111.231.89.95/login>

## 快速开始

三条路径，按需要选：

- **只想看页面**：`apps/frontend` 里 `npm ci && npm run dev`，打开 <http://localhost:5173>，登录页点「进入界面预览」。
- **本地全链路开发**：起 PostgreSQL 与 backend → 起前端 → 跑 agents 与 RAG。
- **线上部署**：云主机 Docker Compose + AgentArts 镜像 + Android App。

逐条命令、验证方式和故障对照见部署文档（见文末）。

## 系统组成

| 子系统 | 技术 / 职责 |
| --- | --- |
| 智能体 | Python、LangChain、LangGraph；R02 主图与 ①—⑤ 子图，分页信号、独立复核、MCP 工具协作。部署在华为云 AgentArts 高代码运行时。 |
| 知识与业务数据 | Milvus 菜谱与营养检索；PostgreSQL 保存库存批次、家庭画像、对话任务、提案与实际行为。 |
| 业务服务 | FastAPI、Pydantic、SQLAlchemy、Alembic；权限、确定性规则、版本校验、事务与用户确认。 |
| Web 页面 | React 19、Vite、Tailwind CSS、React Router、TanStack Query；Nginx 提供静态页与反向代理。 |
| 手机端 | Android / Kotlin、CameraX、ONNX Runtime；门区取流、YOLO 候选跟踪、裁图与上报队列。 |

## 目录

```
apps/
  agents/        智能体源码：vision ①、analysis ②、planning ③④、night ⑤、orchestration 主图
  backend/       FastAPI 业务服务、设备接入、迁移与部署编排（deploy/cloud）
  frontend/      React 页面
  android/       门区采集 App
  RAG/           菜谱与营养检索服务
  relay/         MCP 中转
  sql/           数据库迁移脚本
packages/
  bridge-contracts/  跨业务契约快照
```

## 部署顺序

系统分三块：**云端业务服务 → AgentArts 运行时的智能体镜像 → Android App**。顺序不能反：数据库、backend、relay、RAG 先就绪，运行时才连得上；App 最后指向已通的事件接口。

1. **业务与数据**：Linux 主机装 Docker 与 Nginx，准备 `compose.env`、`backend.env`、`relay.env`、`rag.env`（密钥只放服务器，权限 600）。确认 PostgreSQL 卷存在，backend 连 `postgres` 服务名，媒体目录指向持久卷，RAG 用 `RAG_MILVUS_URI=/data/af_rag.db`。
2. **首次迁移**：镜像不会自动建表，先跑 `alembic upgrade head`（backend 与 relay 各一次），否则 `/readyz` 恒 503。
3. **起服务**：`docker compose --env-file ./env/compose.env up -d --build`，确认 `/readyz`、relay `/ready`、RAG `/health/ready` 全绿。
4. **前端与证书**：构建 `apps/frontend` 产物放到 `/var/www/agentfridge`，Nginx 转发 `/api/`、`/mcp`、`/rag/`、`/v1/night/`，开 HTTPS。生产模式强制 Secure Cookie，走 HTTP 会登录不进去。
5. **智能体镜像**：在目标架构机器上构建 `apps/agents/Dockerfile`，入口 `fridge_agents.orchestration.transport.serve`，推 SWR 后在 AgentArts 控制台建运行时，分别验证 R02、R01、night 三个入口。
6. **App**：按 [Android 指南](apps/android/README.md) 构建安装，授予相机、导入 YOLOv8 ONNX、设置门区、填小程序地址与设备令牌。

> 不要执行 `docker compose down -v`：`-v` 会删持久卷。卷名、TLS 与备份细节见 [单机 Compose 手册](apps/backend/deploy/cloud/README.md)。

## 使用

1. 打开 Web 登录页，进「冰箱」维护食材批次与到期信息。
2. 在主对话说明人数、时长、忌口或厨具；缺条件会补问一次，补答后原任务继续。
3. 候选方案看一下材料与步骤再选择；接受菜谱不等于做过或吃过。
4. 剩菜要说清楚「复热原菜」还是「改做新菜」，系统会先核对批次与保存状态。
5. 长期设置（比如「以后都少辣」）先生成预览，确认后才写入画像。
6. 手机采集的事件在业务页查看识别结果，不确定时人工补充并关联原事件。

## 关键边界

- **单家庭单冰箱**：当前实现只按一个家庭、一台冰箱处理；`household_id` 等字段保留在契约里，不做多租户分支。
- **模型只提案，程序定结果**：库存、营养、规则、版本与事务由 FastAPI 和数据库决定；模型负责抽取与建议。
- **YOLO 只筛候选**：边缘端决定「有东西在移动、交哪一张图」，食品身份交给云端视觉模型，未登记食品也能进流程。
- **接受是弱证据**：点过接受的菜谱不算制作或食用；夜间学习从实际行为记录推断，经独立复核与 T07 校验后写回。
- **证据与宣传分开**：实测数字标注样本与口径，未测的目标不写成已验证。

## 文档

提交与交付文档放在 `docs/提交/`（该目录不进 Git，随部署包单独提供）：

- 《部署文档》：本机开发、云主机 Compose、AgentArts 发布、Android 安装、故障对照。
- 《使用文档》：登录、对话、补问、库存、菜谱、画像、营养、App 采集。
- 《作品信息收集表》：赛题提交表格。

代码内的组件说明：[Android 构建与真机试跑](apps/android/README.md) · [前端规范与预览](apps/frontend/README.md) · [RAG 采集与检索](apps/RAG/README.md) · [云端 Compose 手册](apps/backend/deploy/cloud/README.md) · [协作规范](CONTRIBUTING.md)。

## 许可与致谢

赛题作品，未指定开源许可；仓库内引用的第三方库遵循各自许可证。
