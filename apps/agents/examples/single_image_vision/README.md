# ① 单图识别联验样例

[cases.json](cases.json) 提供四组完整的 `VisionInput` 和 Provider 行为。[expected-output.json](expected-output.json) 保存四组预期输出，包括 R01 响应、内部食品观察、错误、执行轨迹和 Provider 调用次数。每个请求都带有独立的事件、任务、运行和帧标识，图片路径相对于 `apps/agents/examples/`。图片使用合成素材，成功和不确定来自固定响应，模型超时在 Provider 边界注入。

| 样例 | 输入与 Provider 行为 | 应观察到的结果 |
| --- | --- | --- |
| `success` | 合成番茄 PNG，固定返回「西红柿」一件 | R01 为 `identified`，保留原名和规范化依据，规范名为「番茄」，数量为 `"1"`，单位为 `piece` |
| `uncertain` | 截断罐身，固定返回两个候选和补拍建议 | R01 为 `needs_input`，保留候选、名称／分类／数量缺口，名称、数量、单位为 `null` |
| `bad_image` | 截断的 PNG，SHA-256 与请求吻合 | `INVALID_INPUT`，停在 `check_input`，Provider 调用 0 次，R01 响应为 `null` |
| `model_failure` | 有效 PNG，Provider 注入超时 | `MODEL_TIMEOUT`，停在 `recognize_and_validate`，Provider 调用 1 次，R01 响应为 `null` |

## 从干净检出复跑

在仓库根目录使用 Python 3.12 虚拟环境。首次安装依赖需要访问 Python 包索引。Windows 上的临时目录和虚拟环境设置见[离线环境配置](../auxiliary_vision/README.md#从干净检出复跑)。安装后可离线运行以下脚本与测试。

```sh
python -B -m pip install ./packages/bridge-contracts ./packages/nutrition-core './apps/agents[dev]'
python -B apps/agents/scripts/check_single_image_vision.py
python -B apps/agents/scripts/check_single_image_vision.py --case model_failure
python -B -m pytest --noconftest -q apps/agents/tests/test_single_image_vision_fixtures.py --basetemp build/single-image-vision-test
```

可用 `--output <新文件路径>` 保存完整报告。脚本核对 R01 状态、错误码、Provider 调用次数和最后执行的阶段，专项测试还将响应、内部观察、错误及执行轨迹与预期输出逐项比较。完整报告另保留请求、固定响应和模型追溯字段。预期故障正确出现时该联验用例通过。

联验入口为 `build_vision_agent(...).invoke({"input": ...})`。报告中的 `real_model_called`、`backend_acceptance_verified` 和 `inventory_applied` 均为 `false`。
