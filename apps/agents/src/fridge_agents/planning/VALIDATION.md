# c-planning-v1 · 2026-11-24 验证记录

关联 Issue #51，基线 main `829e46d`，Python 3.12.16 / Windows，开发包采用可编辑安装。
仅验证③④及独立复核首轮；⑤未开发。所有模型与业务工具调用均为固定替身。

| 检查 | 实际结果 |
| --- | --- |
| C 共享契约检查 `check_handoff.py --role C` | contract_ready=true，cloud_e2e_ready=false，external_requests=0 |
| 最终回归 `python -m pytest apps/agents/tests packages/nutrition-core/tests -q --basetemp <专用目录>` | 合并 #53／#55 与折叠目录后重跑：**736 passed，3 skipped，61.10 秒**；其中本轮新增 50 项 | 
| Ruff check / format --check（仅本轮 planning 模块与 test_c_planning.py） | 通过，13 个 Python 文件格式符合检查 |
| `python -m fridge_agents.planning.demo --fixture apps/agents/examples/c_planning.fixture.json` | ③④草稿均经独立复核图达到待确认；user_confirmed=false，external_requests=0 |
| `uv build apps/agents --wheel --out-dir apps/agents/.local/wheels` | 构建通过；检查 wheel 内含 planning 节点和 3 份 SKILL.md |

测试用例在 `apps/agents/tests/test_c_planning.py`：成功、补问/未知、失败、清空、当次/长期分离、
来源原话、模型失败脱敏、执行过期、现有两种读取路径、库存不足和补购、未知份量、
过期库存、缺厨具、六/七天与同日去重、同分保留重排顺序、重复批次/原料防超分配、
独立复核版本/hash/身份/来源/做法核验，以及混合选项仅放行已核实项。

此前本机验证遇到测试临时目录的父目录未建立，产生 379 passed / 256 setup errors，
没有将其计为通过。建立 `apps/agents/.local` 并用相对 `--basetemp` 后重新验证。
受限执行环境中的全量子进程测试未得到完整结果，最终回归使用正常本机权限执行。
3 个跳过项为既有可选 AgentArts SDK 相关测试，未安装 agentarts-sdk，不补写成功记录。

未执行：真实模型、真实菜谱 RAG、MCP/T04/T05/W11、数据库、AgentArts 发布、线上 Trace。
需要 A 将本轮内部 DTO 对齐可信家庭设置、菜谱制作条件及有效历史，显式接 R02 和真实业务工具；
B 复跑样例，A 核对公共边界。无法绑定的推测纠正/撤销保持补问，不绕过引用/版本契约。
本轮没有云端资产或平台版本；资料版本为 fixture-v1，模型版本为 fixture-only。

## agent3 / agent4 目录折叠为 `--role` 入口

首版按用户要求增加过 `apps/agents/agent3`、`apps/agents/agent4`（各含中文说明、run.py、
运行演示.cmd），它们是共用 planning 包的分角色视图，不复制算法。
合并 [目录结构规约](../../../docs/目录结构规约.md) 时按该文件第 4、6.2 节折叠为
`python -m fridge_agents.planning.demo --role health|meal`：

- 删除两个编号目录；`demo.py` 增加 `--role`，`entrypoints.py` 暴露 `build_role_output`，
  输出顶层键由 `agent` 改为 `role`，不再保留 `agent3`/`agent4` 字样。
- 原子进程测试改为从其他当前目录执行 `python -m ... --role`，仍校验角色、草稿与复核结果存在、
  `external_requests=0`、`user_confirmed=false`。
- 折叠后全量回归：**736 passed / 3 skipped**（合并 #53／#55 后重跑；本任务新增用例 50 项）。
  Windows PowerShell 下需先 `$env:PYTHONUTF8=1`，否则 demo 的中文 JSON 输出会乱码。
- 未新增依赖、模型调用、写库或公共字段；真实模型/工具与云端状态不变，仍未验证。
