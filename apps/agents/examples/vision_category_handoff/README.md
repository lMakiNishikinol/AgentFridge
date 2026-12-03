# ① 食品类别与交给②的联验样例

[cases.json](cases.json) 包含四类合成图和一个空结果反例。每项分别记录样例标注、图片摘要、固定模型响应和可验证的预期结果。[expected-output.json](expected-output.json) 提供逐项可对照的 R01 内容、设备子图状态和②调用记录。标注只用于审阅证据。设备子图收到的输入只有单图和请求关联。

| 样例 | 图中证据 | 实测 R01 | 设备子图和② |
| --- | --- | --- | --- |
| `food` | 一枚番茄 | `identified`，一项「番茄」 | ②离线替身收到一项分析请求 |
| `explicit_non_food` | 只有钥匙，样例标注明确为非食品 | `no_food_evidence`，空列表 | 等待身份信息，②调用 0 次 |
| `uncertain_content` | 截断罐身，内容无法确认 | `needs_input`，保留未知项、候选与补拍建议 | 等待身份信息，②调用 0 次 |
| `multiple_foods` | 独立摆放的番茄和苹果 | `identified`，两项分别保留 | 等待确认，②调用 0 次 |
| `empty_result_counterexample` | 与食品用例使用同一张番茄图，固定响应改为空 | `no_food_evidence`，空列表 | 等待身份信息，②调用 0 次 |

**空结果只能说明本次观察缺少食品证据。** 钥匙样例和番茄空结果反例有相同的 R01 状态及空列表。钥匙的明确非食品结论来自独立样例标注。现有 R01 无法凭空列表区分这两种情况。

**多食品先确认清单。** 即使两个名称均识别且 R01 为 `identified`，设备子图仍返回 `waiting_user` 和 `food_identity`，②调用为零。清单按本次食品顺序保留。样例的 `handoff_example` 示意确认前后如何定位观察和逐项检查分析条件。正式确认还需由可信调用层提供固定观察产物的引用、版本及内容摘要，并核对逐项定位与本次观察一致。已实测的范围到确认前拦截为止，确认回传及确认后接线由可信调用层负责。

## 从干净检出复跑

在仓库根目录使用 Python 3.12 虚拟环境。首次安装依赖需要访问 Python 包索引。[隔离环境配置](../single_image_vision/README.md#从干净检出复跑)。

```sh
python -B -m pip install ./packages/bridge-contracts ./packages/nutrition-core './apps/agents[dev]'
python -B apps/agents/scripts/check_vision_category_handoff.py --output vision-category-report.json
python -B -m pytest --noconftest -q apps/agents/tests/test_vision_category_handoff_fixtures.py --basetemp .vision-category-test
```

`--output` 创建新文件，省略时将完整 JSON 写到标准输出。脚本通过现有①和设备子图，分别记录 R01、调用方状态及②替身收到的请求。专项测试逐项比对预期输出。识图使用固定响应，②替身只记录调用并返回缺重量的样例结果。验收范围限于离线输入与分支行为。
