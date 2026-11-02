import json
from pathlib import Path

from fridge_bridge.vision import (
    VisionRequest,
    VisionObservation,
    validate_observation,
)


# 1. 指定样例文件位置：相对于运行命令时的项目根目录。
fixture_path = Path(
    "packages/bridge-contracts/fixtures/handoff_v0.2.json"
)

# 2. 读取文件，得到一段文本。
text = fixture_path.read_text(encoding="utf-8")

# 3. 把 JSON 文本转换成 Python 字典。
data = json.loads(text)

# 4. 从字典中取出 R01 的样例。
case = data["runtime"]["R01"]

# 5. 分别检查请求、响应是否符合团队的数据模型。
request = VisionRequest.model_validate(case["request"])
response = VisionObservation.model_validate(case["response"])

# 6. 检查结果是否属于本次请求，以及证据帧是否对应。
validate_observation(request, response)

# 7. 前面的检查没有抛出异常，才会执行到这里。
print("R01 请求和响应校验通过")
print("事件编号：", request.event_id)
print("识别状态：", response.state)
print("缺失信息：", response.missing_fields)

# 复制响应，只修改副本的事件编号。
wrong_response = response.model_copy(
    update={"event_id": "event_wrong"}
)

try:
    # 请求属于 event_1，错误响应属于 event_wrong。
    validate_observation(request, wrong_response)
except ValueError as error:
    print("成功拦截错误事件：", error)
else:
    raise AssertionError("应该拒绝错误事件，但检查没有报错")