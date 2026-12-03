# 给后续编码 AI 的执行指令

> 2026-12-03。状态：后续开发指令，未执行的阶段不宣称完成。范围和职责见 [README](README.md)，接口和场景见[接口与验收](接口与验收.md)。

1. 先读仓库 AGENTS、当前 AOCI 规则及实际 main；核对 PR #64 的合并身份和 A 的修复，不从 C 原交付 `9b2631f` 直接覆盖文件。核对现有工作区是否有未提交改动，使用独立任务分支。
2. 复跑下列已有接入检查，记录实际导入位置和结果。清洁检出须先创建 `.local` 父目录，pytest 的 `--basetemp` 使用本轮可丢弃目录。

```powershell
$env:PYTHONUTF8 = '1'
New-Item -ItemType Directory -Force 'apps/agents/.local' | Out-Null
apps/agents/.venv/Scripts/python.exe apps/agents/scripts/check_handoff.py --role C
apps/agents/.venv/Scripts/python.exe -B -m pytest `
  apps/agents/tests/test_main_runtime.py `
  apps/agents/tests/test_meal_orchestration.py `
  apps/agents/tests/test_proposal_orchestration.py `
  apps/agents/tests/test_c_acceptance_audit.py `
  -q --basetemp apps/agents/.local/c-next-integration
```

3. 第一阶段只接主图与状态恢复：复用结构化意图回调和 HealthInterview/MealPlanningWorkflow，先实现可信 T01、health→meal、JSON 状态及唯一 HITL。使用默认版本0、两轮补答、重启和画像刷新作第一组验收。对真实 worker 尚不具备的租约/事务窗口明确列依赖，不改成默认成功。
4. 第二阶段冻结并实现新旧提案转换：保留多消息与逐步骤证据、实际候选版本和实验标志；正式 payload 重新计算业务 hash。沿当前 T04/T05/W11 接口版本联动修改 Schema、调用方、记录工具和正反样例。不能拿 ExtensionResult.digest 直接确认旧提案。
5. 第三阶段装配真实 Tavily、②和制作核验：由受控适配器管理凭据、URL/DNS/重定向、超时、总预算与稳定操作回执。C 的图内缓存恢复验证不能替代该网络边界。端口缺失继续禁用，所有生产配置剔除 fixture。
6. 第四阶段实现实验业务事务与撤销：保存确切配方版本、试做/评分/明确好吃动作、幂等历史引用及修订/墓碑。同步撤销⑤授权证据并重算有效日和偏好；接受方案与实际摄入分开。
7. 最后验证 PostgreSQL/T07、调度、独立复核权限与 AgentArts。按[真实验收场景](接口与验收.md)逐条留证；离线固定模型只能证明局部确定性行为。新增业务能力应有对应负例/恢复测试。
8. 每阶段交付实际差异、状态图、协议版本、命令及输入输出、未接端口和回退方法。最终稳定后维护受影响 AOCI 条目，按统一模板推送任务分支/PR；非作者审查通过后由 A 合并。仅请求审查不代表已验收或自动发布。

仍沿用 Python/LangChain/LangGraph 高代码架构及同一运行时的 night 入口。不要创建编号 agent 目录、第二套偏好算法、多家庭分支或让 Agent 直连业务库。
