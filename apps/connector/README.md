# connector：本地命令执行端

独立 Python 3.12／uv 工程，实现 AgentArts → 公网 relay → **本地 connector** 这条链的最后一跳：
主动向 relay 长轮询领取命令（B01），按**固定分派表**执行本地 T01—T07 业务工具，再用 relay 给的
`execution_id`／`operation_id` 回传回执（B06）。

- 不导入 `apps/backend`、`apps/agents`、`apps/relay` 的任何代码，只依赖共享契约包 `packages/bridge-contracts`（`fridge_bridge`）。
- 不执行任意 URL／SQL／Shell：调用目标只来自本文件下方的固定分派表，命令参数不参与路径构造。
- 配置全部来自环境变量（`AF_CONNECTOR_` 前缀），仓库不保存地址与令牌。

## 运行

```powershell
cd apps\connector
uv sync --python 3.12
copy .env.example .env   # 按部署填写
uv run python -m connector_app
uv run python -m pytest -q
```

装配过程：`Settings` 校验 → `Journal`（SQLite）→ `RelayClient`／`BusinessClient`（`httpx`）→ `Connector.run()`。
收到 SIGINT／SIGTERM 时置停止位并关闭客户端以中断阻塞中的长轮询，随后关闭日志连接后退出。

## 固定分派表（T01—T07）

| 编号 | relay 工具名 | 本地路径 | 写工具 |
| --- | --- | --- | --- |
| T01 | `fridge_context` | `POST /v1/tools/fridge_context` | 否 |
| T02 | `fridge_proposal_create` | `POST /v1/tools/fridge_proposal_create` | 是 |
| T03 | `fridge_proposal_get` | `POST /v1/tools/fridge_proposal_get` | 否 |
| T04 | `fridge_proposal_validate` | `POST /v1/tools/fridge_proposal_validate` | 否 |
| T05 | `fridge_review_record` | `POST /v1/tools/fridge_review_record` | 是 |
| T06 | `fridge_nutrition_estimate` | `POST /v1/tools/fridge_nutrition_estimate` | 否 |
| T07 | `fridge_profile_commit` | `POST /v1/tools/fridge_profile_commit` | 是 |

写工具集合由测试与 `fridge_bridge.contracts.WRITE_TOOLS` 交叉核对，避免两边漂移。
分派表外的工具直接拒绝（`rejected`／`TOOL_NOT_DISPATCHABLE`），不执行、不回执。
心跳上报的 `capabilities` 只取本表，不宣告未实现的工具。

## 本地业务 HTTP 契约（本工程约定的下行接口）

执行（七个工具共用同一形状）：

```json
POST /v1/tools/fridge_review_record
{
  "execution_id": "exec_1",
  "operation_id": "op_1",
  "request_id": "req_1",
  "context_id": "ctx_1",
  "tool": "fridge_review_record",
  "business": { "result_ref": "proposal_1", "expected_proposal_version": 1, "payload_hash": "…", "semantic_ok": true, "issues": [] }
}
```

返回（`request_id` 由 connector 注入，本地业务不必也不应返回）：

```json
{ "ok": true, "data": { …工具成功 data… }, "error": null }
```

写工具对账（`operation_id` 为本地幂等键）：

```json
GET /v1/operations/op_1?tool=fridge_review_record&execution_id=exec_1
{ "state": "committed", "result": { "ok": true, "data": { … }, "error": null } }
{ "state": "not_started" }      // 确认未执行，connector 才按原标识重试
```

判定规则：只有 `2xx` 且包络合法才视为有结果；其余（连接失败、非 2xx、包络不符契约）一律记为
**结果未知**并退避重试，绝不臆造成功或失败的回执。

## 持久 operation 日志与恢复

`AF_CONNECTOR_JOURNAL_PATH` 指向的 SQLite 文件是本地权威记录（WAL + `synchronous=FULL`），
每行保存回执重放所需的 `attempt`／`lease_token`／`payload_hash`／`receipt_id`／`completed_at`。

| 状态 | 含义 | 重启后的处理 |
| --- | --- | --- |
| `claimed` | 已登记投递，尚未拿到业务结果 | 读工具直接重做（幂等）；写工具先对账 |
| `unknown` | 传输失败或本地返回不符契约 | 退避到期后写工具先对账、读工具重做 |
| `executed` | 已有业务结果，待回执 | 只重投同一回执，不重复执行 |
| `submitted` | relay 已确认 | 终态，不再执行也不重复回执 |
| `stale` | 租约或执行期限在执行前已失效 | 不执行，等 relay 以新租约重投 |
| `rejected` | 工具不可分派或内容哈希冲突 | 终态，记录原因 |
| `abandoned` | 超出对账窗口或 relay 拒绝该回执 | 终态，需人工核对 |

关键规则：

- **回执幂等**：`receipt_id = rcpt_ + sha256("receipt", execution_id)[:40]`，重投沿用同一 ID 与同一
  `result_hash`；relay 对相同内容返回原结果。
- **未知写入对账**：写工具结果未知时先按原 `operation_id` 查本地已提交操作；只有本地确认
  `not_started` 才用原 `execution_id`／`operation_id` 重试，不生成新标识。
- **时钟偏差修复**：relay 判定 `CLOCK_SKEW`（完成时间超出其时钟窗口）时，改用 relay 自报的
  `accepted_at` 重投同一回执，而不是把结果写成不可撤销的失败。
- **终态拒绝**：relay 返回 403／409／410／422（租约无效、结果冲突、对账窗口关闭、结果不符契约）时
  停止重投并记 `abandoned`／`RELAY:<code>`，留给人工核对。
- **领取重试**：一次逻辑领取内网络失败沿用同一 `claim_id`，避免生成两条领取记录。

relay 的 `GET /bridge/v1/commands/by-execution/{execution_id}` 需要 coordinator 凭据，connector 不持有，
因此对账只走「B06 重投 + 本地 operation 查询」两条路径。

## 环境变量

| 变量 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- |
| `AF_CONNECTOR_RELAY_URL` | 是 | — | relay origin，生产要求 HTTPS，仅回环允许 HTTP |
| `AF_CONNECTOR_RELAY_TOKEN` | 是 | — | connector 服务令牌，≥32 字符 |
| `AF_CONNECTOR_BUSINESS_URL` | 是 | — | 本地业务 origin |
| `AF_CONNECTOR_BUSINESS_TOKEN` | 是 | — | 本地业务令牌，≥32 字符 |
| `AF_CONNECTOR_BUSINESS_HEALTH_PATH` | 否 | `/healthz` | 健康检查路径，决定心跳的 `backend_ready` |
| `AF_CONNECTOR_CONSUMER_ID` | 是 | — | 本机 consumer 标识 |
| `AF_CONNECTOR_JOURNAL_PATH` | 否 | `var/connector.sqlite3` | operation 日志位置 |
| `AF_CONNECTOR_POLL_WAIT_SECONDS` | 否 | `15` | 长轮询时长（relay 允许 0—15） |
| `AF_CONNECTOR_RENEW_SECONDS` | 否 | `3` | 租约续租间隔，必须小于 `POLL_WAIT` |
| `AF_CONNECTOR_HEARTBEAT_SECONDS` | 否 | `10` | 心跳间隔 |
| `AF_CONNECTOR_RETRY_BASE_SECONDS` | 否 | `1` | 退避基数 |
| `AF_CONNECTOR_RETRY_MAX_SECONDS` | 否 | `60` | 退避上限 |
| `AF_CONNECTOR_RECONCILE_SECONDS` | 否 | `86400` | 本地对账窗口，应与 relay 的 `reconcile_seconds` 一致 |
| `AF_CONNECTOR_BUSINESS_TIMEOUT_SECONDS` | 否 | `20` | 本地业务调用超时 |
| `AF_CONNECTOR_CLAIM_ATTEMPTS` | 否 | `3` | 一次领取内的网络重试次数 |

令牌不入日志；日志只记录 `execution_id`／`command_id`／状态与错误码。

## 测试

`uv run python -m pytest -q`（25 项，全部用 `httpx.MockTransport` 模拟 relay 与本地业务，不打真实网络）。

| 覆盖要求 | 用例 |
| --- | --- |
| ①领取→执行→回执 | `test_claim_execute_and_submit_receipt`、`test_write_tool_uses_local_operation_id_and_execution_id` |
| ②租约过期 | `test_delivery_with_expired_lease_is_not_executed`、`test_delivery_after_execution_deadline_is_not_executed`、`test_lease_keeper_keeps_renewing_while_lease_is_valid`、`test_lease_keeper_marks_lost_when_renew_is_refused` |
| ③回执重投幂等 | `test_receipt_replay_after_restart_is_idempotent`、`test_clock_skew_repairs_completed_at_and_resubmits`、`test_terminal_receipt_refusal_is_abandoned_not_retried` |
| ④未知写入对账 | `test_unknown_write_is_reconciled_by_operation_id`、`test_unknown_write_retried_only_after_confirmed_not_started`、`test_contract_violating_local_result_is_not_submitted`、`test_payload_hash_conflict_is_rejected`、`test_execution_after_deadline_is_abandoned_on_resume` |
| ⑤分派表拒绝未知工具 | `test_dispatch_table_covers_t01_to_t07`、`test_dispatch_rejects_unknown_tool`、`test_tool_outside_dispatch_table_is_rejected` |
| 心跳／配置／循环 | `test_heartbeat_reports_capabilities_and_pending`、`test_unhealthy_backend_is_reported_in_heartbeat`、`test_settings_come_from_environment_only`、`test_settings_reject_plaintext_remote_and_short_credentials`、`test_claim_retry_reuses_same_claim_id`、`test_run_loop_processes_command_and_stops_gracefully`、`test_shutdown_before_start_does_not_execute`、`test_idle_when_relay_has_no_command` |

## 已知未接通／未验证

1. **本地业务 T01—T07 端点尚不存在。** `apps/backend` 只有 `app/bridge/models.py` 里的
   `bridge_tool_operations`／`tool_execution_receipts` 等表模型（`ToolOperation.result_data` 正好可承载上面的
   对账查询），没有对应的 router／service；`/v1/tools/*` 与 `/v1/operations/*` 是本工程约定的新下行契约，
   需要 backend 侧实现后才能端到端跑通。本工程的测试一律使用 `MockTransport`，未调用真实 backend。
2. **未与真实 relay 联调。** relay 需要独立 PostgreSQL（`*_relay` 库与迁移）和真实租约密钥，本次未启动。
   请求／响应体由共享契约模型（`ClaimInput`／`Renewal`／`ResultSubmission`／`Heartbeat`／`Delivery`）构造与校验，
   与 relay 端点签名同源，但真实网络、真实时钟偏差与真实租约过期行为未验证。
3. **未接入 AgentArts 云端链路。** 云端 `StreamableMCPClient`／`ToolExecutor` 侧未改动，也未跑通
   「AgentArts → relay → connector → backend」全链路。
4. **凭据与部署未配置。** 需要真实填写上表 5 个必填环境变量（relay 地址与令牌、本地业务地址与令牌、
   consumer 标识）以及一个可持久化的 `JOURNAL_PATH`；公网 TLS、主机 allowlist、relay 侧
   `AF_RELAY_ALLOWED_HOSTS`／租约密钥均属部署工作。
5. **单家庭单冰箱 MVP 范围。** 不处理多家庭切换；relay 的 `installation` 已绑定单一家庭。
