# ⑤ 夜间偏好学习 · C 首轮文本提取交付

V2 的图内取证、重算、③④消费边界及复跑命令见 [V2 联验记录](V2_VALIDATION.md)。

Refs #63。用户已指定③④⑤的实现统一放在 `planning/`；本轮⑤算法、模型适配、指令、样例和命令入口都在本目录。
既有 `fridge_agents.night.NightBatchRunner` 保留作为 A 的批处理调用入口，不复制第二套调度或数据库实现。

## 运行

在仓库根目录使用项目 Python 3.12：

```powershell
apps/agents/.venv/Scripts/python.exe -m fridge_agents.planning.night
apps/agents/.venv/Scripts/python.exe -m fridge_agents.planning.night --scenario no-change
apps/agents/.venv/Scripts/python.exe -m fridge_agents.planning.night --scenario withdrawn
apps/agents/.venv/Scripts/python.exe -m fridge_agents.planning.night --scenario conflict
apps/agents/.venv/Scripts/python.exe -m fridge_agents.planning.night --scenario same-day
apps/agents/.venv/Scripts/python.exe -m fridge_agents.planning.night --scenario replay
```

默认读取本包的 `example.fixture.json`，可通过 `--fixture` 替换。固定时钟、证据和模型输出均标为离线替身。
成功推测输出 `pending_writeback`，证据不足/撤销/冲突输出 `no_change`；从不声称已经写库。
`external_requests=0` 是离线场景声明，不是网络审计计数。`replay` 比较纯提取输出，不声称模型只调用一次；
实际 runtime/checkpoint/runner 的幂等重放另有测试，验证同一批次只提取和提交一次。

## 真实装配接口

```python
from fridge_agents.planning.night import build_night_handler
from fridge_agents.planning.night.extraction import NightTextExtractor

handler = build_night_handler(
    authorized_evidence_provider,  # (NightRequest) -> NightEvidenceBatch
    model_extractor=NightTextExtractor(configured_chat_model),
)
# build_orchestration_tools(..., night_handler=handler)
# AgentRuntime(..., commit_night=authorized_T07_adapter,
#              reconcile_night=read_only_reconciliation)
```

`configured_chat_model` 由 A/部署方创建，须支持 LangChain `with_structured_output`。
本层不读取密钥、不固定模型名或端点，不增加平台依赖，不自动调用网络。
模型仅看到本批有效自由文本的 `evidence_id/kind/text`，不能生成批次、画像版本、身份或授权。
输出限三类偏好和支持/反对方向，每项必须提供本批 ID、原文连续引用，value 逐字出现在引用内。
无文本时不调用模型；重复信号去重；结构错误、越界引用、无依据改写和模型异常形成脱敏失败回执。
原文引用证明可追溯性，不证明模型语义判断正确；真实评测和 T07 的证据/权限检查仍不可省略。

需要零参运行时工厂时，设置：

```text
AGENTFRIDGE_NIGHT_ADAPTER=fridge_agents.planning.night.preferences:night_adapter
AGENTFRIDGE_NIGHT_EVIDENCE_PROVIDER=你的适配模块:读取授权批次
AGENTFRIDGE_NIGHT_MODEL_FACTORY=你的适配模块:创建ChatModel
```

证据 provider 接收 NightRequest；模型 factory 零参返回已配置 ChatModel。未设置模型工厂仅消费结构化证据，
不使用假模型兜底；错误工厂阻止启动。`night_adapter` 的 `commit/reconcile` 仍为 None，须由 A 的装配提供。
原 `fridge_agents.orchestration.preferences` 路径保留兼容导出，旧环境配置和调用方无需同步迁移。

## 边界与待对齐

- 批次、context_id、画像版本和全部证据引用必须匹配；重复请求引用被拒绝。
- 制作、食用、有效评价按家庭业务时区的自然日去重，接受仅弱证据；沿用既有权重与一致性门槛。
- 当前候选必须至少有一条强支持证据；其他候选的强记录或大量接受记录不能替代。手机规则同步该门槛。
- 证据发生时间晚于可信时钟时拒绝本批，不送入模型或计算成熟度。
- 自定义模型提取器也须给出反馈文本中实际存在的值；直接聚合入口限制条目数，并重新校验模型实例。标准适配器继续要求完整逐字 quote；仅可追溯不代表语义已验证。
- 接收方须提供已纠正/撤销的推测墓碑，当前批次不让它们复活。跨批存储和失效记录的完整性由 A 的数据库提供。
- 过期请求在读取前、读取后和生成推测前检查；过期不产出新推测。运行时已有“未知写回沿原操作对账”逻辑保留。
- 窗口长度/增量与累计成熟度仍是待 A 确认事项。本轮不擅自把滚动窗口提案写成公共契约。
- 输出沿用 InferencePayload，只含食物、餐时、烹饪偏好，`preserve_explicit_restrictions=true`；不改明确禁忌和目标。
- ③对推测的用户确认/纠正仍需 A 提供版本化引用；④使用有效推测只作排序，不替代硬条件。

未执行：真实模型、PostgreSQL 增量、真实 T07、定时触发、跨家庭授权服务和 AgentArts 发布。
模型与资料版本、实际使用量及 Trace 在真实联调时留证；本样例模型版本为 fixture-only，指令 night-text-v1。
非作者由 B 复跑、A 核对接口并合并；本轮没有任何合并、数据库迁移或线上写回。
