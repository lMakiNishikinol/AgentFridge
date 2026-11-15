# B 候选功能交接与独立审阅

基线为尚未合入main的PR #32：`d626700fd18cab4f34294c4dcd81bd85533754e5`。本分支只在隔离工作区收敛B交付，不改写专项分支，不合并main。依赖PR #32，不能将本批功能描述为已进入主干。

## 原始交付与审阅修复

| 内容 | 原始提交 |
| --- | --- |
| 营养RAG验收，PR #33 | 92230372911cb688e9f2e30bb7719835e80f9d5a |
| 调用方明确选择演示 | 7eecac356fdd0d39376fc566ed875330f906384c |
| 失败选择保留独立事实 | 5670155b7a5a6dad4c2115e666576eb35c141c47 |
| edge包单帧适配 | 48db1949f65bfb3bdeed5508e8e3e60348b7b2fb |
| 存储选择一致性，PR #34 | 97d1839938ebdad54e46489d812c4247bf3d963d |
| 存储拒绝未决/多适用候选 | b8a193f3f0c5400cac195a6f406b290057ddbf74 |
| 目录/营养身份核对，PR #35 | 18461d98570037df6173b48edc20c7f6af31ffaa |

独立审阅发现并修复两项问题：

1. local_choice在记录不存在、生熟不符或缺状态时短路创建结果，丢掉原图已有的剩菜拒绝及标签证据。现复用assess_leftovers与StorageAdvice，保留拒绝、日期、来源及重量；不触发RAG/份量计算，不改阈值。
2. PR #34只检查选中项eligible，仍能接受整个查询存在多个eligible/pending却标matched的矛盾载荷。现核对查询种类、引用唯一性、资格字段和竞争范围；保留未选择历史及旧无snapshot兼容。全部摘要正确重算的反例仍会被拒绝，不依赖损坏摘要触发。

## 主协调实际复验

- 固定①提交独立检出，注入PR #32实际edge校验器：215 passed；没有skip掉edge集成测试。
- PR #34原提交：179 passed，但审阅发现上述遗漏，不能以通过数代替完整性审阅。
- 本集成树：agents + nutrition-core **496 passed**；所有edge测试指向同一检出实际contract.py。
- 本集成树：analysis_data + catalog + T06 + 公共分析契约 **327 passed**。数据库连接由既有离线fixture阻断，未运行真实库或迁移。
- 修复后的两步演示复跑通过：一次Mock请求；第一步营养null，第二步按合成每100g 25 kcal及250g得到62.50 kcal。两步原输入相同，backend_confirmed始终false。
- 名称覆盖统计独立复算为2/0/276；JSON/CSV均278条且ID集合一致。报告中字段逐项一致属于专项核对，不是重新审核外部网页营养值。

以上验证使用现有隔离解释器和本集成src明确PYTHONPATH，不能冒称本集成树已重新安装全新wheel。原②交付有wheel证据；本轮独立复验侧重修复后的源码行为。

## 功能与运行边界

①适配只读验证metadata/source/全部图片和路径，按显式crop_frame_id选一张图，保留原帧旁路。绑定、版本和media_ref由调用方显式提供；来源文件不构成鉴权，backend_acceptance_verified/inventory_applied仍false。不得启动Publisher或把candidate当confirmed事件。

营养RAG只提供身份候选，确认适配使用当前本地完整记录；选择理由、raw/effective input、目录摘要及used_record单独保留。backend_confirmed=false只表示本地选择演示，不能转换为后端逐项可信确认。该包装输出不是生产ResultSubmission；调用层尚需从真实任务、固定视图和授权构造可信提交，不能伪造字段来补齐。

目录仅有演示种子，278条营养记录没有经过确认的正式food_id关联。名称相交不等于身份确认，food_id与nutrition record_id保持分开。同名生熟记录、来源版本、用途条件仍须分别选择。没有新增映射表或数据导入。

## 复验命令

在本检出根目录，先把TEMP/TMP/cache指向项目内，关闭tracing和自动pytest插件，并将本检出agents/bridge/core源码目录加入PYTHONPATH。使用现有Python 3.12环境：

```powershell
$env:AGENTFRIDGE_EDGE_CONTRACT = "$PWD/apps/backend/edge/edge/contract.py"
python -B -m pytest apps/agents/tests packages/nutrition-core/tests -q -p no:cacheprovider --basetemp=.local/pytest-agents
```

在apps/backend应用目录运行：

```powershell
python -B -m pytest tests/analysis_data tests/catalog tests/nutrition_core ../../packages/bridge-contracts/tests/test_analysis.py -q -p no:cacheprovider --basetemp=../../.local/pytest-backend
```

未调用HTTP服务、Milvus、摄像头、YOLO、模型或真实数据库，未执行迁移、发布、ACK或库存变更。可选择本集成PR收口或原专项PR分别整合，避免重复合入。
