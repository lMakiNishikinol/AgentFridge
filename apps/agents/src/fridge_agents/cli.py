"""可复现命令行入口。尽早设置工作区目录，业务模块延迟导入。"""

import argparse
import hashlib
import json
import os
from pathlib import Path

from fridge_agents.config import Workspace, find_workspace
from fridge_agents.errors import AgentFailure


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description="B 的两个独立 LangChain / LangGraph 子智能体")
    root.add_argument("--workspace", type=Path, help="全部输入、输出、缓存所在工作区")
    sub = root.add_subparsers(dest="agent", required=True)
    vision = sub.add_parser("vision", help="单图识别并生成 R01；默认真实调用千问")
    vision.add_argument("--image", type=Path, required=True)
    vision.add_argument("--request", type=Path, help="正式调用方提供的 R01 请求；不填则创建本地静态练习 ID")
    vision.add_argument("--model", default="qwen3.8-flash")
    vision.add_argument("--confirmed-leftover", action="store_true", help="调用方确认本次图片中的熟菜属于剩菜")
    vision.add_argument("--replay-response", type=Path)
    vision.add_argument("--metadata", type=Path)
    vision.add_argument("--output", type=Path, required=True)
    analysis = sub.add_parser("analysis", help="营养计算及保存建议；可选接入文档 RAG")
    analysis.add_argument("--input", type=Path, required=True)
    analysis.add_argument("--catalog", type=Path, default=Path("AgentFridge/apps/agents/data/catalog.json"))
    analysis.add_argument("--allow-fixture", action="store_true")
    analysis.add_argument("--output", type=Path, required=True)
    analysis.add_argument("--rag-index", type=Path, help="启用文档 RAG；未指定时不调用向量或回答模型")
    analysis.add_argument("--nutrition-rag-url", help="营养候选 RAG 服务地址；使用环境变量 RAG_API_TOKEN")
    indexing = sub.add_parser("rag-index", help="导入有来源的章节，真实调用向量模型并建库")
    indexing.add_argument("--corpus", type=Path, default=Path("AgentFridge/apps/agents/data/knowledge/official_guidance.json"))
    indexing.add_argument("--output", type=Path, required=True)
    indexing.add_argument("--overwrite", action="store_true")
    indexing.add_argument("--allow-fixture", action="store_true")
    query = sub.add_parser("rag-query", help="独立测试检索及带来源回答")
    query.add_argument("--input", type=Path, required=True, help="与 analysis 相同的输入模型")
    query.add_argument("--rag-index", type=Path, required=True)
    query.add_argument("--allow-fixture", action="store_true")
    query.add_argument("--output", type=Path, required=True)
    return root


def run_vision(args, workspace):
    from fridge_bridge.vision import VisionRequest
    from fridge_agents.vision.graph import build_vision_agent
    from fridge_agents.vision.providers import BailianCLIProvider, ReplayProvider
    from fridge_agents.vision.schemas import VisionInput

    if bool(args.replay_response) != bool(args.metadata):
        raise ValueError("重放时必须同时指定 --replay-response 和 --metadata")
    image = workspace.inside(args.image)
    if args.request:
        request = VisionRequest.model_validate_json(workspace.inside(args.request).read_text(encoding="utf-8-sig"))
    else:
        digest = hashlib.sha256(image.read_bytes()).hexdigest()
        tag = digest[:16]
        request = VisionRequest.model_validate({
            "request_id": f"static_request_{tag}", "task_id": f"static_task_{tag}",
            "event_id": f"static_event_{tag}", "observed_event_version": 1,
            "inference_run_id": f"static_infer_{tag}",
            "images": [{"frame_id": f"frame_{tag}", "media_ref": f"local_{tag}", "sha256": digest}],
        })
    provider = (ReplayProvider(workspace, args.replay_response, args.metadata) if args.replay_response
                else BailianCLIProvider(workspace, model=args.model))
    # 单图首版明确拒绝多帧，不构造重复图像映射。
    value = VisionInput(request=request, local_images={request.images[0].media_ref: image},
                        confirmed_leftover=True if args.confirmed_leftover else None)
    state = build_vision_agent(provider, workspace).invoke({"input": value})
    return {"agent": "vision", "local_static_ids": not bool(args.request),
            "request": request.model_dump(mode="json"),
            "result": state["result"].model_dump(mode="json"), "trace": state["trace"]}


def run_analysis(args, workspace):
    from fridge_agents.analysis.graph import build_analysis_agent
    from fridge_agents.analysis.tools import build_catalog_tools, load_catalog

    value = json.loads(workspace.inside(args.input).read_text(encoding="utf-8-sig"))
    catalog = load_catalog(workspace, args.catalog, allow_fixture=args.allow_fixture)
    rag_service = make_rag_service(args, workspace) if args.rag_index else None
    nutrition_rag = None
    if nutrition_rag_url := getattr(args, "nutrition_rag_url", None):
        from fridge_agents.analysis.nutrition_rag import NutritionRagClient
        nutrition_rag = NutritionRagClient(nutrition_rag_url, os.getenv("RAG_API_TOKEN", ""), catalog)
    state = build_analysis_agent(build_catalog_tools(catalog), rag_service, nutrition_rag=nutrition_rag).invoke({"input": value})
    bundle = {"agent": "analysis", "result": state["result"].model_dump(mode="json"), "trace": state["trace"]}
    if "nutrition_suggestions" in state:
        bundle["nutrition_suggestions"] = state["nutrition_suggestions"].model_dump(mode="json")
    if rag_service is not None:
        bundle["rag_usage"] = {"embedding_calls": rag_service.retriever.embeddings.calls,
                               "generation_calls": rag_service.provider.calls}
    return bundle


def make_rag_service(args, workspace):
    from fridge_agents.analysis.rag.chain import FoodRagService, answer_provider
    from fridge_agents.analysis.rag.embeddings import BailianEmbeddings
    from fridge_agents.analysis.rag.retriever import FoodRetriever
    from fridge_agents.analysis.rag.transport import BailianConnection
    connection = BailianConnection(workspace)
    embeddings = BailianEmbeddings(connection)
    retriever = FoodRetriever.load(workspace, args.rag_index, embeddings, allow_fixture=args.allow_fixture)
    # 回答模型由 RAG_ANSWER_PROVIDER 显式决定（默认 deepseek）；百炼连接只用于向量化。
    return FoodRagService(retriever, answer_provider(connection=connection))


def run_index(args, workspace):
    from fridge_agents.analysis.rag.embeddings import BailianEmbeddings
    from fridge_agents.analysis.rag.ingest import build_index, load_corpus
    from fridge_agents.analysis.rag.transport import BailianConnection
    corpus = load_corpus(workspace, args.corpus, allow_fixture=args.allow_fixture)
    embeddings = BailianEmbeddings(BailianConnection(workspace))
    index = build_index(corpus, workspace, embeddings, args.output, overwrite=args.overwrite)
    print(f"索引建立完成：{len(index.entries)} 个片段；{index.embedding.model}；{index.embedding.dimensions} 维；模式：{index.mode}")
    print(f"结果：{workspace.inside(args.output)}")
    print(json.dumps({"embedding_calls": embeddings.calls}, ensure_ascii=False))
    return 0


def run_rag_query(args, workspace):
    from fridge_agents.analysis.schemas import AnalysisInput
    from fridge_agents.analysis.rag.chain import query_from_analysis
    value = AnalysisInput.model_validate_json(workspace.inside(args.input).read_text(encoding="utf-8-sig"))
    service = make_rag_service(args, workspace)
    result = service.invoke(query_from_analysis(value))
    return {"agent": "rag", "result": result.model_dump(mode="json"),
            "embedding_calls": service.retriever.embeddings.calls,
            "generation_calls": service.provider.calls}


def main() -> int:
    args = parser().parse_args()
    try:
        workspace = Workspace(args.workspace or find_workspace())
        workspace.configure_process()
        output = workspace.inside(args.output)
        protected = [getattr(args, key, None) for key in
                     ["image", "request", "replay_response", "metadata", "input", "catalog", "corpus", "rag_index"]]
        if any(value is not None and output == workspace.inside(value) for value in protected):
            raise ValueError("输出不能覆盖输入图片、请求或资料文件")
        if args.agent == "rag-index":
            return run_index(args, workspace)
        runners = {"vision": run_vision, "analysis": run_analysis, "rag-query": run_rag_query}
        bundle = runners[args.agent](args, workspace)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(bundle, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        result = bundle["result"]
        if result.get("error"):
            print(f"失败：{result['error']['code']}；{result['error']['message']}")
            print(f"结果：{output}")
            return 1
        status = result.get("status") or result["response"]["state"]
        print(f"{args.agent} 完成：{status}；模式：{result['mode']}")
        print(f"结果：{output}")
        return 0
    except AgentFailure as exc:
        print(f"失败：{exc.detail.code}；{exc.detail.message}")
        return 1
    except (ValueError, OSError) as exc:
        # 不打印第三方异常详情；可能包含模型原文、个人文件路径或认证内容。
        if type(exc) is ValueError:
            print(f"输入或配置错误：{exc}")
        else:
            print(f"输入或配置错误（{type(exc).__name__}）；请检查路径、JSON 字段及参数。")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
