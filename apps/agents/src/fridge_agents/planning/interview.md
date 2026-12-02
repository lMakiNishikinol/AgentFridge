# ③访谈与总结第一阶段交付 · 2026-12-02

Refs #51、#65；设计依据为 A 的 [PR #68](https://github.com/lMakiNishikinol/AgentFridge/pull/68)，设计提交 `2b0a3aa1`。
沿现有 #64 的实现递进，不合并 A 的文档分支、不覆盖旧 health/new/night 行为。

## 已实现

- `HealthInterview.advance(snapshot, turn)`：可信调用层提供任务、上下文、消息/调用 ID、输入版本、当前画像版本和期限；返回纯 JSON。模型只看原消息与必要证据，不收到身份、授权或期限。
- 每轮最多一个结构化问题；保留逐消息原话和事实，纠正引用必须存在且同字段，旧事实留在账本。回答过的问题 ID 不重复询问。
- 支持暂停、续访、跳过可选问题和部分预览；仅咨询不强迫建档。咨询回答是模型输出，本轮仅用固定响应验证流程，没有真实医疗质量评测。
- 个人自述单列；未确认家庭范围的偏好不进入家庭 diff。当前范围守卫采用保守原话检查，不能代替语义复核；范围确认需明确重述家庭适用内容及纠正关系，尚未支持仅答“是”的引用确认适配。
- 当次条件与长期 diff 分开；未知不补默认数值，省略保留旧值，清空须明确。完整数值引用沿用 #64 的数字边界校验。
- 总结为内部 LangGraph 子图 `normalize → draft → evidence_check`：基于结构化事实确定性产生 changes、bindings、unknown_fields、个人自述、画像版本及证据摘要，不增加无依据内容。当前总结**没有自由文本模型润色节点**。
- 画像版本变化返回 refresh_context，不重用旧预览；A 重新授权读取后可调用 refresh，要求更高版本及同 context。
- 已持久保存状态的同调用重放不重复模型请求；改输入复用调用 ID、旧回合、错问题、错作用域及过期请求拒绝。
- 四份指令纳入白名单和 wheel；本阶段只有健康访谈节点实际消费新 Skill。总结暂为程序整理，探索/remix 指令为后续节点资源，不能据白名单存在宣称④新模式已实现。

多轮输出 `public_payload_ready=false`，**没有转换为单轮 HealthPayload**。不把多条消息伪装为同一来源，不宣称 W11 已支持。

## A 的接入方式

```python
from fridge_agents.planning.interview import HealthInterview, InterviewState

# profile_version、base_profile/default_reference 来自本轮授权 T01。
snapshot = InterviewState(
    task_id="fixture-task", context_id="fixture-context", profile_version=1,
    base_profile=None, default_reference=["调用方提供的通用成年人参考"],
).model_dump(mode="json")
interview = HealthInterview(structured_model)  # 复用已配置的 LangChainStructuredModel
snapshot = interview.advance(snapshot, trusted_turn)
# A 持久化 snapshot；ask 时由主图唯一 interrupt 等待，不在本模块再次中断。
```

调用方须校验读权限、消息/回合和租约；本接口不签发任何授权。每次调用后持久化完整状态。
checkpoint 只保存 dict/list/字符串/数值，不扩展 FileCheckpointSaver serde 白名单。
如果模型响应已返回但状态尚未持久化就崩溃，仍可能重做模型调用；跨该窗口的调用回执缓存与事务恢复需 A 装配。
本轮进程外测试证明**已有 checkpoint** 可恢复且同调用不重跑，不证明整个 worker 已具备恰好一次付费调用。

## 本次实际验证

- 修改前 C/主图/读取/复核基线：98 passed，10.64 秒。
- 新增 20 项访谈测试：证据、纠正、数值、清空、部分预览、暂停、咨询、版本、幂等、JSON 和真实 FileCheckpointSaver 独立进程还原；纳入完整回归。
- 完整 agents + nutrition-core：**807 passed，3 skipped，37.70 秒**。跳过为可选 SDK，不记为通过。
- 初次完整回归有 4 项旧⑤样例失败：它们依赖系统日期，样例已于 12 月 1 日过期。本次只固定测试文件的业务时钟，未放松生产过期校验；修正后取得上述结果。
- Ruff 通过；`uv build --offline` 构建 wheel，核对四份 Skill/interview.py 打包，解包后从仓库外工作目录导入并读取四份 Skill 成功。
- 构建时将 TEMP/TMP 放 D 盘工作区。默认 C 盘临时 wheel 不可读，首次联网构建也因沙箱网络失败；改用已有构建缓存离线验证，没有修改系统 ACL。

```powershell
$env:PYTHONUTF8=1
apps/agents/.venv/Scripts/python.exe -B -m pytest apps/agents/tests/test_planning_interview.py -q --basetemp apps/agents/.local/interview-retest
apps/agents/.venv/Scripts/python.exe -B -m pytest apps/agents/tests packages/nutrition-core/tests -q --basetemp apps/agents/.local/interview-regression
# 构建前将 TEMP/TMP 指向工作区内已创建的可丢弃目录。
uv build --offline --python apps/agents/.venv/Scripts/python.exe --wheel apps/agents --out-dir apps/agents/.local/interview-wheel
```

## 未实现与依赖

| 范围 | 当前状态和负责人 |
| --- | --- |
| A 的 Router、先③后④组合、唯一 interrupt、worker/R02 跨进程恢复 | 未接线；本轮只提供访谈纯状态及 checkpoint 局部验证，H02a/b、H06 主链路仍需 A |
| 默认参考实际读取、家庭范围的正式表达、多轮消息来源/画像提交 | A/C 公共字段冻结；本层不自动填默认事实、不发送多轮 DTO 到旧 API |
| ③总结的语义润色、简短范围确认和推测引用确认/撤销 | 后续 C 节点及 A 可信引用适配；本次先交可核对事实和 diff |
| ④ reheat/remix、WebRecipePort/任务预算/探索及新版独立复核 | 后续 C 阶段；旧 MealPlanner 仍只生成 new，未宣称新模式就绪 |
| 实验区、试做评分与明确好吃后幂等转历史、⑤撤销重算 | A 正式事务，B 提供②当前适用保存判断；C 后续接图内端口 |
| 真实模型、Tavily、PG、T04/T05/W11、AgentArts | 本轮均未执行，无真实版本/Trace 或发布凭据 |
| AOCI | 会话未提供 aoci_rules/overview/maintain；不伪造正式认知/维护 Receipt，请 A 可接入环境维护 |

沿统一模板更新 #64，B 非作者复跑、A 核接口和合并；本轮不合并、不关闭 #51/#65。
