# 给 C 的③④改进交付包

> 2026-12-01。状态：待开发、待审核。基线：main `f4a4ba9420f01ce51f57268d51b37925e0f2aedd`。本包交付设计、节点Skill与AI执行指令，不包含新运行时实现、数据库迁移或真实联网验收。

关联 [Issue #65](https://github.com/lMakiNishikinol/AgentFridge/issues/65)、[首轮 #51](https://github.com/lMakiNishikinol/AgentFridge/issues/51)。#65明确C算法统一在planning开发；⑤及视觉交接本包仅说明依赖，不要求重写。

## 给 C 的使用顺序

1. 让你的AI先读本文件和[AI执行指令](AI执行指令.md)，然后读[设计与外部接入](设计与外部接入.md)，逐一查看下面原图和新图。
2. 四份Skill用于审核与后续节点加载：[健康访谈](skills/diet-health-interview/SKILL.md)、[画像总结](skills/profile-summary/SKILL.md)、[菜谱探索](skills/meal-exploration/SKILL.md)、[剩菜改造](skills/leftover-remix/SKILL.md)。它们现在尚未进入运行时白名单。
3. 按[验收清单](验收清单.md)逐阶段交付，核对[两位子agent自审记录](方案自审.md)的修复及剩余边界。对A依赖使用明确的离线替身，不能伪造真实调用成功。
4. 原实现细节和历史离线回归见[基线结构调研](../../../../审查/画像菜谱智能体结构调研_20261201.md)；本次交付未完事项与后续职责见[收尾核对](收尾核对_20261202.md)。后续目标以本包为准，原工作区设计草稿不作为第二份实施基线。

## 用户已确认的产品决定

- ③在交流前有默认信息：通用成年人饮食原则，数值目标为空，未提供的过敏、身体情况和限制仍未知。
- 用户说明身体情况、咨询饮食健康、主动建档或纠正画像时调起③。每轮只问一个关键问题，动态结束，允许暂停、续答、跳过可选项和确认部分画像。
- 个人身体描述保留为自述证据，确认适用范围后提炼家庭饮食限制。MVP仍是一个家庭、一台冰箱、一份家庭规划画像。
- 画像总结采用③内部子图，共用运行时，无写权限；独立review仍使用单独调用身份。
- ④支持新做、复热、剩菜改造。明确创新或本地可行候选覆盖不足时用Tavily扩展；允许没有完整参考配方的探索式创新，标明模型新增步骤。
- 探索配方先进入数据库独立实验区，用户制作后评分并明确反馈好吃，再转菜谱历史。不能把一次保存当作食用，也不设置隐藏的好吃分数阈值。

## 原链路与新链路图

| 图 | 用途 |
| --- | --- |
| [原③④及复核图](diagrams/baseline.mmd) · [SVG](diagrams/baseline.svg) | 基线源码已有节点与限制；③只有extract/draft，④只生成new |
| [新③与总结子图](diagrams/health-target.mmd) · [SVG](diagrams/health-target.svg) | 单智能体多轮HITL、证据更新、总结与确认 |
| [新④与剩菜/联网子图](diagrams/meal-target.mmd) · [SVG](diagrams/meal-target.svg) | 模型与程序边界、三种模式、搜索失败与补问出口 |
| [实验配方评分与转历史](diagrams/experiment-target.mmd) · [SVG](diagrams/experiment-target.svg) | 新增业务流程，需A提供正式存储及事务 |

Mermaid源码是图的唯一正文，直接在支持Mermaid的编辑器打开预览。原图是已核对源码的静态快照，新图是目标设计；连线不代表已接线。

新③预览：

![新③单体编排](diagrams/health-target.svg)

新④预览：

![新④单体编排](diagrams/meal-target.svg)

## 当前基线、责任与证据

③④、主图和部署工厂相对本轮先前检出 `bb93bae` 未发现源码差异；最新main新增其他演示，未把它们的回归数字当成本包证据。对应源码：[③](../../../../../apps/agents/src/fridge_agents/planning/health.py)、[④策略](../../../../../apps/agents/src/fridge_agents/planning/meal.py)、[④读取图](../../../../../apps/agents/src/fridge_agents/orchestration/meal.py)、[主图](../../../../../apps/agents/src/fridge_agents/orchestration/main.py)、[复核](../../../../../apps/agents/src/fridge_agents/planning/reviewer.py)、[加载器](../../../../../apps/agents/src/fridge_agents/planning/skills.py)。

C负责planning子图、模型提取、候选生成、排序、独立复核和离线样例；A负责R02/W08/worker、T01/T04/T05/W11、公共契约、模型授权、Tavily适配、数据库实验区、前端和部署；B负责②适用保存判断及食品分析。C可定义图内Protocol和DTO并交依赖卡，公共接口与迁移由A确认实施。

本包的双子agent自审是方案检查，不能代替B的人工/独立复跑或A的合并与真实联调。本分支仅供C阅读、开发和PR审查，不自动合并或发布。

交付检查：2026-12-01 四份Skill元数据校验通过，四张mmd实际渲染为SVG成功，当时12篇Markdown链接/新导航0错误。2026-12-02 增补调研报告及收尾记录后的检查口径见[收尾核对](收尾核对_20261202.md)。全仓仍有14项基线历史错误（9项旧链接、5项原导航遗漏），本次未修改其正文；不把全仓检查写成通过。没有运行新智能体实现或真实外部服务测试。
