# Agent4 · 饮食建议（C）

本目录是④的独立使用入口。已上传的任务分支为 `feat/51-c-health-meal-review`，PR #52。

- **运行入口**：[run.py](run.py)，双击 Windows 的 [运行演示.cmd](运行演示.cmd) 或使用下方命令。
- **核心源码**：[meal.py](../src/fridge_agents/planning/meal.py)。
- **独立复核源码**：[reviewer.py](../src/fridge_agents/planning/reviewer.py)。
- **实际加载的节点指令**：[meal-draft](../src/fridge_agents/planning/instructions/meal-draft/SKILL.md) · [proposal-review](../src/fridge_agents/planning/instructions/proposal-review/SKILL.md)。
- **固定输入样例**：[c_planning.fixture.json](../examples/c_planning.fixture.json)。
- **完整接入与测试记录**：[交接说明](../src/fridge_agents/planning/README.md) · [验证记录](../src/fridge_agents/planning/VALIDATION.md)。

在仓库根目录运行：

```powershell
apps/agents/.venv/Scripts/python.exe apps/agents/agent4/run.py
```

输出④的菜谱草稿和固定样例独立复核结果，保留真实样例批次引用、来源和补购项。
演示先提取③当次要求，再交给④过滤；长期画像变更不自动生效。
库存、禁忌、厨具、耗时等硬限制优先，历史只影响软排序；缺少可信关键条件时补问。

核心源码仍放在现有 Python 包中供 A 的 MealServices 复用，本目录不复制第二套实现。
本版保留资料做法，未实现自由生成改写或模糊数量/份量换算。
演示全部为离线资料和模型/工具替身，未调用真实模型、数据库或 AgentArts，也未替用户确认。
⑤暂缓，真实接线按 PR #52 的待联调项进行。
