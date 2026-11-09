"""可预期错误保持独立，不伪装为成功的空食品列表。"""

from pydantic import BaseModel, ConfigDict


class AgentError(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str
    message: str


class AgentFailure(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.detail = AgentError(code=code, message=message)
