"""①专属离线事件包操作入口；仅校验或重放，无真实模型调用分支。"""

import argparse
import importlib.util
import json
import os
from pathlib import Path
import sys
import uuid

# 直接运行脚本也必须导入本 checkout，避免共享 editable 环境指向旧代码。
ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "apps/agents/src"), str(ROOT / "packages/bridge-contracts/src")]
EDGE_CONTRACT = ROOT / "apps/backend/edge/edge/contract.py"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ["workspace", "packet-dir", "binding", "media-refs", "output-dir"]:
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--edge-contract", type=Path, help="可信校验模块，默认使用当前 checkout")
    parser.add_argument("--crop-frame-id", required=True)
    parser.add_argument("--replay-response", type=Path)
    parser.add_argument("--replay-metadata", type=Path)
    args = parser.parse_args(argv)
    from fridge_agents.config import Workspace
    from fridge_agents.errors import AgentFailure
    stage = None
    try:
        workspace = Workspace(args.workspace)
        workspace.configure_process()
        output = workspace.inside(args.output_dir)
        packet = workspace.inside(args.packet_dir)
        inputs = [workspace.inside(value) for value in [args.binding, args.media_refs, args.edge_contract,
                   args.replay_response, args.replay_metadata] if value is not None]
        if (output.exists() or output.is_relative_to(packet) or packet.is_relative_to(output)
                or any(value.is_relative_to(output) for value in inputs)):
            raise ValueError("输出必须是全新目录，不得覆盖或位于事件包及输入内")
        artifacts = {"observation.json": None, "r01.json": None}
        report = {"status": "failed", "mode": "replay" if args.replay_response else "validate_only",
                  "backend_acceptance_verified": False, "inventory_applied": False,
                  "real_model_called": False}
        code = 1
        try:
            if bool(args.replay_response) != bool(args.replay_metadata):
                raise AgentFailure("REPLAY_ARGUMENTS_REQUIRED", "重放响应和重放元数据必须同时提供")

            def read_json(path, label):
                target = workspace.inside(path)
                if not target.is_file():
                    raise AgentFailure("INPUT_FILE_MISSING", f"缺少{label}文件")
                try:
                    return json.loads(target.read_text(encoding="utf-8-sig"))
                except (ValueError, UnicodeError) as exc:
                    raise AgentFailure("INVALID_INPUT_JSON", f"{label}不是有效 JSON") from exc

            binding = read_json(args.binding, "绑定")
            refs = read_json(args.media_refs, "媒体映射")
            contract = workspace.inside(args.edge_contract) if args.edge_contract else EDGE_CONTRACT
            if not contract.is_file():
                raise AgentFailure("EDGE_VALIDATOR_MISSING", "缺少实际 edge/contract.py")
            # 显式可信代码路径；只加载 contract.py，不触发 edge 包运行时初始化。
            module_name = f"vision_edge_contract_{uuid.uuid4().hex}"
            spec = importlib.util.spec_from_file_location(
                module_name, contract, submodule_search_locations=[str(contract.parent)],
            )
            module = importlib.util.module_from_spec(spec)
            sys.modules[module_name] = module
            try:
                spec.loader.exec_module(module)
            finally:
                for name in tuple(sys.modules):
                    if name == module_name or name.startswith(module_name + "."):
                        sys.modules.pop(name)
            from fridge_agents.vision.edge_adapter import adapt_edge_packet
            adapted = adapt_edge_packet(packet, workspace=workspace, binding=binding,
                crop_frame_id=args.crop_frame_id, media_refs=refs, validate_packet=module.validate_packet)
            artifacts.update({"vision_input.json": adapted.vision_input.model_dump(mode="json"),
                              "sidecar.json": adapted.sidecar})
            report["packet_validation"] = "passed"
            if args.replay_response:
                from fridge_agents.vision.providers import ReplayProvider
                from fridge_agents.vision.graph import build_vision_agent
                state = build_vision_agent(ReplayProvider(workspace, args.replay_response,
                    args.replay_metadata), workspace).invoke({"input": adapted.vision_input})
                result = state["result"]
                artifacts["observation.json"] = result.model_dump(mode="json")
                artifacts["r01.json"] = result.response.model_dump(mode="json") if result.response else None
                report["trace"] = state["trace"]
                if result.error:
                    raise AgentFailure(result.error.code, result.error.message)
                report["status"] = "replay_succeeded"
                report["r01_state"] = result.response.state
            else:
                report["status"] = "validated_only"
            code = 0
        except AgentFailure as exc:
            report["error"] = exc.detail.model_dump()
        except Exception:
            report["error"] = {"code": "LOCAL_PROCESSING_FAILED", "message": "本地输入读取或校验器加载失败；未执行真实调用"}
        artifacts["result.json"] = report
        output.parent.mkdir(parents=True, exist_ok=True)
        stage = workspace.inside(output.parent / f".edge-vision-{uuid.uuid4().hex}")
        stage.mkdir()
        for name, value in artifacts.items():
            (stage / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.rename(stage, output)
        stage = None
        print(f"{report['status']}：{output}")
        if report.get("error"):
            print(f"{report['error']['code']}：{report['error']['message']}")
        return code
    except Exception:
        print("OUTPUT_OR_WORKSPACE_REJECTED：工作区/路径不合法，输出已存在或无法安全写入；未生成成功标记")
        return 2
    finally:
        if stage is not None:
            # 仅删除本次创建目录里的已知产物，不递归删除或处理输入目录。
            for name in ["vision_input.json", "sidecar.json", "observation.json", "r01.json", "result.json"]:
                (stage / name).unlink(missing_ok=True)
            stage.rmdir()


if __name__ == "__main__":
    raise SystemExit(main())
