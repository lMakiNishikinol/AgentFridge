# 主图与辅助图离线对照

从仓库内的两个合成 PNG 验证同一事件的两张图如何进入同一条食品观察。第 100 帧是单图事件包的裁剪图，第 110 帧是具备样例复核记录的完整罐身。图片、事件 ID、轨迹、缺帧记录和识别响应均为专门构造的样例。此前本地回放使用第 4428、4438 帧，另有第 4472 帧断档和第 39／59 帧换件。本目录只复现这些情况的流程，结论限于固定响应与合成证据。

| 样例 | 作用 |
| --- | --- |
| [sample.json](sample.json) | 事件绑定、帧号与 SHA-256、同件及换件标注、缺帧记录、固定响应 |
| [主图](packet/demo-crop-100.png) · [主图原帧](primary-source.png) · [辅助图](auxiliary.png) | 可解码的合成 PNG。正式单图包布局在 [packet/](packet/) |
| [换件图](swap.png) · [断档后图片](after-gap.png) | 辅助图拒收用的独立合成取景 |
| [单主图输入输出](example-primary_only.json) · [双图输入输出](example-primary_with_auxiliary.json) · [同轨换件回退](example-conflicting_identity.json) | 完整事件绑定、输入帧和结果。主图输入固定返回「不确定」，双图输入固定返回「可乐」，两组各一条食品观察，数量均为 `null` |

## 从干净检出复跑

在仓库根目录使用 Python 3.12。Windows 上沿用项目工作区要求，将检出、环境和输出放在非系统盘。首次安装需要访问 Python 包索引，随后脚本和专项测试可离线运行。

PowerShell

```powershell
$run = 'build/auxiliary-vision'
New-Item -ItemType Directory -Force "$run/tmp" | Out-Null
$env:TEMP = (Resolve-Path "$run/tmp").Path
$env:TMP = $env:TEMP
$env:TMPDIR = $env:TEMP
$env:PIP_CACHE_DIR = "$env:TEMP/pip-cache"
$env:PYTHONDONTWRITEBYTECODE = '1'
py -3.12 -B -m venv "$run/venv"
$python = "$run/venv/Scripts/python.exe"
& $python -B -m pip install ./packages/bridge-contracts ./packages/nutrition-core './apps/agents[dev]'
& $python -B apps/agents/scripts/demo_auxiliary_vision.py --output "$run/report.json"
& $python -B -m pytest --noconftest -q apps/agents/tests/test_vision_auxiliary_demo.py --basetemp "$run/test-tmp"
```

macOS／Linux

```sh
run="$PWD/build/auxiliary-vision"
mkdir -p "$run/tmp"
export TMPDIR="$run/tmp" PIP_CACHE_DIR="$run/tmp/pip-cache" PYTHONDONTWRITEBYTECODE=1
python3.12 -B -m venv "$run/venv"
"$run/venv/bin/python" -B -m pip install ./packages/bridge-contracts ./packages/nutrition-core './apps/agents[dev]'
"$run/venv/bin/python" -B apps/agents/scripts/demo_auxiliary_vision.py --output "$run/report.json"
"$run/venv/bin/python" -B -m pytest --noconftest -q apps/agents/tests/test_vision_auxiliary_demo.py --basetemp "$run/test-tmp"
```

`--output` 只创建新文件。省略它可直接查看 JSON。报告的 `unexpected_cases` 应为空。报告同时验证缺图、摘要不符、跨事件、同轨换件和轨迹断档的主图回退。若已批准的辅助图片实际丢失或被替换，报告仍保留回退结果，命令返回非零以标记双图用例未达预期。

单图和回退复用 edge 包校验、①识图图和 R01 映射。双图在独立脚本内校验辅助帧并记录固定响应实际引用的帧，复用①的结构化食品校验、规范化和数量规则。双图只输出演示观察，后端受理和库存标志均为 `false`。
