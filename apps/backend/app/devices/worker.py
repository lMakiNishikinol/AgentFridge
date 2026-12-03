"""Run one initial device investigation per committed W04 receipt."""

import argparse
import logging
import os
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter, sleep

from sqlalchemy import select

from app.core.config import Settings
from app.core.security import utcnow
from app.db.session import create_database
from app.devices.confirmation import FoodListConfirmation, active_actor, validated_confirmation
from app.devices.contracts import EdgeEventMetadata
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
            event.crop,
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

    def process(self, event: ClaimedEvent):
        from fridge_agents.orchestration.graph import build_device_graph
        from fridge_agents.orchestration.tools import build_orchestration_tools
        from fridge_agents.vision.graph import build_vision_agent
        from fridge_agents.vision.handoff import ObservationBinding, TrustedDecision
        from fridge_agents.vision.schemas import VisionResult
        from langchain_core.runnables import RunnableLambda

        self.provider.diagnostics = {}
        manifest = EdgeEventMetadata.model_validate(event.manifest)
        frame = manifest.frames[0]
        if sha256(event.crop).hexdigest() != frame.sha256:
            raise ValueError("stored crop digest mismatch")

        graph = None
        validation_errors = []
        resolver = None
        saved_vision = None
        prior = event.prior or {}
        if event.resume:
            if (
                not event.authorized
                or prior.get("vision_handoff_state") != "waiting_food_list_confirmation"
            ):
                raise ValueError("food list confirmation is not authorized")
            saved_vision = VisionResult.model_validate(prior["vision_result"])
            confirmation = FoodListConfirmation.model_validate(prior["food_list_confirmation"])
            current = validated_confirmation(
                event.receipt_id,
                event.event_id,
                saved_vision.model_dump(mode="json"),
                confirmation,
            )
            binding = ObservationBinding.model_validate(current.model_dump())
            decision = TrustedDecision(
                binding=binding,
                kind="confirmed_food_list",
                food_indices=confirmation.food_indices,
            )

            def resolver(_request, _result):
                return binding, decision
        else:
            graph = build_vision_agent(self.provider, self.workspace)

        def recognize(state):
            if saved_vision is not None:
                return {"result": saved_vision}
            result = graph.invoke(state)
            validation_errors.extend(result.get("model_validation_errors", []))
            return result

        tools = build_orchestration_tools(RunnableLambda(recognize), self.analysis)
        device = build_device_graph(tools, resolve_trusted_decision=resolver).compile()
        media_ref = event.receipt_id
        started = perf_counter()
        with TemporaryDirectory(prefix="crop-", dir=self.stage) as temp:
            crop = Path(temp) / ("crop" + CROP_SUFFIX[frame.media_type])
            crop.write_bytes(event.crop)
            state = device.invoke(
                {
                    "input": {
                        "vision": {
                            "request": {
                                "request_id": event.request_id,
                                "task_id": event.task_id,
                                "event_id": event.event_id,
                                "observed_event_version": 0,
                                "inference_run_id": event.receipt_id,
                                "images": [
                                    {
                                        "frame_id": frame.frame_id,
                                        "media_ref": media_ref,
                                        "sha256": frame.sha256,
                                    }
                                ],
                            },
                            "local_images": {media_ref: crop},
                        },
                        "analysis_conditions": {"storage": "fridge"},
                    }
                }
            )
        results = []
        if event.resume and state["vision_handoff_state"] == "ready":
            for index, request in enumerate(state["confirmed_analysis_inputs"]):
                try:
                    analysis = tools.analyze.invoke(
                        {"request": request.model_copy(update={"storage": "fridge"})}
                    )
                except Exception:
                    logger.exception(
                        "food_list_analysis_failed task_id=%s food_index=%d", event.task_id, index
                    )
                    outcome = {
                        "result": None,
                        "error": {"code": "FOOD_ANALYSIS_FAILED", "message": "该食品分析失败"},
                    }
                else:
                    outcome = {"result": analysis.model_dump(mode="json"), "error": None}
                results.append({"food_index": index, "request_id": request.request_id, **outcome})
        result = dict(prior)
        for key in ("vision_result", "analysis_result", "outcome"):
            model = state.get(key)
            result[key] = model.model_dump(mode="json") if model is not None else None
        return {
            **result,
            "vision_handoff_state": state["vision_handoff_state"],
            "food_analysis_results": results,
            "model_diagnostics": prior.get("model_diagnostics", self.provider.diagnostics),
            "model_validation_errors": prior.get("model_validation_errors", validation_errors),
            "elapsed_s": perf_counter() - started,
        }


def run_once(sessions, processor: DeviceProcessor) -> bool:
    event = claim(sessions)
    if event is None:
        return False
    try:
        result = processor.process(event)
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
        engine.dispose()
        processor.provider.close()


if __name__ == "__main__":
    main()
