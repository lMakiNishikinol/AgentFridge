"""① 的内部图：检查输入 → LangChain 视觉链 → R01 映射。"""

import hashlib
import json
from dataclasses import replace
from datetime import UTC, datetime
from typing import TypedDict

from langchain_core.runnables import RunnableLambda
from langgraph.graph import END, START, StateGraph
from PIL import Image, UnidentifiedImageError
from pydantic import ValidationError

from fridge_agents.config import Workspace
from fridge_agents.errors import AgentFailure
from fridge_agents.vision.prompts import VISION_PROMPT, PROMPT_VERSION
from fridge_agents.vision.normalization import NORMALIZATION_VERSION, normalize_food
from fridge_agents.vision.mapping import MAPPING_VERSION, map_observation
from fridge_agents.vision.providers import ProviderReply, VisionProvider
from fridge_agents.vision.schemas import FoodBatch, ObservedFood, VisionInput, VisionResult, VisionProvenance


class VisionState(TypedDict, total=False):
    input: VisionInput | dict
    reply: ProviderReply
    batch: FoodBatch
    foods: list[ObservedFood]
    provenance: VisionProvenance
    model_validation_errors: list[dict]
    result: VisionResult
    trace: list[str]


def build_vision_agent(provider: VisionProvider, workspace: Workspace):
    """返回可独立 invoke 的 CompiledStateGraph，不创建主智能体。"""

    def failure(state, stage, code, message):
        return {"result": VisionResult(mode=provider.mode,
                                       error={"code": code, "message": message}),
                "trace": [*state.get("trace", []), stage]}

    def check_input(state: VisionState):
        try:
            value = VisionInput.model_validate(state.get("input"))
            # Pydantic 默认信任已有模型实例；序列化后重验嵌套模型，
            # 同时避免解析路径时改写调用方持有的可变对象。
            value = VisionInput.model_validate(value.model_dump(warnings=False))
            if len(value.request.images) != 1:
                raise AgentFailure("MULTIFRAME_UNSUPPORTED", "当前 CLI 适配器只支持单图；未进行多帧计数")
            frame = value.request.images[0]
            if set(value.local_images) != {frame.media_ref}:
                raise AgentFailure("MEDIA_MAPPING_INVALID", "本地图片映射与请求不一致")
            image = workspace.inside(value.local_images[frame.media_ref])
            if image.stat().st_size > 20 * 1024 * 1024:
                raise AgentFailure("IMAGE_TOO_LARGE", "首版图片大小上限为 20 MiB")
            if hashlib.sha256(image.read_bytes()).hexdigest() != frame.sha256:
                raise AgentFailure("IMAGE_HASH_MISMATCH", "图片摘要与 R01 请求不一致")
            with Image.open(image) as opened:
                if opened.format not in {"JPEG", "PNG", "WEBP"}:
                    raise AgentFailure("IMAGE_FORMAT_UNSUPPORTED", "首版支持 JPEG、PNG、WEBP")
                opened.verify()
            value.local_images[frame.media_ref] = image
            return {"input": value, "trace": ["check_input"]}
        except AgentFailure as exc:
            return failure(state, "check_input", exc.detail.code, exc.detail.message)
        except (ValidationError, ValueError, OSError, UnidentifiedImageError,
                Image.DecompressionBombError) as exc:
            return failure(state, "check_input", "INVALID_INPUT", "请求字段、图片文件或路径校验失败")

    def recognize(state: VisionState):
        value = state["input"]
        frame = value.request.images[0]
        image = value.local_images[frame.media_ref]
        # 真实 LangChain 链：PromptTemplate → 模型边界 → Pydantic 解析。
        prompt_values = {"output_schema": json.dumps(FoodBatch.model_json_schema(), ensure_ascii=False)}
        rendered_prompt = VISION_PROMPT.invoke(prompt_values).to_string()
        chain = VISION_PROMPT | RunnableLambda(lambda prompt: provider.describe(image, prompt))
        try:
            reply = chain.invoke(prompt_values)
            if provider.mode == "replay":
                # 保持②复用的 Provider 接口不变；忽略旧适配器的文件 mtime。
                reply = replace(reply, completed_at=datetime.now(UTC))
            if hashlib.sha256(image.read_bytes()).hexdigest() != frame.sha256:
                raise AgentFailure("IMAGE_CHANGED_DURING_INFERENCE", "推理期间图片发生变化，不能将结果绑定到原请求")
            batch = FoodBatch.model_validate_json(reply.content)
            foods = [normalize_food(food) for food in batch.foods]
            provenance = VisionProvenance(
                model_request_id=reply.request_id, model=reply.model,
                prompt_version=PROMPT_VERSION,
                prompt_sha256=hashlib.sha256(rendered_prompt.encode("utf-8")).hexdigest(),
                prompt_applied=provider.mode != "replay",
                normalization_version=NORMALIZATION_VERSION,
                mapping_version=MAPPING_VERSION,
                raw_response_sha256=hashlib.sha256(reply.content.encode("utf-8")).hexdigest(),
                timestamp_basis="replayed_at" if provider.mode == "replay" else "received_at",
            )
            return {"reply": reply, "batch": batch, "foods": foods, "provenance": provenance,
                    "trace": [*state["trace"], "recognize_and_validate"]}
        except AgentFailure as exc:
            return failure(state, "recognize_and_validate", exc.detail.code, exc.detail.message)
        except ValidationError as exc:
            return {
                **failure(state, "recognize_and_validate", "INVALID_MODEL_JSON", "模型输出不符合食品识别 Schema"),
                "model_validation_errors": [
                    {"location": list(error["loc"]), "type": error["type"], "message": error["msg"]}
                    for error in exc.errors(include_input=False, include_context=False)[:20]
                ],
            }
        except (OSError, ValueError, KeyError, TypeError):
            return failure(state, "recognize_and_validate", "PROVIDER_IO_ERROR", "无法读取模型响应或历史调用记录")

    def map_r01(state: VisionState):
        try:
            observation, issues = map_observation(state["input"], state["foods"], state["reply"], provider.mode)
            result = VisionResult(mode=provider.mode, response=observation, foods=state["foods"],
                                  review_issues=issues, provenance=state["provenance"],
                                  non_food_evidence=state["batch"].non_food_evidence)
            return {"result": result, "trace": [*state["trace"], "map_r01"]}
        except (ValidationError, ValueError, KeyError, TypeError):
            return failure(state, "map_r01", "INVALID_R01_MAPPING", "识图结果无法映射为有效 R01")

    graph = StateGraph(VisionState)
    graph.add_node("check_input", check_input)
    graph.add_node("recognize", recognize)
    graph.add_node("map_r01", map_r01)
    graph.add_edge(START, "check_input")
    graph.add_conditional_edges("check_input", lambda s: "stop" if "result" in s else "next",
                                {"stop": END, "next": "recognize"})
    graph.add_conditional_edges("recognize", lambda s: "stop" if "result" in s else "next",
                                {"stop": END, "next": "map_r01"})
    graph.add_edge("map_r01", END)
    return graph.compile(name="food_vision_agent")
