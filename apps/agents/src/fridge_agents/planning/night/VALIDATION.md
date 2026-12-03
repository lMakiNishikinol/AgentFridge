# ⑤ night-text-v1 验证记录 · 2026-11-24

Refs #63。基线为 main `3acc11c`；先在该基线复验③④的 51 项用例，通过后再开发⑤。
Python 3.12.16 / Windows；本轮没有运行真实模型、数据库、T07 或 AgentArts。

| 检查 | 结果 |
| --- | --- |
| ⑤新文本适配与既有聚合专项 | 52 passed，7.64 秒；其中新增文本适配/生命周期/入口/恢复测试 31 项 |
| 完整 agents + nutrition-core 回归 | **768 passed / 3 skipped，74.39 秒** |
| Ruff check / format --check | 通过，本次相关 9 个 Python 文件 |
| C 共享契约检查 | contract_ready=true；cloud_e2e_ready=false；external_requests=0 |
| wheel 构建与源码目录外运行 | 通过；解包后以 PYTHONPATH 指向独立目录运行 `-m fridge_agents.planning.night --scenario withdrawn`，得到 no_change / database_written=false；样例和 SKILL.md 随 wheel 交付 |

最终回归命令（仓库根目录）：

```powershell
apps/agents/.venv/Scripts/python.exe -B -m pytest apps/agents/tests packages/nutrition-core/tests -q --tb=short --basetemp apps/agents/.local/night-regression
```

3 个跳过项是原有可选 AgentArts SDK 测试，未安装该依赖，不补记为通过。
新增测试位于 `apps/agents/tests/test_night_text_extraction.py`：最小模型视图、引用/原话/字段校验、
去重、反对意见、失败脱敏、阶段过期、重复引用、无限模型迭代器上限、失效证据过滤、
显式模型工厂与错误配置，以及六类离线场景。实际通过 runtime/checkpoint/runner 重建运行时，
同批成功重放的模型和提交替身各调用一次；同批异内容不追加提交。

## 交付与索引状态

- 按用户明确要求，③④⑤源码统一归入 planning，⑤在 planning/night，不创建 agent5 编号目录。
- 原 orchestration/preferences 仅保留兼容导出；NightBatchRunner 仍使用 A 的原批处理入口。
- 公共 DTO、数据库、生产部署配置和现有权重口径不变；滚动窗口提案仍待 A 确认。
- 已阅读 AOCI 相关职责/关系条目及对应源码，发现 AOCI/ 交付副本与根目录正式 code 索引摘要不同，以正式索引和源码为参考。
- 当前会话无 AOCI MCP 工具，本机也未发现 aoci CLI，故未取得正式 Whole-Index 收据或执行语义索引维护；不手写假收据、不改正式索引凑齐状态。需 A 在已接入工具的环境对本 PR 稳定变更执行维护。
- 待真实联调：A 的授权证据批、失效墓碑、模型配置、T07 与只读对账回调、定时触发、B 复跑和 AgentArts 发布。

本次可复验代码交付不等于完整线上链路验收，Issue 保持打开，PR 由 A 审查后合并。
