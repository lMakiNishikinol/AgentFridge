# 接口冻结记录：以 A 的字段冻结补充为准

## 当前生效决定

A 已交付《B_候选资格与资料清单_字段冻结补充.md》，②已独立接受。本专项按下列结构实现，不再等待旧提案确认：

- candidate.eligibility 是字符串 eligible / needs_input / ineligible；missing_fields、reasons、assessment_version 独立保存。
- data_view.eligibility 是实时有效性对象，与候选适用性分开；不使用旧提案的 publication_state 字段名。
- 新 manifest 使用 analysis-data-view-v2，完整记录为 ref+record。kind 为 nutrition_record / storage_rule / source_version，不使用旧提案的其他 kind。
- ref.content_digest 对完整 record 计算，record 内来源引用参与摘要。references 按营养、规则、来源三组顺序投影，组内顺序保持冻结顺序。
- version 保留 JSON 类型，整数1和字符串"1"不相等，布尔值拒绝。
- v1 原样校验与读取，不转换结构、不重算覆盖引用。未知 schema_version 拒绝。需要 v1 转 v2 或按旧来源重新发布时由 A 提供显式适配。
- 实时 eligibility 不进入逐条和整体摘要，任何发布仍须 A 的事务内权威核验。

以下保留最初提交 A 的两项差异作为历史提案，已被上述冻结决定取代，不是当前接口。

## 历史提案（已被取代）

状态：待 A 冻结。仅本专项提案，不代表②或公共 DTO 已接受。完整授权读自 main 的交接文档（交接提交 257ec38），代码严格基于 cacd0244a7eeaf11aa0a86412f40ce067d4867d6，不引入后续文档或其他专项代码。

## 差异一：适用性与发布状态必须分开

此前①②协调的 candidate.eligibility 是资料适用性：

```json
{"status":"needs_input","missing_fields":["food_state"],"reasons":[],"assessment_version":"<实际评估版本>"}
```

status 仅 eligible / needs_input / ineligible。不表示授权有效或可发布，也不要求全部营养值非空。

A 实施答复中的顶层 eligibility 则是视图当前发布状态：eligible / expired / withdrawn / revoked / superseded / unverifiable，附 can_publish、reason_codes、view_revision、authority_revision、checked_at、valid_until。

建议冻结：候选继续使用 candidate.eligibility；顶层改名 publication_state，保留 A 定义的发布字段。不得把候选 eligible 当成发布授权。发布状态不参与 immutable manifest_digest，且发布事务必须重新核验，不能相信此前返回的 can_publish。

待 A 确认名称及公共 DTO。内部实现使用 CandidateEligibility 和 PublicationState 两个不同类型；公共转换明确抛出 INTERFACE_NOT_FROZEN，不假装已接线。

## 差异二：manifest 引用与完整内容的对应关系

原协调结构的引用为 kind/id/version/content_digest；A答复样例把完整营养/规则记录和 source_versions 分别列出，尚需统一映射和摘要范围。

建议冻结内部封装（不是已发布公共结构）：

```json
{
  "ref":{"kind":"nutrition_reference","id":"example","version":"1","content_digest":"<64位真实摘要>"},
  "payload":{"food_name":"示例","basis":{"kind":"per_100g","quantity":"100","unit":"g"},"nutrients":{"fiber_g":null}},
  "source_refs":[{"kind":"source","id":"source_example","version":"7","content_digest":"<64位真实摘要>"}]
}
```

kind 仅 nutrition_reference / storage_rule / source；分别有各自版本，不能拿目录版本代替。引用身份键为 (kind,id,version)，相同键不同摘要拒绝。content_digest 覆盖完整 payload 和按固定顺序保存的 source_refs，避免引用关系变了却摘要不变。来源的 payload 本身完整冻结；来源摘要不能冒充营养记录摘要。

manifest 的 nutrition_records、storage_rules、source_versions 都采用该封装，或由 A 固定等价的一一映射。所有 source_refs 必须在同一 manifest 中存在并且摘要一致；来源传递依赖闭包完整，空营养或规则集合保留为空。所选条目的完整内容一次冻结；后续查询不扩 manifest、不查 latest。整个 manifest 另按 A 的 canonical JSON 规则生成 manifest_digest。

待 A 冻结每种完整 payload 的最终字段及摘要边界。内部使用独立存储表示并验证完整性，不直接输出为 analysis-data-view-v1。名称选择、单位转换、算法和 RAG 不由数据库专项决定。

## 可复制回复

请 A 分别冻结：
1. candidate.eligibility 保持适用性三态；顶层视图资格改为 publication_state，是否接受？
2. manifest 三类条目以 ref+payload+source_refs 一一绑定；content_digest 覆盖 payload 与 source_refs，manifest_digest 覆盖完整清单和绑定，是否接受？

冻结前不修改公共契约，不注册入口；内部存储和离线测试按授权继续。
