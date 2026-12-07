"""Run one initial device investigation per committed W04 receipt."""

import argparse
import logging
import os
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter, sleep

from sqlalchemy import select

from app.core.config import Settings
from app.core.security import utcnow
from app.db.session import create_database
from app.devices.confirmation import FoodListConfirmation, active_actor, receipt_binding
from app.devices.contracts import EdgeEventMetadata
from app.devices.dispatch_receipts import RECEIPTS, DispatchBlocked, dispatch_confirmed_item
from app.devices.models import ReceivedEdgeEvent
from app.devices.service import EDGE_JOB_KIND
from app.jobs.models import Job

logger = logging.getLogger(__name__)
LEASE = timedelta(minutes=5)
CROP_SUFFIX = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}


@dataclass(frozen=True)
class ClaimedEvent:
    task_id: str
    request_id: str
    receipt_id: str
    event_id: str
    lease_until: datetime
    manifest: dict
    crop: bytes
    resume: bool = False
    prior: dict | None = None
    authorized: bool = False


def claim(sessions) -> ClaimedEvent | None:
    with sessions.begin() as db:
        db.connection(execution_options={"isolation_level": "READ COMMITTED"})
        now = utcnow()
        expired = db.scalars(
            select(Job)
            .where(
                Job.kind == EDGE_JOB_KIND,
                Job.state == "running",
                Job.lease_until <= now,
            )
            .order_by(Job.lease_until, Job.id)
            .limit(50)
            .with_for_update(skip_locked=True)
        ).all()
        for stale in expired:
            stale.state = "failed"
            stale.result = None
            stale.error = (
                {
                    "code": "FOOD_LIST_ANALYSIS_INTERRUPTED",
                    "message": "清单分析已中断，未自动重复派发",
                }
                if stale.attempt == 2
                else {
                    "code": "INITIAL_RESULT_UNKNOWN",
                    "message": "首次识图处理已中断。请人工标注或通过原事件补拍",
                }
            )
            stale.lease_until = None
        row = db.execute(
            select(Job, ReceivedEdgeEvent)
            .join(ReceivedEdgeEvent, ReceivedEdgeEvent.task_id == Job.id)
            .where(Job.kind == EDGE_JOB_KIND, Job.state == "queued", Job.attempt.in_((0, 1)))
            .order_by(Job.created_at, Job.id)
            .limit(1)
            .with_for_update(of=Job, skip_locked=True)
        ).one_or_none()
        if row is None:
            return None
        job, event = row
        resume = job.attempt == 1
        prior = event.processing_result if resume else None
        actor = (prior or {}).get("food_list_actor") or {}
        authorized = (
            resume
            and event.resolution is None
            and job.household_id == event.household_id
            and active_actor(db, event.household_id, actor.get("user_id"), actor.get("session_id"))
        )
        job.state = "running"
        job.attempt += 1
        job.lease_until = now + LEASE
        return ClaimedEvent(
            job.id,
            job.request_id,
            event.id,
            event.event_id,
            job.lease_until,
            event.manifest,
            b"" if resume else event.crop,
            resume,
            prior,
            authorized,
        )


def finish(sessions, claim_: ClaimedEvent, result: dict, *, state, task_result=None, error=None):
    with sessions.begin() as db:
        db.connection(execution_options={"isolation_level": "READ COMMITTED"})
        job = db.get(Job, claim_.task_id, with_for_update=True)
        if (
            job is None
            or job.state != "running"
            or job.lease_until != claim_.lease_until
            or job.lease_until <= utcnow()
        ):
            return False
        event = db.get(ReceivedEdgeEvent, claim_.receipt_id)
        receipts = (event.processing_result or {}).get(RECEIPTS)
        if receipts is not None:
            result = {**result, RECEIPTS: receipts}
            result["food_analysis_results"] = [
                receipt["outcome"]
                for index, receipt in sorted(receipts.items(), key=lambda item: int(item[0]))
                if receipt["state"] == "completed"
            ]
        event.processing_result = result
        job.state = state
        job.result = task_result
        job.error = error
        job.lease_until = None
        return True


class DeviceProcessor:
    def __init__(self, workspace_root: Path, catalog_path: Path):
        from fridge_agents.analysis.graph import build_analysis_agent
        from fridge_agents.analysis.nutrition_rag import NutritionRagClient
        from fridge_agents.analysis.tools import build_catalog_tools, load_catalog
        from fridge_agents.config import Workspace
        from fridge_agents.vision.bailian_http import BailianHTTPProvider

        self.workspace = Workspace(workspace_root)
        self.stage = self.workspace.inside(".local/device-worker")
        self.stage.mkdir(parents=True, exist_ok=True)
        self.provider = BailianHTTPProvider(
            os.environ.get("DASHSCOPE_API_KEY", ""),
            os.environ.get("BAILIAN_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
            os.environ.get("AF_EDGE_VISION_MODEL", "qwen3.8-flash"),
        )
        catalog = load_catalog(self.workspace, catalog_path)
        rag_url = os.environ.get("AF_NUTRITION_RAG_URL")
        rag = (
            NutritionRagClient(rag_url, os.environ.get("RAG_API_TOKEN", ""), catalog)
            if rag_url
            else None
        )
        self.analysis = build_analysis_agent(build_catalog_tools(catalog), nutrition_rag=rag)

    def process(self, event: ClaimedEvent, *, dispatch=None):
        from fridge_agents.orchestration.graph import build_device_graph
        from fridge_agents.orchestration.tools import build_orchestration_tools
        from fridge_agents.vision.graph import build_vision_agent
        from fridge_bridge.vision import VisionRequest
        from langchain_core.runnables import RunnableLambda

        started = perf_counter()
        self.provider.diagnostics = {}
        manifest = EdgeEventMetadata.model_validate(event.manifest)
        if manifest.event_id != event.event_id:
            raise ValueError("receipt manifest belongs to another event")
        frame = manifest.frames[0]
        request = VisionRequest(
            request_id=event.request_id,
            task_id=event.task_id,
            event_id=event.event_id,
            observed_event_version=0,
            inference_run_id=event.receipt_id,
            images=[
                {"frame_id": frame.frame_id, "media_ref": event.receipt_id, "sha256": frame.sha256}
            ],
        )
        if event.resume:
            return self.resume_food_list(event, request, dispatch)

        if sha256(event.crop).hexdigest() != frame.sha256:
            raise ValueError("stored crop digest mismatch")
        graph = build_vision_agent(self.provider, self.workspace)
        validation_errors = []

        def recognize(state):
            result = graph.invoke(state)
            validation_errors.extend(result.get("model_validation_errors", []))
            return result

        tools = build_orchestration_tools(RunnableLambda(recognize), self.analysis)
        with TemporaryDirectory(prefix="crop-", dir=self.stage) as temp:
            crop = Path(temp) / ("crop" + CROP_SUFFIX[frame.media_type])
            crop.write_bytes(event.crop)
            state = (
                build_device_graph(tools)
                .compile()
                .invoke(
                    {
                        "input": {
                            "vision": {
                                "request": request,
                                "local_images": {event.receipt_id: crop},
                            },
                            "analysis_conditions": {"storage": "fridge"},
                        }
                    }
                )
            )
        result = {
            key: state[key].model_dump(mode="json") if state.get(key) is not None else None
            for key in ("vision_result", "analysis_result", "outcome")
        }
        result.update(
            vision_request=request.model_dump(mode="json"),
            vision_handoff_state=state["vision_handoff_state"],
            food_analysis_results=[],
            model_diagnostics=self.provider.diagnostics,
            model_validation_errors=validation_errors,
            elapsed_s=perf_counter() - started,
        )
        if state["vision_handoff_state"] in {"waiting_food_list_confirmation", "non_food_candidate"}:
            result["observation_binding"] = receipt_binding(
                event.receipt_id, event.event_id, result
            ).model_dump()
        return result

    def resume_food_list(self, event, request, dispatch):
        from fridge_agents.vision.handoff import (
            ObservationBinding,
            TrustedDecision,
            prepare_analysis_handoff,
        )
        from fridge_agents.vision.schemas import VisionResult
        from fridge_bridge.vision import VisionRequest

        prior = event.prior or {}
        if (
            not event.authorized
            or prior.get("vision_handoff_state") != "waiting_food_list_confirmation"
        ):
            raise ValueError("food list confirmation is not authorized")
        if (
            "vision_request" in prior
            and VisionRequest.model_validate(prior["vision_request"]) != request
        ):
            raise ValueError("fixed request differs from the authoritative task or receipt")
        if ("vision_request" in prior) != ("observation_binding" in prior):
            raise ValueError("incomplete fixed observation record")
        binding = receipt_binding(event.receipt_id, event.event_id, prior)
        confirmation = FoodListConfirmation.model_validate(prior["food_list_confirmation"])
        if confirmation.binding != binding:
            raise ValueError("confirmation binding is not current")
        fixed = ObservationBinding.model_validate(binding.model_dump())
        decision = TrustedDecision(
            binding=fixed, kind="confirmed_food_list", food_indices=confirmation.food_indices
        )
        state, inputs = prepare_analysis_handoff(
            request,
            VisionResult.model_validate(prior["vision_result"]),
            binding=fixed,
            decision=decision,
        )
        rows = []
        missing = set()
        error = None
        if state == "ready":
            for index, item in enumerate(inputs):
                if dispatch is None:
                    row = self.analyze_food(index, item)
                else:
                    row = dispatch(index, item.request_id, partial(self.analyze_food, index, item))
                rows.append(row)
                if row["error"] is not None:
                    error = {
                        "code": "FOOD_ANALYSIS_FAILED",
                        "message": "部分食品分析失败，请查看逐项结果",
                    }
                elif row["result"]["status"] == "needs_input":
                    fields = row["result"]["missing_fields"] or ["analysis_input"]
                    missing.update(f"items.{index}.{field}" for field in fields)
        elif state == "uncertain":
            missing.add("food_identity")
        else:
            error = {"code": "INVALID_VISION_RESULT", "message": "已确认的观察无法派发食品分析"}
        outcome_state = "failed" if error else "waiting_user" if missing else "succeeded"
        return {
            **prior,
            "vision_handoff_state": state,
            "food_analysis_results": rows,
            "outcome": {"state": outcome_state, "missing_fields": sorted(missing), "error": error},
        }

    def analyze_food(self, index, item):
        from fridge_agents.analysis.schemas import AnalysisResult

        result, error = None, None
        try:
            value = self.analysis.invoke({"input": item.model_copy(update={"storage": "fridge"})})
            analysis = AnalysisResult.model_validate(value["result"])
            if analysis.request_id != item.request_id or analysis.food_name != item.food_name:
                raise ValueError("analysis result does not match dispatched item")
            result = analysis.model_dump(mode="json")
            if analysis.status == "error" or analysis.error is not None:
                error = {"code": "FOOD_ANALYSIS_FAILED", "message": "该食品分析失败"}
        except Exception:
            logger.exception(
                "food_list_analysis_failed request_id=%s food_index=%d", item.request_id, index
            )
            error = {"code": "FOOD_ANALYSIS_FAILED", "message": "该食品分析失败"}
        return {
            "food_index": index,
            "request_id": item.request_id,
            "result": result,
            "error": error,
        }


def run_once(sessions, processor: DeviceProcessor) -> bool:
    event = claim(sessions)
    if event is None:
        return False

    def dispatch(food_index, request_id, invoke):
        return dispatch_confirmed_item(sessions, event, food_index, request_id, invoke)

    try:
        result = processor.process(event, dispatch=dispatch)
    except DispatchBlocked:
        logger.warning("food_list_dispatch_blocked task_id=%s", event.task_id)
        saved = finish(
            sessions,
            event,
            event.prior or {},
            state="failed",
            error={
                "code": "FOOD_LIST_DISPATCH_BLOCKED",
                "message": "清单确认、授权或执行状态已变化",
            },
        )
    except Exception:
        logger.exception("device_processing_failed task_id=%s", event.task_id)
        saved = finish(
            sessions,
            event,
            (event.prior or {})
            if event.resume
            else {"model_diagnostics": processor.provider.diagnostics},
            state="failed",
            error={"code": "DEVICE_PROCESSING_FAILED", "message": "设备事件处理未完成"},
        )
    else:
        outcome = result["outcome"]
        if outcome["error"] is not None:
            saved = finish(sessions, event, result, state="failed", error=outcome["error"])
        elif result["vision_handoff_state"] == "non_food_candidate":
            saved = finish(
                sessions,
                event,
                result,
                state="waiting_user",
                task_result={
                    "reply": "检测到疑似非食品，等待核验可见证据",
                    "domain": "device",
                    "stage": "non_food_review",
                    "result_ref": event.receipt_id,
                    "review_status": "need_input",
                    "missing_fields": ["non_food_review"],
                },
            )
        elif result["vision_handoff_state"] == "waiting_food_list_confirmation":
            saved = finish(
                sessions,
                event,
                result,
                state="waiting_user",
                task_result={
                    "reply": "请确认本次食品清单",
                    "domain": "device",
                    "stage": "food_list_confirmation",
                    "result_ref": event.receipt_id,
                    "review_status": "need_input",
                    "missing_fields": ["food_list_confirmation"],
                },
            )
        elif event.resume and result["vision_handoff_state"] == "uncertain":
            saved = finish(
                sessions,
                event,
                result,
                state="waiting_user",
                task_result={
                    "reply": "仍有食品需要补充识别信息",
                    "domain": "device",
                    "stage": "food_evidence_needed",
                    "result_ref": event.receipt_id,
                    "review_status": "need_input",
                    "missing_fields": sorted(set(outcome["missing_fields"]) | {"food_identity"}),
                },
            )
        elif event.resume and outcome["state"] == "waiting_user":
            saved = finish(
                sessions,
                event,
                result,
                state="waiting_user",
                task_result={
                    "reply": "请补充对应食品的分析信息",
                    "domain": "device",
                    "stage": "food_analysis_needs_input",
                    "result_ref": event.receipt_id,
                    "review_status": "need_input",
                    "missing_fields": outcome["missing_fields"],
                },
            )
        elif event.resume:
            saved = finish(
                sessions,
                event,
                result,
                state="waiting_user",
                task_result={
                    "reply": "多件食品分析完成，等待清单库存确认",
                    "domain": "device",
                    "stage": "food_list_inventory_pending",
                    "result_ref": event.receipt_id,
                    "review_status": "need_input",
                    "missing_fields": ["food_list_inventory_confirmation"],
                },
            )
        else:
            gaps = sorted(set(outcome["missing_fields"]) | {"lot_confirmation"})
            saved = finish(
                sessions,
                event,
                result,
                state="waiting_user",
                task_result={
                    "reply": "请确认食物信息和关联的库存批次",
                    "domain": "device",
                    "stage": "inventory_confirmation",
                    "result_ref": event.receipt_id,
                    "review_status": "need_input",
                    "missing_fields": gaps,
                },
            )
    if not saved:
        logger.warning("device_completion_lease_expired task_id=%s", event.task_id)
    return True


def close_provider(provider):
    """兼容无 close 的 VisionProvider；清理失败不能掩盖任务退出原因。"""
    try:
        close = getattr(provider, "close", None)
        if callable(close):
            close()
    except Exception:  # noqa: BLE001 -- 资源清理边界，不泄漏提供方异常内容。
        logger.warning("device_provider_close_failed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    processor = DeviceProcessor(args.workspace, args.catalog)
    engine, sessions = create_database(Settings())
    try:
        if args.once:
            run_once(sessions, processor)
            return
        while True:
            if not run_once(sessions, processor):
                sleep(1)
    finally:
        try:
            engine.dispose()
        finally:
            close_provider(processor.provider)


if __name__ == "__main__":
    main()
