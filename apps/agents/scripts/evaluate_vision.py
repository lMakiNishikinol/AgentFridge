"""独立的①离线评测入口；无模型 Provider、认证读取或网络调用。"""

import argparse
import json
from pathlib import Path

from fridge_agents.config import Workspace


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    workspace = Workspace(args.workspace)
    workspace.configure_process()
    from fridge_agents.vision.evaluation import EvaluationManifest, evaluate_saved
    manifest_path, output = workspace.inside(args.manifest), workspace.inside(args.output)
    manifest = EvaluationManifest.model_validate_json(manifest_path.read_text(encoding="utf-8-sig"))
    protected = {manifest_path}
    for case in manifest.cases:
        protected.update({workspace.inside(case.image), workspace.inside(case.prediction)})
    if output in protected or output.exists():
        raise ValueError("评测输出必须是新文件，不能覆盖资料或已有结果")
    report = evaluate_saved(manifest, workspace)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print(f"离线评测完成：{len(report['cases'])} 例；外部请求 0；结果 {output}")
    return 1 if any(not row["valid"] for row in report["cases"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
