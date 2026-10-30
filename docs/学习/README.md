# B/C 高代码学习入口

> 2026-10-29。正式路线为 Python＋LangChain／LangGraph 在 AgentArts 云端托管。低代码画布操作原稿已归档；B/C 的角色、14 个三天节点及六周各 120h 容量不变，不增加独立学习时段。

## 本轮交接先读

开始本轮开发前先读[BC 开发交接与 MCP 接入说明](../协作/BC开发交接与MCP接入说明.md)：本项目使用 MCP 工具协议、公网中转和本地 connector，不是普通 HTTP 接口直连。可先运行无数据库／无模型的离线契约检查，真实平台调用仍需独立云端工程及执行端就绪。API01—API08 已确认，工具／运行映射以共享 v0.2 为准；R01 视觉、R02 对话入口、review 独立复核不得串线。

## 先学什么

| 次序 | 官方资料 | 最小完成证据 |
| --- | --- | --- |
| 1 | [AgentArts SDK](https://support.huaweicloud.com/highcode-agentarts/agentarts_10_037.html) | 分清云端 Agent 工程、业务后端和中转三个运行环境 |
| 2 | [LangGraph 概览](https://docs.langchain.com/oss/python/langgraph/overview) | 用 Python 函数、状态与条件边表达分支；理解工具和模型差别 |
| 3 | [CLI](https://support.huaweicloud.com/highcode-agentarts/agentarts_10_039.html)、[托管运行时](https://support.huaweicloud.com/highcode-agentarts/agentarts_10_031.html) | 记录依赖锁、镜像架构、入口／探针、实际运行时与版本 |
| 4 | [高代码调用](https://support.huaweicloud.com/highcode-agentarts/agentarts_10_130.html) | 服务器端传参、解析完整终态，保留成功和失败样例 |
| 5 | [LangChain MCP](https://docs.langchain.com/oss/python/langchain/mcp) | 在锁定版本下取工具结果，业务错误不当成空库存；凭据不进入模型消息 |
| 6 | [LangGraph 持久化](https://docs.langchain.com/oss/python/langgraph/persistence) | 区分业务 thread／云端 session／checkpoint，稳定工具 ID 不因重试变化 |

第一项练习只做“明确文本输入 → 云端代码调用 → 结构化输出”，再加一个受控工具；fixture 和真实模型调用分别留证。安装／发布不在本文整理过程中执行。不要把低代码变量选择器、标量全局变量、HTTP 节点 50s 或单个菜单操作搬到高代码实现。

## 按成员执行

- [B 的三天节点路线](B_AgentArts学习路线_三天节点详版.md)：识图、菜谱、入口、一次修订及发布。
- [C 的三天节点路线](C_AgentArts学习路线_三天节点详版.md)：知识、健康、夜间、独立复核与评测。
- [部署与云地联动](../开发/AgentArts高代码部署与云地联动.md)：两人共用的部署步骤与中转关系。

## 每次交接必须留下什么

代码／镜像版本、依赖锁、逻辑模块、输入输出 schema、模型／知识版本、endpoint 与鉴权种类、脱敏请求／响应、Trace、失败分支和未测范围。不得交付真实密钥；界面预览、fixture、发布调用和真实工具联动分别标记。

request_id／context_id 是追踪与授权引用，result_ref 是本地草稿引用，均不等于凭据。业务未知值用 null，不把空数组、0、未知和工具失败混用。云端只提交草稿和受限审核记录，最终用户确认与事务在本地。

[返回总导航](../README.md)
