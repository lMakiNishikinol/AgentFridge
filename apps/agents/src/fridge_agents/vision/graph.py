"""① 的内部图：检查输入 → LangChain 视觉链 → R01 映射。"""

import hashlib
import json
from typing import TypedDict

from langchain_core.runnables import RunnableLambda
from langgraph.graph import END, START, StateGraph
from PIL import Image, UnidentifiedImageError
from pydantic import ValidationError
from fridge_bridge.vision import VisionObservation, validate_observation

from fridge_agents.config import Workspace
from fridge_agents.errors import AgentFailure
from fridge_agents.vision.prompts import VISION_PROMPT
from fridge_agents.vision.providers import ProviderReply, VisionProvider
from fridge_agents.vision.schemas import FoodBatch, VisionInput, VisionResult


class VisionState(TypedDict, total=False):
    input: VisionInput | dict
    reply: ProviderReply
    batch: FoodBatch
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
        chain = VISION_PROMPT | RunnableLambda(lambda prompt: provider.describe(image, prompt))
        try:
            reply = chain.invoke({"frame_id": frame.frame_id,
                                  "output_schema": json.dumps(FoodBatch.model_json_schema(), ensure_ascii=False)})
            if hashlib.sha256(image.read_bytes()).hexdigest() != frame.sha256:
                raise AgentFailure("IMAGE_CHANGED_DURING_INFERENCE", "推理期间图片发生变化，不能将结果绑定到原请求")
            batch = FoodBatch.model_validate_json(reply.content)
            for food in batch.foods:
                if food.food_name == "西红柿":
                    food.food_name = "番茄"
                if food.food_name in {"西红柿炒鸡蛋", "番茄炒鸡蛋", "西红柿炒蛋"}:
                    food.food_name = "番茄炒蛋"
                food.visible_ingredients = list(dict.fromkeys("番茄" if name == "西红柿" else name
                                                              for name in food.visible_ingredients))
            return {"reply": reply, "batch": batch,
                    "trace": [*state["trace"], "recognize_and_validate"]}
        except AgentFailure as exc:
            return failure(state, "recognize_and_validate", exc.detail.code, exc.detail.message)
        except ValidationError:
            return failure(state, "recognize_and_validate", "INVALID_MODEL_JSON", "模型输出不符合食品识别 Schema")
        except (OSError, ValueError, KeyError, TypeError):
            return failure(state, "recognize_and_validate", "PROVIDER_IO_ERROR", "无法读取模型响应或历史调用记录")

    def map_r01(state: VisionState):
        request = state["input"].request
        reply = state["reply"]
        foods = state["batch"].foods
        items, missing = [], set()
        for food in foods:
            known = food.status == "identified"
            category = ({"蔬菜": "fresh", "水果": "fresh", "零食": "snack"}
                        .get(food.category, "unknown") if known else "unknown")
            dish = known and food.food_form == "prepared_dish"
            if dish:
                category = "leftover" if state["input"].confirmed_leftover is True else "unknown"
            # fresh 是现有库存分类枚举，不表示已判定食物新鲜或安全。
            gaps = (["name"] if not known else [])
            if dish and state["input"].confirmed_leftover is not True:
                gaps.append("leftover_confirmation")
            if category == "unknown":
                gaps.append("category")
            if food.count is None:
                gaps.append("quantity")
            missing.update(gaps)
            items.append({"name": food.food_name if known else None,
                          "category": category,
                          "quantity": str(food.count) if food.count is not None else None,
                          "unit": "piece" if food.count is not None else None,
                          "evidence_frame_ids": [request.images[0].frame_id],
                          "information_gaps": gaps, "label_evidence": []})
        observation = VisionObservation.model_validate({
            "event_id": request.event_id,
            "observed_event_version": request.observed_event_version,
            "inference_run_id": request.inference_run_id,
            "state": "no_food_evidence" if not items else "needs_input" if missing else "identified",
            "items": items, "missing_fields": sorted(missing),
            "provider_ref": f"bailian-cli:{provider.mode}",
            "provider_version": reply.model, "completed_at": reply.completed_at,
        })
        validate_observation(request, observation)
        return {"result": VisionResult(mode=provider.mode, response=observation, foods=foods),
                "trace": [*state["trace"], "map_r01"]}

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
