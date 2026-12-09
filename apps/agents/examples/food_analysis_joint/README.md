# 食品分析离线联验

从仓库根目录运行。需要 Python 3.12 和已安装 `apps/agents/requirements.lock.txt` 所列第三方依赖的环境。以下命令从当前检出的源码加载应用和两个本地包。

```powershell
$env:PYTHONPATH="$PWD\apps\agents\src;$PWD\packages\bridge-contracts\src;$PWD\packages\nutrition-core\src"
$env:LANGSMITH_TRACING='false'
$env:LANGCHAIN_TRACING_V2='false'
python -B apps/agents/examples/food_analysis_joint_demo.py
```

脚本内置断言，失败时返回非零退出码。标准输出为 JSON，可与本目录的 `expected.json` 逐字段比较。`input.json` 和 `catalog.json` 是可共享的合成资料。歧义场景派生第二条参考，查询失败场景使用本地工具替身。数值和保存窗口仅供测试。

| 场景 | 预期 |
| --- | --- |
| 正常分析 | `ready`，250 g 对应 250.00 kcal |
| 条件跳过 | 样例调用方设定无需分析，图调用 0 次，结果为 null |
| 缺重量 | `needs_input`，缺 `weight_g`，无份量营养值 |
| 候选歧义 | `needs_input`，保留 `fixture_eggplant_raw` 和 `fixture_second`，缺 `nutrition_record_id` |
| 资料查询失败 | `error`，错误码 `SOURCE_TOOL_FAILED`，无份量营养值 |

条件跳过由样例调用方模拟。生产 worker 的触发和跳过规则由 A 联验。其余四组通过现有 `analyze` 工具调用分析图。

## 调用方验收表

原五组在 `cases` 下。两组补问样例在 `weight_followups` 下，使用同一份合成目录和原分析图。调用方询问「这份食品重多少克？不知道也可以。」流程状态和分析结果状态分别记录。

| 调用方阶段 | 行为和分析结果 | 离线证据 | A 在测试后端核验 |
| --- | --- | --- | --- |
| 待答 | 首次缺重量时发出一次补问。分析结果为 `needs_input`，`missing_fields` 包含 `weight_g`，重量和份量营养为 `null`。 | 两组首次分析各调用图 1 次，`initial_flow_status=waiting_for_weight`。 | 待答状态和对应任务可查询，补答关联当前回合。 |
| 补答后重算 | 用户答 180 克。保留首次输入，重算只更新 `weight_g`。重放同一条补答应返回同一回执或结果，只触发一次重算。 | 同一补答 ID 在进程内顺序提交两次，第二次复用首次补答的结果，新增分析调用 0 次。全流程共 2 次，最终 `ready`、180.00 kcal。 | 重复受理、并发重试和 worker 重启恢复均只触发一次重算。核对持久回合、回执、输入版本和实际调用次数。 |
| 答「不知道」后本轮结束 | 结束本轮补问，保留首次分析及每 100 克参考值。分析结果仍为 `needs_input`，保留 `weight_g` 缺项，重量和份量营养仍为 `null`。 | 无重算输入，共调用图 1 次，`flow_status=ended_weight_unknown`。 | 任务记录本轮结束，后续查询仍返回缺项，不自动重开该补问或再次分析。 |

本轮结束后，分析结果仍可能有缺项。调用方根据回合状态决定是否继续等待答复，根据分析结果展示已有资料及缺项。

## 单项补问调用方接入

样例通过 `analysis.weight_followup.WeightFollowup` 处理回合。调用方用已有分析输入与结果创建待答回合，并提供可信的 `ItemScope(task_id, food_index, input_version)`。补答调用 `submit(scope, reply_id, answer, recalculate)`。分析适配器按该作用域只调用当前食品项。初次分析与重算继续使用现有 `analyze` 工具。

同一回合答克重时，只在原请求副本更新 `weight_g`。重放同一补答 ID 和内容时返回已记录的结果。答「不知道」时回合结束，首次分析结果原样保留。其他任务、食品下标或输入版本的补答均拒绝且不消费当前回合。

下面的回归在同一任务创建两项待答食品，实际调用分析图并核对同任务另一项的状态和调用次数。复跑前沿用本文的环境变量。

```powershell
python -B -m pytest -q apps/agents/tests/test_weight_followup_acceptance.py
```

## Checkpoint 候选实现的独立复跑

本地候选 `weight_followup.py` 的 SHA-256 为
`db1b3600f44597b08adb2d20176714e9bb54d8d25712cb438302e3c7546d47ac`。
候选来自开发工作区的未提交改动。复跑对每条路径分别启动三个 Python 进程，
依次执行首轮分析、读回待答 JSON 后补答、读回已结束 JSON 后重放。
分析阶段复用现有图和合成目录，恢复阶段用计数替身核对额外调用。

| 补答 | 首轮分析调用 | 恢复后补答调用 | 结束后重放调用 | 最终结果 |
| --- | ---: | ---: | ---: | --- |
| 180 克 | 1 | 1 | 0 | `recalculated`，`ready`，180.00 kcal |
| 不知道 | 1 | 0 | 0 | `ended_weight_unknown`，保留首次 `needs_input` 和重量缺项 |

不同任务、食品下标或输入版本的 checkpoint 均拒绝。已结束回合使用同一补答 ID 提交不同内容也拒绝。
这里验证的是从已保存 JSON 顺序恢复。生产 worker 仍需核验并发认领，以及重算成功但回执尚未持久化时的恢复行为。

专项 pytest 文件包含五项 checkpoint 回归，覆盖待答与完成状态的 JSON 往返、两种补答的重放和三类作用域不符。要复跑候选实现，从验收工作区运行以下命令，并将 `$source` 设为带有 `WeightCheckpoint` 的源码工作区：

```powershell
$source = 'F:\smart_yolo\AgentFridge-b-weight-followup'
$env:PYTHONPATH="$source\apps\agents\src;$source\packages\bridge-contracts\src;$source\packages\nutrition-core\src"
python -B -m pytest -q -rs apps/agents/tests/test_weight_followup_acceptance.py
```

候选源码实测 10 项通过。使用尚未包含 checkpoint 的基线时，5 项原有验收仍运行，5 项 checkpoint 验收明确跳过。

### 中断与重试对照

| 中断点 | 离线实测 | 生产联验判定 |
| --- | --- | --- |
| 分析回调抛异常 | 回合仍待答。同一补答可重试，后一次成功结果结束本轮。 | 错误路径不能提交成功回执或推进其他项。 |
| 重算完成，回执未保存 | 恢复补答前的 checkpoint 会再次重算。两次重算均返回同一结果。 | 生产必须验证补答认领、分析执行与回执对账能在此中断点避免重复重算。 |
| 回执已经保存 | 恢复已结束的 checkpoint 后重放相同补答，新增分析调用为零。 | 返回已持久化的原回执，输入版本和最终结果保持一致。 |

新增两个中断用例后，候选源码实测 12 项通过。其中「回执未保存」用例记录当前限制，生产验收的通过条件仍是同一重量补答最多重算一次。

### 重算认领与恢复接入

调用方可通过 `analysis.weight_execution.submit_weight_reply` 提交补答，并提供
`WeightExecutionJournal`。它使用任务、食品下标和输入版本生成稳定的执行 ID，并单独用摘要绑定补答 ID 与完整重算输入。
`claim` 必须是原子的，同一执行最多有一个调用方收到 `claimed`。
已完成的记录返回原结果，进行中或结果未知时抛出带执行 ID 的 `WeightExecutionPending`，等待对账。

获准的回调收到执行 ID、食品作用域和重算输入。调用方应让执行结果能按该 ID 查询，
并在确认结果后通过 `complete` 持久化。若重算结果已登记，即使补问 checkpoint
仍停在待答，恢复也可复用结果。若重算后的结果尚未登记，适配器暂停重试，
由调用方提供可核实的原结果再恢复。单靠待答 checkpoint 无法区分从未执行和执行后丢失回执。

答「不知道」无需认领分析执行，调用方仍需原子消费补答回合并持久化结束状态。
生产 worker 负责可信作用域、回合认领、执行记录和恢复对账。若没有可信执行记录，
不得因超时或租约到期直接重算。同一补答的并发和重启恢复以测试后端联验为准。

专项测试使用带锁的内存替身，验证两路竞争时仅一次调用、旧待答状态复用结果、
冲突补答、结果保存失败后停止重试、对账后复用结果以及「不知道」零调用。

离线替身仅在进程内用补答 ID 保存回执。生产幂等和恢复仍待 A 在测试后端验证，验收记录应关联脱敏任务 ID、补问回合状态、分析调用次数和最终结果。样例字段用于展示流程。
### 后端补答接线

将当前任务 ID、原观察下标和分析输入版本组成 `ItemScope`。克重使用 `submit_weight_reply`，恢复时调用 `WeightFollowup.restore(checkpoint, scope)`，其中 `scope` 由调用方从当前任务取得。其他已支持的字段使用 `submit_analysis_reply`。后者接收当前输入及已有结果。回答为 `None` 时保存原结果并结束本轮，分析图调用为零。

两个入口使用同一份调用方提供的 `WeightExecutionJournal`。后端需要基于执行 ID 原子认领，保存结果和用户回执。若抛出 `WeightExecutionPending`，使用异常中的执行 ID 查询原结果，补记回执。新一轮问题由后端分配新输入版本。
