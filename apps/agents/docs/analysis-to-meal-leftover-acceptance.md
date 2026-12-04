# ②→④剩菜离线对照

> 2026-12-03 更新。状态：修复待审查。范围：#75 跨批次证据归因与②→④离线回归；真实后端接线未验收。

当前修复及复跑结果见文末；下表保留原基线结果，不回填历史结论。

基线为 #64 合入后的 `387b461637e4c8b6fac8a08109ae5c427555adbe`。样例用②的 `assess_leftovers` 计算保存判断，再把结论和缺项送入④的 `MealExtensionPlanner`。批次、上下文、输入版本、库存版本及批次摘要由合成调用方提供。候选和制作核验为固定替身。

| 场景 | ②结果 | ④预期 | 基线实跑 |
| --- | --- | --- | --- |
| 同批次正常 | `conditional_storage` | 固定制作核验通过后保留一个候选 | 通过，制作核验 1 次 |
| 明确拒绝 | `do_not_store` | `LEFTOVER_REJECTED` | 通过 |
| 缺保存温度 | `needs_input`，缺 `temperature_c` | `LEFTOVER_FACTS_REQUIRED` | 通过 |
| 模式不适用 | `conditional_storage` | `LEFTOVER_APPLICABILITY_REQUIRED` | 通过 |
| 保存史未知 | `needs_input`，缺 `leftover_history` | `LEFTOVER_FACTS_REQUIRED` | 通过 |
| 证据过期 | `conditional_storage` | `LEFTOVER_ASSESSMENT_EXPIRED` | 通过 |
| 成分命中限制 | `conditional_storage` | `LEFTOVER_COMPONENT_EXCLUDED` | 通过 |
| 缺制作核验 | `conditional_storage` | `PREPARATION_CHECK_REQUIRED` | 通过 |
| 其他批次的拒绝证据 | `do_not_store` | `LEFTOVER_BINDING_INVALID` | 已知失败，实际为 `LEFTOVER_REJECTED` |

八个阻断场景的候选均为空，制作核验调用均为零。跨批次反例要求先核对归属，再使用②判断。基线先读 `do_not_store`，因此错误地将其他批次的拒绝归因给当前批次。原基线测试仅对这一实测错误码标为预期失败，其他偏差仍失败。修正后预期为 9 项通过。

`conditional_storage` 提供保存依据和建议使用窗口。具体模式、制作工序、器具、份量、剩菜状态仍需按候选和当前上下文独立核验。同批次通过组中的制作结果来自固定替身。正式接入由 A 核对可信绑定和真实制作核验。

## 复跑

从交付分支的仓库根运行。使用已有 Python 3.12 测试环境，第三方依赖见 `apps/agents/requirements.lock.txt`。

```powershell
$env:PYTHONPATH="$PWD\apps\agents\src;$PWD\packages\bridge-contracts\src;$PWD\packages\nutrition-core\src"
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'
$env:LANGSMITH_TRACING='false'
$env:LANGCHAIN_TRACING_V2='false'
python -B -m pytest -q -s -rx apps/agents/tests/test_analysis_to_meal_leftover.py
```

基线实测为 8 passed、1 xfailed。输出逐场列出②决策、④错误码和制作核验次数。没有模型请求或数据库操作。

[B 在 #64 的独立复核](https://github.com/lMakiNishikinol/AgentFridge/pull/64#issuecomment-7374917947)

## 2026-12-03 修复与复跑

Refs [#75](https://github.com/lMakiNishikinol/AgentFridge/pull/75)。修复分支 `fix/75-c-leftover-binding` 从当时最新 main `d324b1dceefb47087b605d1d7ed85788f96f36e4` 新建，未夹带 #80 的主图接线改动。

`leftover_issues()` 只把 `do_not_store` 判断移动到 lot_id、context_id、input_version、inventory_version 和 lot_hash 校验之后，其余判断顺序不变。先核对证据属于当前批次，再消费②拒绝结论；同批次拒绝仍优先于有效期、缺项、模式和保存历史检查。跨批次反例移除 xfail，按正常断言验收。

Windows / Python3.12.16，显式 PYTHONPATH 导入本修复检出。实际结果：

| 验证 | 结果 |
| --- | --- |
| 仅移除 xfail、尚未修生产代码 | 8 passed、1 failed；重现跨批次误报 LEFTOVER_REJECTED |
| 最小修复后 #75 九场景 | 9 passed / 3.32s；无 xfail |
| 错批次拒绝证据 | LEFTOVER_BINDING_INVALID；候选0、制作核验0 |
| 同批次明确拒绝 | LEFTOVER_REJECTED；候选0、制作核验0 |
| 九场景 + 扩展菜谱 + C规划回归 | 124 passed / 11.32s |

本轮124项是下列三个文件的实际结果，包含九场景，不与 B 先前82项相加。固定模型/候选/制作核验替身，无真实模型、数据库或制作服务调用；未证明 A 的真实证据组装链路已接通。

沿用上文环境变量，复跑：

```powershell
python -B -m pytest -q -s apps/agents/tests/test_analysis_to_meal_leftover.py
python -B -m pytest -q apps/agents/tests/test_analysis_to_meal_leftover.py apps/agents/tests/test_meal_extensions.py apps/agents/tests/test_c_planning.py
```

失败重现与修复日志保留在本机、不入库：`apps/agents/.local/c75-before.log`、`c75-after.log`、`c75-regression.log`。B 独立复跑后由 A 审查合并，真实批次绑定及制作端口仍由 A/B 联验。本会话未提供 AOCI MCP 工具，正式索引维护仍需在具备当前规则与 Guide 的环境执行，不手写索引或伪造收据。
