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
