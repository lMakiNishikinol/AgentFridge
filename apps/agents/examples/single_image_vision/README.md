# ① 单图识别联验样例

[cases.json](cases.json) 提供四组完整的 `VisionInput`、Provider 行为和预期结果。每个请求都带有独立的事件、任务、运行和帧标识，图片路径相对于 `apps/agents/examples/`。图片使用合成素材，成功和不确定来自固定响应，模型超时在 Provider 边界注入。

| 样例 | 输入与 Provider 行为 | 应观察到的结果 |
| --- | --- | --- |
| `success` | 合成番茄 PNG，固定返回「西红柿」一件 | R01 为 `identified`，保留原名和规范化依据，规范名为「番茄」，数量为 `"1"`，单位为 `piece` |
| `uncertain` | 截断罐身，固定返回两个候选和补拍建议 | R01 为 `needs_input`，保留候选、名称／分类／数量缺口，名称、数量、单位为 `null` |
| `bad_image` | 截断的 PNG，SHA-256 与请求吻合 | `INVALID_INPUT`，停在 `check_input`，Provider 调用 0 次，R01 响应为 `null` |
| `model_failure` | 有效 PNG，Provider 注入超时 | `MODEL_TIMEOUT`，停在 `recognize_and_validate`，Provider 调用 1 次，R01 响应为 `null` |

从仓库根目录用 Python 3.12 运行。初次配置可按[现有离线样例的依赖安装说明](../auxiliary_vision/README.md#从干净检出复跑)建立隔离环境。

```sh
python -B apps/agents/scripts/check_single_image_vision.py
python -B apps/agents/scripts/check_single_image_vision.py --case model_failure
```

可用 `--output <新文件路径>` 保存完整报告。报告包含实际输入、固定响应或注入故障、Provider 调用次数、执行阶段和①内部结果，允许调用方检查成功与失败的分支。预期故障正确出现时该联验用例通过，任一结果偏离预期时命令返回非零。

联验入口为 `build_vision_agent(...).invoke({"input": ...})`。报告中的 `real_model_called`、`backend_acceptance_verified` 和 `inventory_applied` 均为 `false`。
