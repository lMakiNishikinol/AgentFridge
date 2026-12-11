# AgentArts 高代码部署（CLI 自动上传）

本目录用于把 `apps/agents` 用官方 CLI 部署到华为云 AgentArts 运行时。做法与限制见
[上云部署清单](../../../../../deliverables/智能冰箱/AgentArts上云部署清单_20261121.md)。

**为什么需要单独的构建目录**：`agentarts launch` 只认当前目录的 `Dockerfile`，并把当前目录当作构建上下文；仓库根的 `apps/agents/Dockerfile` 需要仓库根上下文（要 `COPY packages/`），不能直接使用。`prepare.sh` 会生成一个自包含目录。

## 前置

- 华为云账号已实名、已开通 AgentArts（区域默认 `cn-southwest-2`）
- IAM 用户具备：SWR 组织/仓库的读写、AgentArts 运行时的创建与调用
- 已在**能访问华为云的机器**上（本项目的腾讯云 <SERVER_HOST> 实测可达；本地 Windows 到华为云不通）

## 步骤

```bash
# 0) 安装 CLI（与镜像内 SDK 同版本）
python3 -m pip install "agentarts-sdk==0.1.10"
agentarts --version

# 1) 只读探测账号 / 区域 / SWR 组织
export HUAWEICLOUD_SDK_AK=...
export HUAWEICLOUD_SDK_SK=...
export AGENTARTS_REGION=cn-southwest-2
python3 /opt/agentfridge/repo/apps/agents/deploy/agentarts/probe.py

# 2) 生成自包含构建目录
bash /opt/agentfridge/repo/apps/agents/deploy/agentarts/prepare.sh /opt/agentfridge/repo /opt/agentarts/stage
cd /opt/agentarts/stage

# 3) 写 CLI 配置
agentarts config --name agentfridge \
  --entrypoint "fridge_agents.orchestration.serve:main" \
  --region cn-southwest-2 \
  --dependency-file requirements.txt
# 组织名以 probe.py 输出为准；不存在时首次 launch 会创建
agentarts config --swr-org <probe 输出的组织名> --swr-repo agentfridge

# 4) 注入运行时环境变量（缺一项启动即失败，见下节）
agentarts config set-env AGENTFRIDGE_MODEL_BASE_URL=https://dashscope.aliyuncs.com
agentarts config set-env AGENTFRIDGE_MODEL_API_KEY=<百炼 key>
agentarts config set-env AGENTFRIDGE_IDENTITY_FIELD=<平台注入的身份头名>
agentarts config set-env AGENTFRIDGE_DEV_REGISTRY='{"demo":{"household_id":"hh-1","context_id":"ctx-1","entries":["R01","R02","resume"]}}'
agentarts config list-env

# 5) 部署（构建 → 推 SWR → 建运行时）
agentarts launch --mode cloud --tag "$(git -C /opt/agentfridge/repo rev-parse --short HEAD 2>/dev/null || echo v1)"

# 6) 验收
agentarts invoke --payload '{"entry":"R02","input":{...}}'
```

## 运行时必需环境变量

| 变量 | 说明 |
| --- | --- |
| `AGENTFRIDGE_MODEL_BASE_URL` | 百炼兼容模式地址，仅允许官方域名 |
| `AGENTFRIDGE_MODEL_API_KEY` | 百炼密钥（镜像内不含） |
| `AGENTFRIDGE_IDENTITY_FIELD` | 平台传入调用方身份的头名；取不到即拒绝，不会匿名放行 |
| `AGENTFRIDGE_REGISTRY_FACTORY` 或 `AGENTFRIDGE_DEV_REGISTRY` | 二选一；联调用后者，正式演示前必须换成前端登记的 factory |
| `AGENTFRIDGE_VISION_MODEL` | 默认 `qwen3.8-flash` |

镜像内已固定：`AGENTFRIDGE_WORKSPACE=/app`、`AGENTFRIDGE_RUNTIME_FACTORY=fridge_agents.deploy.factory:build`、`AGENTFRIDGE_CATALOG=data/nutrition/fridge-common.catalog.json`。

## 已知限制

1. **无持久卷**：检查点与工具登记在 `/tmp`，重启即失效；`resume` 跨重启会得到 `TASK_NOT_WAITING`。
2. **③④⑤ 装配**：③④ 由 `deploy/planning_services.py` 默认装配；⑤ 关闭时返回 `CONTRACT_NOT_ENABLED`。需要替换整体装配时用 `AGENTFRIDGE_PLANNING_SERVICES` / `AGENTFRIDGE_NIGHT_ADAPTER` 注入。
3. **媒体下载**：R01 需要 `AGENTFRIDGE_MEDIA_HOSTS` 白名单与受控 `media_ref → url` 授权登记。
4. **镜像架构**：`launch` 的构建默认跟宿主一致；若目标运行时要求 ARM64，需在 `prepare.sh` 后用 buildx 预构建并改用 `--skip-build` 配合 config 中已推送的镜像地址。
