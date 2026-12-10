"""所有模型调用共用的输出纪律。

项目里各节点（③画像、④菜谱、普通查询、⑤夜间提取）各自维护提示词，但"少说废话、
只说结论"是同一件事，因此抽成共享片段。内容纪律只有一份，落在
`planning/instructions/reply-discipline/SKILL.md`；这里只补输出形态：

- `STRUCTURED_DISCIPLINE`：节点要 JSON 结果（③④⑤），禁止任何解释性文字与前后缀；
- `REPLY_DISCIPLINE`：节点只要一句自然语言回答（普通查询）。

混用会把结构化节点带偏成散文，所以两种都放在这里，由调用方按形态选一个。
"""

from fridge_agents.planning.skills import load_skill

DISCIPLINE = load_skill("reply-discipline")

STRUCTURED_DISCIPLINE = (
    DISCIPLINE.rstrip()
    + "\n\n结构化输出（必须遵守）：\n"
    "1. 只输出一个 JSON 对象，不要 Markdown 代码块、不要前后缀、不要注释、不要解释文字。\n"
    "2. 键与字段以上面给出的结构为准，不增加结构之外的字段。\n"
    "3. 数据不足时用结构里的字段表达（空数组、missing 字段），不额外写一段解释。"
)

REPLY_DISCIPLINE = (
    DISCIPLINE.rstrip()
    + "\n\n自然语言输出（必须遵守）：\n"
    "1. 回答只给结论，不给过程与流程说明。\n"
    "2. 一句能说清就不写三句；不给可选项清单，除非用户明确要选。"
)
