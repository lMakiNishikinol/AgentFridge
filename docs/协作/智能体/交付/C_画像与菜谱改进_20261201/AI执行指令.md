# 给 C 的 AI：执行说明
> 2026-12-01。状态：待实施。用途：可将本文件交给C的编码AI。开发依据是[包入口](README.md)的用户决定与[方案](设计与外部接入.md)，验收见[清单](验收清单.md)。

你正在AgentFridge为C改进③健康画像、④饮食建议及独立复核。先读仓库AGENTS、当前AOCI规则及适用项目文档，再核对实际源码；本包不是完整系统认知或上线证明。不要把图中的新增节点说成已存在。

## 执行边界

- 用Python、LangChain、LangGraph，沿用planning包，不创建agent3/agent4编号目录或新服务。⑤、视觉、后端表/路由、公共契约和生产部署仅登记依赖；不要借本包覆盖C的#64/#65其他工作。
- C实现图内状态、模型节点、Skill、候选策略、独立review及离线验证。A提供R02组合与恢复、Tavily可信端口、正式事务及公共字段。未实现的外部端口明确禁用。
- Skill是节点提示词，不执行interrupt、不访问数据库或任意文件，也不自动获得工具权限。
- 所有改动先任务分支PR，只有A合并；先复查#65/#51正文与评论。用户可修改范围，优先遵守当前明确授权。

## 分阶段执行

1. 建立基线：运行当前C相关测试和fixture，记录当前路径、模型/资料版本、失败和跳过。先验证旧new和health行为，不更改既有业务口径。
2. 定义图内InterviewState、SummaryInput/Output、CandidateDraft、WebRecipePort和ReviewEvidence；列正式字段依赖卡。原消息ID、否定/纠正、适用范围分别保存，不能只有聊天摘要。
3. ③实现load_profile→intent→extract→gap→ask/summary的纯状态迁移。首阶段③返回问题和JSON访谈状态，由A主图独占interrupt/Command；A保存账本后形成waiting_user响应并续答。每次只问一个关键问题，允许暂停和部分建档；先查已有证据避免重复。续答由可信层重读T01；旧回合、过期与版本冲突有明确出口。不要在当前无config透传的HealthHandler内部另开中断。交付身体自述/健康提问的路由样例给A扩展MainServices.router。
4. 总结采用内部子图：整理事实→检查冲突→生成diff→证据核对→预览。个人自述确认范围后才产生家庭限制；省略保持旧值，清空需明确依据，默认数值空。
5. ④保留原硬筛与确定性分配排序，增加reheat/remix和有限模型探索。剩菜整体lot不得拆成重复库存。②判断不适用或关键事实缺失时补问/排除；改造不延长保存起点。
6. Tavily通过可注入WebRecipePort，离线先用保存的合成结果；明确创新或覆盖不足触发。将网页事实与模型新增步骤分别标记；持久任务预算、超时和部分失败按方案处理。
7. 升级独立复核：常规候选保留原来源/批次守卫；实验及remix消费确切生成快照并核验逐步骤依据，不要求等于旧MealPlanner输出。planner和reviewer身份独立，推荐项被拒绝不能静默更换。
8. 实验输出只交A的拟议ExperimentPort，不假装W11已支持。用户试做、评分与好吃标记绑定同一版本；明确好吃后幂等转历史。纠正/删除评价或行为时，A更新修订/墓碑并撤销⑤证据重算，历史保留可追溯纠正。未具备真实端口时示例标明离线。
9. 将四份Skill迁到planning/instructions对应目录，扩充白名单和wheel资源校验；保留已有指令兼容。应用按节点加载，拒绝用户传任意路径。修改草案相对引用使其在正式目录仍有效。
10. 按验收矩阵提交样例、测试、来源和依赖卡，形成统一模板PR。真实模型、Tavily、数据库、AgentArts分别留证，离线替身通过不替代真实验收。

## 交付给 A/B 的结果

逐阶段给出：改动节点与状态图、实际源码、图内协议、Skill加载位置、正常/未知/失败样例、执行命令及结果、未接端口与职责。提供原图/新图差异和可撤回的配置/绑定方式。不能只交一份提示词或一张理想图。

关键程序接口示意仅用于理解，不是可直接调用的正式业务API：

```python
# 类型由C在图内定义；身份、预算及授权由可信层注入。
class WebRecipePort(Protocol):
    def search(self, query: str, execution: WebExecutionContext) -> WebEvidenceBatch: ...
class SummaryModel(Protocol):
    def summarize(self, evidence: InterviewEvidence) -> SummaryDraft: ...
# ExperimentPort由A定义，不能用普通MealPayload绕过正式接口评审。
```

任何必需外部能力缺失时保留已验证局部成果，登记阻断依赖，不把fixture当生产兜底。遇到真实字段或权限冲突提交依赖卡；不要修改别人的公共契约来消除测试失败。

新增图状态只保存JSON快照，节点边界重校验，不能直接把未获FileCheckpointSaver serde白名单放行的planning DTO写入checkpoint。交付独立进程恢复用例，检查证据账本、问题、预算、候选来源和模型调用回执，而不只测内存图。
