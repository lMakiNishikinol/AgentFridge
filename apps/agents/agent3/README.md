# Agent3 · 健康画像（C）

本目录是③的独立使用入口。已上传的任务分支为 `feat/51-c-health-meal-review`，PR #52。

- **运行入口**：[run.py](run.py)，双击 Windows 的 [运行演示.cmd](运行演示.cmd) 或使用下方命令。
- **核心源码**：[health.py](../src/fridge_agents/planning/health.py)。
- **实际加载的节点指令**：[SKILL.md](../src/fridge_agents/planning/instructions/household-profile-draft/SKILL.md)。
- **固定输入样例**：[c_planning.fixture.json](../examples/c_planning.fixture.json)。
- **完整接入与测试记录**：[交接说明](../src/fridge_agents/planning/README.md) · [验证记录](../src/fridge_agents/planning/VALIDATION.md)。

在仓库根目录运行：

```powershell
apps/agents/.venv/Scripts/python.exe apps/agents/agent3/run.py
```

输出③的画像草稿、当次条件和固定样例复核状态，明确标注离线替身及未由用户确认。
区分当次与长期要求，长期变更等待规则、独立复核和 W11 用户确认；不直接写画像。
默认不生成个体营养目标，明确清空和缺信息补问有测试。

核心源码仍放在现有 Python 包中供 A 的主图复用，本目录不复制第二套实现。
演示要求先安装项目 Python 3.12 开发环境，不使用学习项目的 Python 3.13。
真实模型和工具接入仍待 A/B/C 联调；⑤暂缓。
