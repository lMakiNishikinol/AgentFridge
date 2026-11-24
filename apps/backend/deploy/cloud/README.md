# 云服务器部署运行手册（单机 compose）

本目录只放镜像、编排和运行手册，**不含任何密钥**。服务器上的 `env/*.env` 由部署人单独保存（现网在 `/opt/agentfridge/env`，600 权限），不随仓库分发。

## 1. 目录与前置

- 把仓库源码解压到 `./repo`（compose 的构建上下文就是它）。
- 需要自行准备 `env/` 目录：`compose.env`、`backend.env`、`relay.env`、`rag.env`，模板见 [env/compose.env.example](env/compose.env.example)。
- 前端静态站与 TLS 由宿主 nginx 承担，站点配置见 [nginx.site.conf](nginx.site.conf)。
- 现网机型为 2 vCPU / 1.9 GiB，四服务约占用 874 MB；再加 worker 或 scheduler 前先重估内存。

## 2. 环境变量（三个必错点）

1. **数据库主机名必须是 `postgres`**（compose 服务名），不能照抄本机 `.env.example` 里的 `127.0.0.1:5433`。
2. **后端照片目录必须改到卷里**：默认 `local_media_dir` 落在镜像内 `/app/.local/media`，`up -d --build` 重建即丢。设 `AF_LOCAL_MEDIA_DIR=/data/media`（compose 已把 `backend_data` 挂到 `/data`）。
3. **RAG 必须用文件模式路径**：`RAG_MILVUS_URI=/data/af_rag.db`。`apps/RAG/.env.example` 里的 `http://127.0.0.1:19530` 是 standalone 用法，照抄会让容器去连自己的回环而失败。Milvus Lite 单进程文件锁，`recipe_rag` 的 stats/export/import 不能在 rag 服务运行时执行。

backend 生产模式强制 `AF_ENV=production` 时 `AF_COOKIE_SECURE=true`，且 production 要求 HTTPS origin。其余键以 [backend .env.example](../../.env.example)、relay 与 RAG 各自的 `.env.example` 为准。

## 3. 数据卷（先确认再启动）

postgres 复用外部卷，默认名 `agentfridge-postgres_postgres_data`（现网卷）。换主机、改过 compose 项目名的机器上必须先确认这个卷存在，否则 `up` 在卷解析阶段直接失败：

```bash
docker volume ls                       # 找 agentfridge-postgres_postgres_data
docker volume create <卷名>             # 只有全新空库才需要
export AF_POSTGRES_VOLUME=<卷名>        # 卷名不同时用它覆盖
docker compose --env-file ./env/compose.env up -d --build
```

`backend_data`、`rag_data` 由 compose 自动创建。

## 4. 首次启动必须执行迁移

backend 的 `/readyz` 与 relay 的 `/ready` 都以 `alembic_version` 判断就绪；镜像只 COPY 迁移脚本，不会自动执行。未迁移时两个就绪检查恒 503，登录与 `/mcp` 全不可用：

```bash
docker compose --env-file ./env/compose.env run --rm backend alembic upgrade head
docker compose --env-file ./env/compose.env run --rm relay   alembic upgrade head
docker compose --env-file ./env/compose.env up -d
```

## 5. 备份与禁止项

- **禁止 `docker compose down -v`**：会删除 `backend_data`（用户照片）与 `rag_data`（Milvus Lite 库），两者都是唯一副本。停服务只用 `docker compose down`。
- postgres：`docker compose exec -T postgres pg_dump -U postgres -Fc <库名> > dump.pgc`
- 菜谱向量：先停 rag 服务，再按 [apps/RAG/README.md](../../../../apps/RAG/README.md) 用 `recipe_rag export` 导出（参数以该 README 为准）。

## 6. 当前暴露面与已知未做（截至 2026-11-23）

- compose 全部绑定 `127.0.0.1`，公网只经宿主 nginx 的 80 端口。
- **未做**：HTTPS/域名、`/mcp` 反代、RAG 公网路由、`AF_ENV=production` 切换、AgentArts 真实回调。因此本部署只保证内网自洽与本地联调；云端 AgentArts 目前取不到营养检索、也连不上中转。
- **未做**：三个 Dockerfile 仍以 root 运行、无 `.dockerignore`（构建上下文是整仓）、无日志轮转与资源限制、rag 无 healthcheck 与 depends_on、`requirements/*.txt` 为手工剔除相对路径后的导出清单（重生成需剔除同两行）。
- 云上数据来自 2026-11-21 本地库快照，后续变更需重新迁移或改用双向同步。
