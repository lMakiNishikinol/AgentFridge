# ⑤ 夜间偏好学习 V2 联验

> 2026-12-06。状态：图内实现待审查。范围：逐项复核、工作集重算、③澄清辅助及④排序辅助。Refs #63、#65。

基线为 main `b701559`。实现使用可信模拟输入，与 A 的固定 V2 交接对照。[交接包](https://github.com/lMakiNishikinol/AgentFridge/blob/42dc69b9fbad62423bce87a9b08201c8b37a5433/C_%E5%A4%9C%E9%97%B4%E5%81%8F%E5%A5%BD%E5%AD%A6%E4%B9%A0V2%E4%BA%A4%E6%8E%A5%E5%8C%85_20261205.md)

## 图内入口与字段映射

- `build_learning_graph(extract_model, review_model)` 先选本批新增有效修订的文本页，调用取证子图，再合流已经复核的文本和结构化事实。取证节点依次执行抽取、原话与对象定位、不同调用身份逐项复核、信号收集。拒绝与弃权不形成信号，模型调用异常保留失败位置。已落盘的抽取结果可供复核节点恢复。
- `build_recompute_graph()` 可单独重放。输入是完整授权工作集的 `current`、增量 `changes`、现有 `reviewed`、上一读视图 `previous` 和上海实际日 `as_of`。可传当前已确认事件引用。按稳定记录 ID 取最高修订，空记录是墓碑。业务统计按 `occurred_on`，反向反馈新旧按 `reported_at`。修订后旧复核记录不参与本轮。真实提供者须把实际时刻换算为上海自然日。
- `occasion_id` 表示独立的一顿。多次评价共用该值，只贡献一份支持。实际制作仅按 `prepared` 的 `preparation_id` 计次。用餐日期未知时保留证据，暂缓计日与排序。
- `Target` 由可信调用方提供对象、维度和可选实际配方修订。改后的版本单独评价，版本不明可保留可信的菜品级对象。实际试吃才允许口味评价。只有显式确认的家庭共识可进入家庭推测，具名偏好按主体选择过滤。来源、适用时间、当前事件修订由调用方提供。
- `delta` 区分无变化、候选更新或暂停、失效 ID、有效日归零。新工作集只含业务记录，不必先产生文本结果。纯删除也能重算。现行 v0.2 暂未接收这种授权工作集和失效表达，本次出口用于离线验证和接口评审。
- ③可调用 `next_context_question` 得到当前口味分歧或改法补问与稳定键。④可调用 `rank_feasible` 对已经硬筛的选项软排序，获取各维度调整和来源。默认愿做优先，实际有效日不足七天时降权。正式 Main/R02 装配、整餐消费者和回答状态持久化待 A/C 接线。

## 十个场景现状

| 交接案例 | 本轮证据 |
| --- | --- |
| 1 收藏后点外卖 | 收藏不计有效日或口味支持。独立食用事实可计日 |
| 2 已做但跳过反馈 | 保留制作日及去重制作次数，口味与愿做保持未知 |
| 3 清库存而选择青椒 | 选择记录无法触发口味支持。清库存解释需由真实记录端补原因字段 |
| 4 同锅多顿、改造后另计 | 复热分餐的支持按用餐 ID 去重。原制作计一次，改造评价按实际版本分开 |
| 5 改法不详 | 可保留菜品级评价。③补问辅助限定主动提过且影响推荐，并用修订键避免重问 |
| 6 鱼好吃、配菜费工 | 离线复核拆为鱼的口味和整餐操作负担。可行方案排序可返回证据引用。实际替换配菜和重算整餐资源待整餐产物 |
| 7 家人口味冲突 | ③辅助返回本餐按谁口味的问题。未知主体不产生家庭共识。正式对话恢复仍待接线 |
| 8 外食好吃 | 外食支持无法单独激活家常推测，至少需一次家庭直接支持和另一顿独立同向记录 |
| 9 事件、季节变化 | 事件按当前修订及日期过滤，退出旧事件。季节推测需要本季支持。真实确认事件及确认过的季节偏好读视图待 A 提供 |
| 10 补评、改日、删除 | 旧记录可按修订改实际日或删除。删除最后支持会退休，独立食用日保留。T07 未知回执的真实对账仍待 A |

排序回归用鱼和替代方案复现第二位升到第一位，并检查收到新反向后停用该排序加分。测试只调整合格选项顺序，硬筛由原④路径完成。

## 复跑

在仓库根使用 3.12 和本项目已安装的测试依赖。对外服务均使用替身。Windows 的文件 checkpoint 测试需要临时目录可创建硬链接。

```powershell
$env:PYTHONUTF8 = '1'
$env:PYTHONPATH = "$PWD/apps/agents/src;$PWD/packages/bridge-contracts/src;$PWD/packages/nutrition-core/src"
New-Item -ItemType Directory -Force apps/agents/.local | Out-Null
apps/agents/.venv/Scripts/python.exe -B -m pytest -q apps/agents/tests/test_night_learning_v2.py apps/agents/tests/test_night_preferences.py apps/agents/tests/test_night_text_extraction.py apps/agents/tests/test_night_local.py apps/agents/tests/test_agentarts_and_night.py --basetemp apps/agents/.local/night-v2
```

## 待 A/C 冻结并联验

1. 已做、已吃、跳过评价和补评的字段及存量映射。确认 occasion_id、preparation_id、actual_recipe、subject_id、实际日、录入时间及家人共识的来源。
2. 将 `retire_ids`、有效日空数组及版本变化映射为真实的 T07 操作。无状态变化可回原回执。有效日或候选归零需要明确事务，而旧接口的空推测无法承担这项语义。验证按原操作读取未知回执。
3. A 在授权侧先停用撤销后的旧读视图，再安排重算。接入已授权的证据引用、现有工作集、删除游标、原话的受控重读和留存策略。现有图内单页方案供固定样例，生产多页、worker、授权包装适配、版本迁移和 T07 仍待真实联验。
4. ③在主图保存本餐口味选择和已问键。④把可行整餐选项、目标日期和范围交排序，展示可查证的原因。B 复跑家庭制作与外食对照，核对批次、实际改造修订与来源。

## 2026-12-06 按定稿接入

A 已确认上述正式字段的权威来源及归零语义。以下适配以固定提交 76f59a7 为依据，覆盖既有③④入口。 [内部生产接线契约](https://github.com/lMakiNishikinol/AgentFridge/blob/76f59a750fe3b64e293c9c5cc9879c15145815cd/docs/%E6%8E%A5%E5%8F%A3%E8%A7%84%E8%8C%83/%E5%A4%9C%E9%97%B4%E5%81%8F%E5%A5%BDV2%E5%86%85%E9%83%A8%E7%94%9F%E4%BA%A7%E6%8E%A5%E7%BA%BF%E5%A5%91%E7%BA%A6_20261206.md)

- 现有受控 `AGENTFRIDGE_PLANNING_SERVICES` 工厂可把 `NightLearningPorts` 传给 `build_planning_services(..., night_learning=ports)`。三个回调分别提供已确认的本餐日期、主体和事件，带当前任务身份的授权读接口，以及候选到权威评价对象的映射。对象映射按实际修订或菜品 ID，由调用方提供。每路先读 T01，再读夜间视图。上下文或画像版本不匹配时重新读取两路一次，读不到一致视图时继续使用原有正式限制和排序。
- ③使用同一个主图等待点询问本餐口味选择或有价值的改法缺项，已问键随任务保存。④只调整硬筛过的候选，保留无需补购优先。消费凭证记录当前 `learning_version`、用到的候选 ID、维度分和证据引用，在正式确认前由 A 用权威视图重新核对。
- 内部 `NightLearningCommit` 和 `NightLearningReceipt.verify` 保留请求摘要、双版本与原操作绑定。空日期数组表示归零，`delta: null` 表示无变化。事务与只读对账端口由 A 提供。示例回归用合成回执模拟成功后响应丢失。
- `Projection.stance` 在图内和内部学习读视图表达正负方向，缺省为 `for` 兼容已有投影。两餐独立同向且至少一次家庭直接负向支持时，负向费工证据可降序。过期或已替换事件评价退出有效日，独立制作和食用仍计日。

定向联验入口为 `test_night_learning_v2.py` 和 `test_planning_integration.py`。用前文相同环境与 `--basetemp` 并列运行这两个文件。十个案例的真实端到端联验仍需要 A 的 PostgreSQL 证据供应、授权读接口、T07 事务和整餐候选对象映射。当前③④试跑以固定可信端口、旧候选形状和本地 checkpoint 验证接线。
