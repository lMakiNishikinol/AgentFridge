# ③ household-profile-draft · v2

触发：可信 R02 主入口交付家庭画像与用户原话。

证据：仅用本轮逐字原话；现有画像只供理解，不能把行为推测变成明确限制。

字段：长期变化放 `changes`（`excluded_foods` / `preferences`，原样用这两个键名），
当次要求放 `current_excluded_foods` / `current_preferences` + `current_quote`。
没有的字段就别写，不要另造 `current_conditions`、`household_*` 这类名字。
省略字段保持原值，明确清空才传空列表。个体营养目标没有明确数值时保持未知。
每个变更字段提供 field_quotes，值是原话字符串（不是数组）。

补问：长期/当次意图不清、缺少目标来源、推测纠正缺绑定引用时填 missing_fields 与 question。
失败：模型失败、原话不符、无授权上下文或版本、请求过期；不得声明已经保存。
