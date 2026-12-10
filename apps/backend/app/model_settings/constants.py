"""模型名称的共享约束：配置默认值、请求校验与迁移列宽使用同一份规则。

这里只放形状约束，不含任何具体模型名；具体模型名只出现在 ``app.core.config``
的默认值处，业务逻辑一律按字段名读取。
"""

# 单行表的固定主键：并发写入只会命中这一行。
SINGLETON_ID = "default"

MODEL_NAME_MAX_LENGTH = 128
# 首字符必须是字母或数字，其余允许字母、数字与 . _ : / -（模型名常见形态）。
MODEL_NAME_PATTERN = rf"^[A-Za-z0-9][A-Za-z0-9._:/-]{{0,{MODEL_NAME_MAX_LENGTH - 1}}}$"

VISION_MODEL = "vision_model"
CHAT_MODEL = "chat_model"
EMBEDDING_MODEL = "embedding_model"
MODEL_FIELDS = (VISION_MODEL, CHAT_MODEL, EMBEDDING_MODEL)
