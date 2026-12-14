# AgentFridge｜鲜知家庭智能冰箱

面向华为 ICT 中国创新赛赛题 2 的家庭食材与饮食助理。围着冰箱做五件事：记录取放、查食品与营养、规划一餐、处理剩菜、从行为里学偏好。智能体用 AgentArts 高代码运行时（Python + LangChain + LangGraph）编排，业务操作经 MCP 工具受控调用，业务事实与画像以 PostgreSQL 为准。

## 下载与快速部署

[Releases](https://github.com/lMakiNishikinol/AgentFridge/releases) 提供 Android APK、四个业务服务 Docker 镜像和快速部署包（compose、env 模板、加载脚本）。快速部署用法见包内 README 与下方“部署”一节。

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

## 关键边界

- **单家庭单冰箱**：当前实现只按一个家庭、一台冰箱处理；`household_id` 等字段保留在契约里，不做多租户分支。
- **模型只提案，程序定结果**：库存、营养、规则、版本与事务由 FastAPI 和数据库决定；模型负责抽取与建议。
- **YOLO 只筛候选**：边缘端决定「有东西在移动、交哪一张图」，食品身份交给云端视觉模型，未登记食品也能进流程。
- **接受是弱证据**：点过接受的菜谱不算制作或食用；夜间学习从实际行为记录推断，经独立复核与 T07 校验后写回。
- **证据与宣传分开**：实测数字标注样本与口径，未测的目标不写成已验证。

---

# 部署

按顺序完成四件事：本机跑通开发环境、云主机部署业务服务、发布 AgentArts 智能体镜像、安装手机 App。

**通用约定**：先把仓库克隆到任意位置并进入根目录，下文所有 `cd apps/xxx` 都相对这个根目录。

```bash
git clone https://github.com/lMakiNishikinol/AgentFridge.git
cd AgentFridge
```

## 0. 组件与依赖顺序

| 组成部分 | 跑在哪 | 作用 | 端口 |
| --- | --- | --- | --- |
| 前端静态站 | 浏览器 / Nginx | 登录、对话、库存、菜谱、画像页面 | 5173（开发）、443（线上） |
| backend（FastAPI） | 本机或云主机 | 会话、库存、任务、提案、画像、设备事件 | 8000 |
| relay + connector | 云主机 + 本机 | MCP 工具中转与回执 | 由 relay.env 配置 |
| PostgreSQL | 本机 5433 / 云主机容器 5432 | 业务事实与画像的唯一来源 | 5433 / 5432 |
| RAG（Milvus + FastAPI） | 本机 Docker / 云主机容器 | 菜谱与营养检索 | 8000（容器内） |
| agents（LangGraph） | 云主机 → AgentArts | ①—⑤ 子图与 R02 主图 | 由运行时暴露 |
| Android App | 手机 | 门区取流、事件上报 | 不监听 |

顺序：**数据库 → backend → relay/connector → RAG → agents 镜像 → App**。

## 1. 本机开发环境（Windows）

### 1.1 装工具

```powershell
winget install --id Python.Python.3.12 -e
winget install --id OpenJS.NodeJS.LTS -e
winget install --id Docker.DockerDesktop -e     # 可选；用本地 ZIP PostgreSQL 时不需要
powershell -c "irm https://astral.sh/uv/install.ps1 | iex"
```

验证：`python --version`（3.12.x）、`node --version`（22.x 或 24.x）、`npm --version`（≥10）、`uv --version`，装了 Docker 再验证 `docker version`。

### 1.2 起数据库和后端

```powershell
cd apps/backend
uv sync --locked
uv run python -m scripts.init_local_env          # 生成 .env，账号密码写在里面
.\scripts\postgres_local.ps1 -Action Install     # 首次：解压 PostgreSQL 17 到 .local
.\scripts\postgres_local.ps1 -Action Start       # 启动，监听 127.0.0.1:5433
uv run alembic upgrade head                      # 建表
uv run python -m scripts.seed                    # 建测试账号
uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000 --no-access-log
```

验证三件事：

1. 打开 <http://127.0.0.1:8000/healthz> 返回存活；
2. 打开 <http://127.0.0.1:8000/readyz> 返回就绪（它查 PostgreSQL 和 alembic 版本，失败说明迁移没做或端口不对）；
3. 打开 <http://127.0.0.1:8000/docs> 能看到 Swagger，说明路由注册正常。

账号在 `.env` 的 `AF_SEED_ACCOUNT` / `AF_SEED_PASSWORD` 里，执行过 `seed` 才有。关掉数据库：在 `apps/backend` 执行 `.\scripts\postgres_local.ps1 -Action Stop`。

### 1.3 起前端

```powershell
cd apps/frontend
npm ci
npm run dev
```

打开 <http://localhost:5173>。登录页可以点「进入界面预览」直接看页面，不连后端也不建会话；正式联调请用真实账号登录。常用检查：`npm run typecheck`、`npm run lint`、`npm test`、`npm run build`（产物在 `dist/`）。

### 1.4 智能体本地跑

```powershell
cd apps/agents
uv sync --locked
uv run pytest -q                         # 离线用例，不需要真实数据库
```

想单独看某个图，可用 `scripts/` 下的单帧、评测脚本。

### 1.5 RAG 本地跑

```powershell
cd apps/RAG
uv sync --locked --python 3.12
Copy-Item .env.example .env              # 填 DeepSeek / 百炼密钥
docker compose -p agentfridge-rag up -d  # Milvus standalone + etcd + MinIO
uv run recipe_rag stats                  # 看集合条数
```

注意：`recipe_rag` 的 stats/export/import 不能在 rag 服务运行时执行（Milvus Lite 是单进程文件锁），需要导出就先停服务。

## 2. 云主机部署（单机 Compose）

适用：1—2 vCPU、2 GB 以上内存的 Linux 主机，装好 Docker、Nginx，有域名和 HTTPS 证书。

### 2.1 准备部署目录

建一个空目录作为部署目录，把仓库克隆进去；compose 会把 `./repo` 作为构建上下文：

```bash
mkdir agentfridge-deploy && cd agentfridge-deploy
git clone https://github.com/lMakiNishikinol/AgentFridge.git repo
mkdir -p env && chmod 700 env
cp repo/apps/backend/deploy/cloud/env/compose.env.example env/compose.env
# 再按模板准备 backend.env、relay.env、rag.env
chmod 600 env/*.env
cp repo/apps/backend/deploy/cloud/compose.yaml .
cp repo/apps/backend/deploy/cloud/nginx.site.conf .
```

env 文件不进仓库，只放服务器，权限 600。此后所有 compose 命令都在这个部署目录执行。

### 2.2 三个必错点

1. **数据库主机名写 `postgres`**（compose 服务名），不要照抄本机的 `127.0.0.1:5433`。
2. **照片目录必须在卷里**：设 `AF_LOCAL_MEDIA_DIR=/data/media`（compose 已把 `backend_data` 挂到 `/data`），否则 `up -d --build` 重建镜像就丢图。
3. **RAG 用文件模式**：`RAG_MILVUS_URI=/data/af_rag.db`。写 `http://127.0.0.1:19530` 会让容器连自己的回环，起不来。

生产模式 `AF_ENV=production` 会强制 `AF_COOKIE_SECURE=true`，必须走 HTTPS，否则浏览器不保存 Cookie，登录表现为「登录成功又跳回登录页」。

### 2.3 确认数据卷

```bash
docker volume ls | grep postgres
# 没有就建（只有全新空库才需要）
docker volume create agentfridge-postgres_postgres_data
export AF_POSTGRES_VOLUME=agentfridge-postgres_postgres_data   # 卷名不同时用这个覆盖
```

卷名对不上时 `up` 会在卷解析阶段直接失败。

### 2.4 首次迁移

镜像只带迁移脚本、不会自动执行；不迁移的话 `/readyz` 和 relay `/ready` 恒 503。

```bash
docker compose --env-file ./env/compose.env run --rm backend alembic upgrade head
docker compose --env-file ./env/compose.env run --rm relay alembic upgrade head
```

### 2.5 启动与检查

```bash
docker compose --env-file ./env/compose.env up -d --build
docker compose ps
curl -fsS http://127.0.0.1:8000/healthz && echo OK
curl -fsS http://127.0.0.1:8000/readyz  && echo READY
curl -fsS http://127.0.0.1:8000/health/ready   # RAG 就绪
```

### 2.6 前端与 Nginx

```bash
cd repo/apps/frontend
npm ci && npm run build
```

把 `dist/` 上传到宿主机网页根目录（具体看 `nginx.site.conf` 里的 `root`），然后安装站点配置：`sudo nginx -t && sudo systemctl reload nginx`。站点需转发 `/api/`、`/mcp`、`/rag/`、`/v1/night/`，并用 certbot 或云厂商证书开 HTTPS。

### 2.7 备份与升级

```bash
docker compose --env-file ./env/compose.env exec -T postgres pg_dump -U postgres postgres > backup_$(date +%F).sql
cd repo && git pull && cd ..
docker compose --env-file ./env/compose.env run --rm backend alembic upgrade head
docker compose --env-file ./env/compose.env up -d --build
```

**永远不要执行 `docker compose down -v`**：`-v` 会删持久卷，数据一起没。

## 3. 发布 AgentArts 镜像

在目标运行时同架构的机器上构建并推送：

```bash
docker build -f apps/agents/Dockerfile -t registry.cn-<region>.myhuaweicloud.com/<org>/agentfridge-agents:<tag> .
docker push registry.cn-<region>.myhuaweicloud.com/<org>/agentfridge-agents:<tag>
```

记录源码提交号、依赖锁文件和镜像 digest，回滚时靠它们定位。

在 AgentArts 控制台建运行时：入口填 `fridge_agents.orchestration.transport.serve`，选镜像、架构、规格与鉴权；环境变量里配 relay/MCP 地址、RAG 地址、模型密钥，规划者与复核者用不同授权。**地址、令牌、grant 不进仓库。** 参考华为云[控制台部署](https://support.huaweicloud.com/highcode-agentarts/agentarts_10_031.html)、[Runtime SDK](https://support.huaweicloud.com/highcode-agentarts/agentarts_10_037.html)、[运行时调用](https://support.huaweicloud.com/highcode-agentarts/agentarts_10_130.html)。

验证三个入口各调一次：

```bash
curl -sS -X POST "$RUNTIME_URL/invoke" -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"contract_version":"r02-1","input":{"message":"今晚两个人吃，20 分钟，有鸡蛋和青菜"}}'
```

成功的判据是返回 `succeeded` 且有结构化 `RouteDecision`，不是 HTTP 200 就算过；返回 403 先查 grant 是否过期、工具授权是否覆盖。

## 4. 安装 Android App

先装好 JDK 17、Gradle 8.11.1、Android SDK Platform 35 与 Build Tools 35.0.0，把 `JAVA_HOME`、`ANDROID_HOME` 指到本机安装目录。

1. 构建：

```powershell
cd apps/android
gradle --no-daemon :app:assembleDebug
```

仓库未带 Gradle wrapper，使用本机安装的 Gradle 8.11.1；`gradle` 不在 PATH 时，用它安装目录下的 `gradle.bat` 完整路径执行同一任务。

产物在 `app/build/outputs/apk/debug/app-debug.apk`。

2. 安装并授权相机，导入 YOLOv8 ONNX（固定方形 NCHW、输出 `[1,84,N]`）。
3. 按实际机位「设置门区」上下界与方向，开始采集后配置固定。
4. 在「发送待上传事件」里填 `https://<域名>/api/v1/food-events` 和设备令牌。Debug 可用 HTTP，Release 必须 HTTPS。
5. 验证：录一段 ≥15 秒，界面分析帧计数持续增长；停止后导出会话，检查 `session.json` 的帧数与最大间隔、裁图 JPEG 的 SHA-256。

## 5. 常见故障对照表

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| `/readyz` 一直 503 | 没跑 alembic，或数据库主机名写成了 127.0.0.1 | 执行迁移；env 改 `postgres` |
| 登录成功又跳回登录页 | production + Secure Cookie 但站点是 http | 配 HTTPS |
| `up` 报卷不存在 | 换了主机/项目名，卷名不同 | `docker volume ls` 核对，用 `AF_POSTGRES_VOLUME` 覆盖 |
| RAG 容器起不来 | `RAG_MILVUS_URI` 写成了 http 地址 | 改文件路径 `/data/af_rag.db` |
| 重建后照片全丢 | 媒体目录落在镜像内 | 设 `AF_LOCAL_MEDIA_DIR=/data/media` |
| `recipe_rag stats` 报锁 | rag 服务正在运行 | 先停服务再执行 |
| App 上报 401 | 设备令牌过期或不属于该家庭 | 重新下发令牌，令牌不落盘 |
| 本机 5433 被占 | Docker compose 和 ZIP PostgreSQL 同时启动 | 二选一 |

上线前逐项确认：`.env` 权限 600 且密钥未进 Git；迁移已执行，`/readyz`、relay `/ready`、RAG `/health/ready` 全绿；Nginx 四条路由可用且 HTTPS 有效；AgentArts 三个入口各成功调用一次；App 上报拿到回执且重试不重复入账；备份与恢复跑通一次。

---

# 使用说明

面向家庭用户和验收同学。访问地址与账号由部署人提供。

## 登录

打开地址输入账号密码即可。登录后进入「主对话」，左上角切换页面。只想看界面，可在登录页点「进入界面预览」：用仓库样例数据展示页面，不连后端，改动只存在当前标签页，刷新即恢复。

## 主对话

最常用的入口，用一句话说清要求即可：

- 「冰箱里还有什么？」——读库存。
- 「今晚两个人吃，20 分钟，有鸡蛋和青菜」——出菜谱方案。
- 「这些菜热一下怎么弄」——复热处理。
- 「剩的米饭和鸡胸肉能改做什么」——剩菜改造。
- 「牛奶还有多久过期」——查批次与保存依据。
- 「这个酸奶多少卡」——营养换算。

**复合请求**：一句话里有几件事，系统会拆开逐项处理，最后汇总一条回复，例如「先看看冰箱，再给我个两个人的快手菜」。

**需要补答时**：缺人数、用餐时长、厨具、忌口这类会改变结果的条件时，系统先问一句，你在同一条对话里补上即可，原任务继续，不用重头说。

**提案确认**：给出方案后出现可选项卡片，看清材料和步骤再决定，点选后由后端按当前版本保存。浏览或接受菜谱不等于做过或吃过，不会自动扣库存。

## 冰箱库存

进入「冰箱」页。

- 顶部可按分类、到期情况筛选；卡片显示食材、数量、入库时间、到期提示。
- 点开卡片看批次详情与营养信息；数量、单位、日期可修改，保存后生效。
- 照片用于识别食材，保存期限还要看生熟、是否开封、存放方式。
- 缺料或需要补购的食材在方案里单独列出，不混进现有库存。

## 菜谱

进入「菜谱」页。

- 可按今日 / 近七天切换，查看推荐与历史。
- 点开任一条可看材料清单、步骤、缺料情况与推荐依据。
- 做完吃过以后，在详情里记录「已食用」或补录；只接受不入库、不出方案。
- 忌口与过敏作为硬条件先过滤，不满足的直接不进候选。

## 家庭健康 / 画像

进入「个人健康」页。

- 填写家庭人数、忌口、口味、用餐时间等。这些是家庭共用设置，不是某位成员的体检结论。
- **本餐要求 vs 长期设置**：「今晚少辣」只影响这一餐；「以后都少辣」先生成预览，你确认后才写入长期设置。
- 从对话里得来的长期变化都会先给预览；没有原话支持的字段不会自己填。
- 需要核对时可以再次打开预览，看每条变更对应哪句原话。

## 营养查询

在对话里给食品名称 + 标签信息 + 份量，例如「这盒酸奶 150 克，蛋白质多少」。有包装标签或可靠参考目录时按明确份量换算，并显示计量基准与出处；缺份量或缺来源时不硬算，会提示补充或说明无法给出精确值。

## 夜间学习（后台运行，无需操作）

系统按天读取已记录的行为，推断偏好候选，经独立复核后才写回，效果体现在后续推荐排序上。接受过一道菜只算弱证据，不会被当成「做过」或「吃过」；推断错了可以在画像页纠正并重新计算；明确设置的限制优先于任何推断。

## 手机 App（门区采集）

用于自动记录取放，不替代网页操作。

1. 打开 App，允许相机权限，导入 YOLOv8 模型。
2. 按实际机位「设置门区」，填上下界与方向。
3. 点「开始日常分析」，把手机固定在门框处；需要回放就选「开始分析与录像」。
4. 在「发送待上传事件」里填业务地址和设备令牌，可开启自动发送；断网保留队列，恢复后重试。
5. 没识别出来的食材，回到网页在库存页手动补充或拍照关联原事件。

## 常见问题

| 现象 | 可能原因 | 怎么办 |
| --- | --- | --- |
| 对话没有回复 | 后端或运行时未就绪 | 找部署同学看 `/readyz` 与运行时状态 |
| 反复追问同一个条件 | 上一轮答复没带人数/时长等关键项 | 直接补全「几个人、多久、有什么厨具」 |
| 方案里没有某道菜 | 库存、厨具或忌口把它筛掉了 | 在方案里看缺料与限制说明 |
| 营养显示不出精确值 | 缺份量或可靠来源 | 补充重量或包装信息 |
| 页面一直转圈 | 网络或会话过期 | 刷新；仍不行重新登录 |
| 手机上事件发送失败 | 令牌过期或地址写错 | 重新填令牌，确认用 HTTPS |
| 预览里改了刷新就没了 | 预览只用本地样例数据 | 属预期行为，正式使用请登录 |

## 一页速查

- 想问什么直接说，带人数、时间、食材最省事。
- 缺条件会被追问一次，补一句就够。
- 接受菜谱要自己点，系统不会替你决定。
- 库存、画像、菜谱三处数据互通，但只有你确认过的才写进正式记录。
- 长期设置一定先看预览再确认。

## 组件文档

[Android 构建与真机试跑](apps/android/README.md) · [前端规范与预览](apps/frontend/README.md) · [RAG 采集与检索](apps/RAG/README.md) · [云端 Compose 手册](apps/backend/deploy/cloud/README.md) · [协作规范](CONTRIBUTING.md)
