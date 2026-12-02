# 智能冰箱门口视觉交接

> 2026-12-02 分工更新：YOLO 边缘程序及本地测试工具改由 B 开发，A 执行视频采集、人工标注、离线评测与真机验收，C 继续负责③④⑤。当前交接见 [B 交接包](../B交接_20261202/README.md)。下文保留 2026-11-23 的代码与验证证据，不表示当前版本已经复验。

原交接日期为 2026-11-23，当时由 C 接续视觉复验；该后续分工已被上述确认替代。公共设备、业务和库存契约仍由 A 协调，B 同时维护边缘程序与①②。

从 [PR #47](https://github.com/lMakiNishikinol/AgentFridge/pull/47) 的交接内容开始；代码已随 squash 提交 `281360e` 进入 `main`，直接从 `origin/main` 开自己的任务分支。边缘与百炼代码锚点为 `8a54d8c`，其中**十段回放成绩对应 `1cd7ff9`**（`8a54d8c` 仅补启动互斥校验与测试，未改 pipeline 行为）。W04 正式接线由 [PR #46](https://github.com/lMakiNishikinol/AgentFridge/pull/46) 合入。合并代码即可交接，视觉达标与真机部署各自留证。

[复验步骤、首轮待办和故障定位](复验与接手清单.md) · [可移交的动作明细和视频摘要](evidence/20261123.json)

## 已完成的工作

| 环节 | 现有行为及入口 |
| --- | --- |
| 采集与运动 | 摄像头固定于门框顶部，俯拍门口通道，判断取放方向。YOLO ONNX、全局曝光补偿、MOG2 运动候选、短时光流和 IoU 跟踪在本地运行。遮挡长间隔后重新积累证据。见[边缘指南](../../../apps/backend/edge/README.md)。 |
| 单图包与发布 | 一次完整跨区产生一个事件，选本次同轨原帧裁出一张图。`source.json` 保存原帧 ID、捕获时间、像素尺寸、摘要和裁剪坐标。长间隔与发布失败会清掉该次证据；**撤回只清到触发撤回的那一帧**，若该帧是高置信度检测，理论上仍可能被下一次跨区选中为裁图来源（审查已登记为已知问题 1，见[清单](复验与接手清单.md)）。完整反向取放仍可独立上报。大背景框不能凭包含关系吞掉独立小运动；只有近期唯一且几何一致的运动轨迹才能交接起始侧。 |
| 候选与误报 | 弱框可参与轨迹，弱检测或纯运动证据不足时保留本地候选。仓库示例 `config.example.toml` 已默认带 `review_only_class_ids = [26]`（COCO 手提包），只有已存在的旧 `config.toml` 才需要手动补这一行。换模型要按新类别表重设。仅命中该列表的候选不会入上传队列。 |
| W04 到写库 | [设备路由](../../../apps/backend/app/devices/router.py)受理单图，校验设备身份、摘要、幂等键，持久化后返回 202。真实 worker 调用 B 的识图与食品分析子图，营养查找按条件走 RAG。W06 由用户确认，取出和放回显式关联原库存批次，保留原存放时间、有效期与营养。 |
| 云端识图 | [视觉 Provider](../../../apps/agents/src/fridge_agents/vision/bailian_http.py)复用 HTTP 客户端，R01 严格校验单图与 JSON。提示词明确不确定食材和空容器分支。每个动作只启动一次初始识图，未知结果走人工标注或关联补拍。 |

## 本轮代码改动清单

| 位置 | 改动 | 关键入口 |
| --- | --- | --- |
| 光流续跟（新增文件） | 只从真实非人体检测建种子，双向 LK + RANSAC 内点与变换范围校验；种子超过 3 秒、取流间断超过 0.5 秒或像素失配即丢弃。不创建新对象 | `apps/backend/edge/edge/flow.py` `SparseObjectFlow` |
| 运动与曝光 | MOG2 前按画面中位亮度补偿全局曝光变化，整幅闪变不作为独立运动物体；裁剪始终取未补偿的原帧 | `apps/backend/edge/edge/motion.py` |
| 候选与包含关系 | 大背景框须不超过运动块 3 倍面积才能凭包含关系合并，独立小运动不再被吞；持物框用交并比或包含比判运动证据 | `apps/backend/edge/edge/candidates.py` |
| 门区状态机 | 新增起始侧转移 `transfer_origin`（仅几何吻合且仍重看门区时生效）；长间隔后不沿用旧侧起始，返回 `gate_missing`；取消事件的时间戳只记录一次 | `apps/backend/edge/edge/zones.py` |
| 主流程 | 运动候选与检测/光流轨迹分开关联，避免未推理帧的手臂块抢占食品轨迹；撤回、长间隔、发布失败清该次证据；裁图只取本次轨迹仍在环形缓冲内的原帧 | `apps/backend/edge/edge/pipeline.py` `_handoff_motion_origin`、`_publish` |
| 配置 | 新增 `[detector] review_only_class_ids`（默认空）；与 `[publish] publish_motion_only=true` 启动期互斥 | `apps/backend/edge/edge/config.py` |
| 运行时与 CLI | 接入光流、曝光补偿与待审类别；`replay` 与 `run` 走同一流程 | `apps/backend/edge/edge/runtime.py`、`apps/backend/edge/edge/cli.py` |
| 云端识图 | Provider 改为进程复用 HTTP 客户端；提示词增加不确定食材与空容器分支；Schema 校验失败返回字段级 `message` | `apps/agents/src/fridge_agents/vision/bailian_http.py`、`prompts.py`、`graph.py` |
| 后端 | worker 退出时关闭 Provider 连接 | `apps/backend/app/devices/worker.py` |
| 测试 | 边缘新增/更新曝光、光流、候选、区域、流水线、配置、运行时与选择回归（`tests/test_cli.py` 本轮未改）；智能体新增单图 HTTP 校验回归 | `apps/backend/edge/tests/`、`apps/agents/tests/test_bailian_vision_http.py` |

## 复验结果与接手风险

| 轮次 | 匹配 / 224 | 漏报 | 重复 | 未匹配上报 | 证据范围 |
| --- | ---: | ---: | ---: | ---: | --- |
| 原始门框基线 | 69 | 155 | 1 | 0 | 十段边缘回放 |
| 收紧发布 `dc421d9` | 158 | 66 | 0 | 1 | 十段边缘回放及真实联验 |
| 并行复审 `1cd7ff9` | 156 | 68 | 0 | 0 | 十段原视频、107,436 帧，单图 outbox 核对 |

并行复审补回 5 个原漏报，同时丢失 7 个原命中。本地候选由 31 增至 75。剩余漏报集中在坚果、胡萝卜、袋装和遮挡物体。上轮单因素样本中，旧程序固定亮度后净补回 5 个动作，修复程序移除手臂后净补回 4 个，移除鞋子后净补回 1 个。以这些对照定位机制，整批成绩仍用原 MP4、原动作标签和原评分阈值。

上轮在单家庭、单冰箱的实际 W04、PostgreSQL、百炼、营养 RAG 与 W06 中受理 159 个单图事件（`evidence/20261123.json` 的 `guard.published` 可复算），并完成 150 次人工确认写库、62 次已有批次检查覆盖 42 个批次——后三项的数据源是 A 工作区 `.local/doorway-recall-guard-20261123`，证据表未收录，接手时向 A 索取，不要试图在 JSON 里对账。已知模型消耗 206,400 token，7 次视觉连接超时未返回 usage。最新轮另用 5 张历史裁图发起独立百炼调用，均返回 200，其中 4 张此前按格式失败处理、空袋返回无食品证据（证据表只记 `historical_invalid_responses_rejected.rejected=10`，口径与本条不同，不构成矛盾）。最新调用合计 7,115 token，其中图像输入 370 token。

边缘回归 172 项通过。智能体回归累计 515 项通过、3 项可选 SDK 跳过。当前证据覆盖合成俯拍视频、真实本地业务链路和云模型 HTTP。Neo5 实时取流、实际遮挡、热控、锁屏及 8h 稳定性仍待实机数据。真实 AgentArts 部署单独验收。

交接前复审在 Python 3.12.7 + opencv-python-headless 5.1 下重跑 `apps/backend/edge` 全量，172 项通过；未装 OpenCV 时 `tests/test_cli.py::test_replay_consumes_full_crossing_in_media_time` 会失败，复验前先按[清单](复验与接手清单.md)装视觉栈。
