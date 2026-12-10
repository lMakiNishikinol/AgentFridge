# AgentArts 上云与云服务器部署记录

2026-11-21 首次部署，2026-11-23 存储能力判定，2026-11-24 归档进仓库。

本文只记录**实际执行过**的操作与结果。代码位置说明：部署编排（compose、nginx、requirements）在 `apps/backend/deploy/cloud/`，随 [PR #45](https://github.com/lMakiNishikinol/AgentFridge/pull/45) 合入 `main`；AgentArts 运行时装配（工厂、鉴权、模型 HTTP 化、媒体下载）在分支 `feat/a-agentarts-deploy-20261121`，**尚未合入 `main`**。引用前先核对所在分支。

状态用三态表达：**已部署**＝进程/资源已创建并可通过探针；**已验证**＝有真实调用与返回；**未验证**＝只有代码或计划。

## 1. 结果速览

| 项 | 状态 | 证据 |
| --- | --- | --- |
| SWR 组织与镜像推送 | 已部署 | `swr.cn-southwest-2.myhuaweicloud.com/agentarts-cnso2-dbe4693f-org/agentfridge:v1`，digest `sha256:30fc7e20f0b77667f2b775becd6dd9eef9558d0e02f4fffe1ffa4d7f3bf9fc78` |
| AgentArts 运行时创建 | **失败** | `AgentArts.00000144 Current user is unassigned, access denied`（HTTP 403） |
| 腾讯云业务系统（CVM） | 已部署 | 四容器 + 宿主 nginx，`http://<SERVER_HOST>/` 返回 200，页面标题 `AgentFridge` |
| MCP 中转 relay | 已部署 | 容器内 8010，`/ready` 200；`/mcp` 未对公网暴露 |
| RAG 检索 API | 已验证 | 8092；`/v1/recipes/search` 返回真实菜谱，`/v1/nutrition/search` 命中 `china_cdc_fct_405` score 0.64 |
| PostgreSQL 迁移 | 已验证 | 26 张业务表；中转库 8 张表；dump 上传前后 SHA-256 一致 |
| HTTPS／域名 | **未做** | 仅 80 端口，`AF_ENV=local`、`AF_COOKIE_SECURE=false` |
| 华为云 ↔ 腾讯云跨云链路 | 未验证 | 出网、鉴权、Trace 均未联调 |

运行时未创建的原因是账号侧身份未分配工作空间，不是代码或网络问题。解阻塞三种做法：主账号在 AgentArts 控制台建工作空间并把该 IAM 用户加为成员（推荐）；主账号把工作空间授权给该子用户；改用主账号 AK/SK 重跑。授权后重跑同一命令即可，镜像已在 SWR，可加 `--skip-build`。

## 2. 云服务器

| 项 | 值 |
| --- | --- |
| 公网地址 | `<SERVER_HOST>`（腾讯云 CVM，内网 `<SERVER_PRIVATE_IP>`） |
| 系统与资源 | Ubuntu 26.04 LTS，kernel 7.0，x86_64；2 vCPU / 1.9 GiB 内存 / 39 GB 磁盘（29 GB 可用）/ 2 GB swap |
| 登录 | 用户 `ubuntu`，免密 sudo 可用；密钥 ACL 收紧为仅当前用户可读 |
| 对外端口 | 22、80 通；**443 未开放** |

| 组件 | 容器 | 监听 | 说明 |
| --- | --- | --- | --- |
| PostgreSQL 17 | `agentfridge-cloud-postgres-1` | 仅容器网络 | 业务库 `agentfridge` + 中转库 `agentfridge_relay` |
| 业务 FastAPI | `agentfridge-cloud-backend-1` | `127.0.0.1:8000` | `/api/v1/*`，nginx 反代 |
| MCP 中转 | `agentfridge-cloud-relay-1` | `127.0.0.1:8010` | `/mcp` 不对外 |
| RAG 检索 | `agentfridge-cloud-rag-1` | `127.0.0.1:8092` | 检索 API |
| 前端静态站 | 宿主 nginx | 80 | `/var/www/agentfridge` |

目录：`/opt/agentfridge/{compose.yaml,repo/,env/（600）,data/,nginx.site.conf}`。数据卷：`agentfridge-postgres_postgres_data`、`agentfridge-cloud_rag_data`、`agentfridge-cloud_backend_data`。

## 3. Milvus 由 standalone 改为 Lite

原计划 `RAG/compose.yaml` 的 standalone（etcd + minio + milvus）需 1.5—2 GB 内存，该机型 1.9 GiB 会 OOM。改为 **Milvus Lite 本地文件模式**，仅设 `RAG_MILVUS_URI=/data/af_rag.db`，不启动 etcd/minio，不新增依赖（`milvus-lite` 已在 `RAG` 依赖锁中）。代码侧无需改动：以 `milvus_uri` 是否以 `.db` 结尾决定 `local_milvus` 分支。

**限制**：单进程文件锁，`recipe_rag` CLI（`stats`／`export`／`import`）不能在服务运行时执行，须先 `docker compose stop rag`。这条限制在多实例或迁移上云时先复核。

## 4. 数据迁移

源为本机 PostgreSQL 17.11（监听 5434；5433 被其他容器占用，是最初连接串认证失败的原因）。

| 项 | 结果 |
| --- | --- |
| 业务库 | `pg_dump -Fc` → 云端 `pg_restore` 成功；users=1、households=1、user_sessions=2 |
| 中转库 | 8 张表 |
| 菜谱向量 | 605 行，`embedding_profile` 一致 |
| 营养向量 | 278 行，真实百炼向量化调用 |

> 云上快照的业务库 head 停在 `20261110_pg_0002`；仓库迁移图现有三个版本，末位为 `20261119_pg_0003_edge_events`。云上要继续接收设备事件，须先补 `alembic upgrade head`，不能直接复用快照结论。

## 5. 验证结果

| 检查 | 结果 |
| --- | --- |
| `GET /healthz`、`GET /readyz`（后端） | 200；`{"status":"ready","database":"ok"}` |
| `GET /ready`（中转） | 200 |
| `GET /api/v1/inventory`（经 nginx） | 401 `UNAUTHENTICATED`（未登录，符合预期） |
| `POST /api/v1/session`（错误口令） | 401「账号或密码不正确」，来源校验通过 |
| 资源占用 | 四服务约 874 MB，可用 1087 MB；磁盘 8.9/39 GB |

**未验证**：登录成功路径（演示账号口令未在本轮输入）、AgentArts 运行时、跨云调用、设备上报。

## 6. 存储能力判定（2026-11-23）

基于本机 `agentarts-sdk==0.1.10` 的源码与 CLI 行为实测调研，未创建云资源、未改代码。

| 设想 | 判定 | 原因 |
| --- | --- | --- |
| PostgreSQL 整体迁到 AgentArts | 不可行 | 平台只提供对话记忆（消息 → 抽取 → 语义检索）与文件卷，无事务、外键、主键唯一约束和 SQL 精确查询 |
| 长期＋短期记忆迁到 AgentArts | 可行，仅作副本 | 短期为带 TTL 的消息会话（默认 168 小时）；长期为平台异步抽取的语义记忆 |
| 偏好学习等其余数据优先上云 | 只能迁语义副本 | 偏好推测的权威记录必须留在 PostgreSQL（hash、版本、幂等、纠正／撤销状态） |
| 迁不了就放边缘设备 | 推荐 | ⑤ 的聚合打分是纯函数、零外部依赖，可下沉到手机；云端只保留可选的模型提取 |

结论：把 PostgreSQL 搬到 AgentArts 不减少云端压力（AgentArts 本身在云端），真正减压的是**计算下沉边缘 + 只把对话记忆放平台**。正式画像与业务记录继续以 PostgreSQL 为准。

## 7. 未完成与风险

1. **HTTPS／域名未做**：切 `production` 需要 HTTPS origin 与安全 Cookie；在线 Demo 依赖这一步。
2. **relay 未对公网暴露**：AgentArts 无法回调 `/mcp`，需先有 TLS 再开放 443 并加路由。
3. **华为云 ↔ 腾讯云未联调**：出网、鉴权、Trace 都没有证据。
4. **Milvus Lite 单写者**：不能多实例，也不能与 CLI 并发。
5. **备份缺失**：PG 卷、Milvus Lite 文件、上传图片均无自动备份。
6. **数据单向快照**：云上是 11-21 的本地快照，之后本地继续开发会产生分叉。
7. **运行时装配在未合并分支**：分支 `feat/a-agentarts-deploy-20261121` 的工厂与鉴权未进 `main`，不能按"已在主干部署"表述。

## 8. 与提交材料的口径

- 可以写：业务系统与检索、中转已在公网 `<SERVER_HOST>` 运行（HTTP）。
- 不可以写：作品已在 AgentArts 部署运行。镜像已推送，运行时因账号授权未创建。
- 不可以写：云地全链路已打通。跨云调用、设备上报、HTTPS 均未验证。

## 9. 复现入口

- 部署编排与运维命令：`apps/backend/deploy/cloud/`（`compose.yaml`、`nginx.site.conf`、`requirements/`，随 [PR #45](https://github.com/lMakiNishikinol/AgentFridge/pull/45) 合入 `main`）
- 运行时装配与平台步骤：分支 `feat/a-agentarts-deploy-20261121`
- 部署前的阻塞项与逐项解法：[AgentArts 高代码部署与云地联动](AgentArts高代码部署与云地联动.md)
- RAG 与 Milvus：[RAG 开发目录](../../apps/RAG/README.md)（2026-11-24 起源码位于 `apps/RAG`；本次部署时仍在仓库根 `RAG/`，切换须按该目录 README 的维护窗口步骤）

更新代码的常规动作：重新打包上传 `repo/` → `docker compose up -d --build` 对应服务；`down` 不要加 `-v`。
