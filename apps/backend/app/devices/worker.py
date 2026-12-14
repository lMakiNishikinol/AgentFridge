"""Run one initial device investigation per committed W04 receipt."""

import argparse
import json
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
from app.core.security import new_id, utcnow
from app.db.session import create_database
from app.devices.confirmation import FoodListConfirmation, active_actor, receipt_binding
from app.devices.contracts import EdgeEventMetadata
from app.devices.dispatch_receipts import RECEIPTS, DispatchBlocked, dispatch_confirmed_item
from app.devices.models import ReceivedEdgeEvent
from app.devices.service import EDGE_JOB_KIND
from app.jobs.models import Job, JobInvocation
from app.sessions.models import Household

logger = logging.getLogger(__name__)
LEASE = timedelta(minutes=5)
CROP_SUFFIX = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}


def _log_transition(job: Job, state: str, error_code: str | None = None) -> None:
    logger.info(
        "device_job_state_transition",
        extra={
            "task_id": job.id,
            "request_id": job.request_id,
            "state": state,
            "error_code": error_code,
        },
    )


@dataclass(frozen=True)
class ClaimedEvent:
    task_id: str
    request_id: str
    receipt_id: str
    event_id: str
    event_version: int
    lease_until: datetime
    lease_generation: int
    invocation_id: str
    manifest: dict
    crop: bytes
    resume: bool = False
    prior: dict | None = None
    authorized: bool = False


def _invocation_digest(job: Job, event: ReceivedEdgeEvent) -> str:
    """同一任务的逻辑调用身份：恢复时用它复用 invocation 与 checkpoint。"""
    encoded = f"{job.request_id}\0{event.id}\0{event.event_version}"
    return sha256(encoded.encode()).hexdigest()


def _register_invocation(db, job: Job, event: ReceivedEdgeEvent, now: datetime) -> JobInvocation:
    """发起外部调用前登记调用与 checkpoint；恢复时沿用同一行、只推进代次。"""
    digest = _invocation_digest(job, event)
    invocation = db.scalar(
        select(JobInvocation)
        .where(
            JobInvocation.task_id == job.id,
            JobInvocation.request_digest == digest,
            JobInvocation.state.in_(("claimed", "outcome_unknown")),
        )
        .order_by(JobInvocation.created_at.desc())
        .limit(1)
        .with_for_update()
    )
    if invocation is None:
        job.lease_generation += 1
        invocation = JobInvocation(
            id=new_id("inv"),
            household_id=job.household_id,
            task_id=job.id,
            request_id=job.request_id,
            checkpoint_id=new_id("ckpt"),
            input_version=db.get(Household, job.household_id).input_version,
            execution_generation=1,
            lease_generation=job.lease_generation,
            lease_until=job.lease_until,
            request_digest=digest,
            state="claimed",
        )
        db.add(invocation)
        return invocation
    invocation.lease_generation += 1
    invocation.execution_generation += 1
    invocation.lease_until = job.lease_until
    invocation.state = "claimed"
    job.lease_generation = invocation.lease_generation
    return invocation


def _mark_unknown(db, task_id: str, now: datetime):
    """认领即登记：中断后该调用只能对账，不能再按旧代次回写。"""
    invocation = db.scalar(
        select(JobInvocation)
        .where(JobInvocation.task_id == task_id, JobInvocation.state == "claimed")
        .order_by(JobInvocation.created_at.desc())
        .limit(1)
        .with_for_update()
    )
    if invocation is not None and invocation.lease_until <= now:
        invocation.state = "outcome_unknown"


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
            _mark_unknown(db, stale.id, now)
            _log_transition(stale, "failed", stale.error["code"])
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
        invocation = _register_invocation(db, job, event, now)
        _log_transition(job, "running")
        return ClaimedEvent(
            job.id,
            job.request_id,
            event.id,
            event.event_id,
            event.event_version,
            job.lease_until,
            invocation.lease_generation,
            invocation.id,
            event.manifest,
            b"" if resume else event.crop,
            resume,
            prior,
            authorized,
        )


def recover(sessions) -> int:
    """进程启动时恢复已登记调用：过期租约重新排队，沿用原 invocation 与 checkpoint。

    没有登记调用的历史任务保持既有口径，由 :func:`claim` 按未知结果处理。
    """
    with sessions.begin() as db:
        db.connection(execution_options={"isolation_level": "READ COMMITTED"})
        now = utcnow()
        rows = db.scalars(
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
        recovered = 0
        for job in rows:
            invocation = db.scalar(
                select(JobInvocation)
                .where(
                    JobInvocation.task_id == job.id,
                    JobInvocation.state.in_(("claimed", "outcome_unknown")),
                )
                .order_by(JobInvocation.created_at.desc())
                .limit(1)
                .with_for_update()
            )
            if invocation is None:
                continue
            invocation.state = "outcome_unknown"
            job.state = "queued"
            job.lease_until = None
            job.error = None
            _log_transition(job, "queued")
            recovered += 1
        return recovered


def accepts_result(event, *, event_version: int) -> bool:
    """迟到的识图结果写回判据：事件未补录，且版本仍等于认领时的版本。"""
    return event is not None and event.resolution is None and event.event_version == event_version


def finish(sessions, claim_: ClaimedEvent, result: dict, *, state, task_result=None, error=None):
    with sessions.begin() as db:
        db.connection(execution_options={"isolation_level": "READ COMMITTED"})
        now = utcnow()
        job = db.get(Job, claim_.task_id, with_for_update=True)
        if (
            job is None
            or job.state != "running"
            or job.lease_generation != claim_.lease_generation
            or job.lease_until is None
            or job.lease_until <= now
        ):
            return False
        invocation = db.get(JobInvocation, claim_.invocation_id, with_for_update=True)
        # 只采纳当前调用的有效回执：旧代次或已对账的调用不再写入。
        if (
            invocation is None
            or invocation.state != "claimed"
            or invocation.lease_generation != claim_.lease_generation
        ):
            return False
        event = db.get(ReceivedEdgeEvent, claim_.receipt_id, with_for_update=True)
        # 人工补录已经把事件推进到下一版本：迟到的识图结果必须丢弃，不能覆盖已确认事实。
        if not accepts_result(event, event_version=claim_.event_version):
            logger.warning("device_result_rejected_event_moved_on task_id=%s", claim_.task_id)
            return False
        # 多件食品逐项复核的回执由平台下发，缺了它前端拿不到逐项结论。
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
        applied = task_result if task_result is not None else error
        invocation.state = "applied"
        invocation.response = applied
        invocation.result_digest = sha256(
            json.dumps(applied, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
        ).hexdigest()
        invocation.applied_at = now
        _log_transition(job, state, error.get("code") if error else None)
        return True


class DeviceProcessor:
    def __init__(self, workspace_root: Path, catalog_path: Path, *, connection_loader=None):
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
            connection_loader=connection_loader,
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
        if state["vision_handoff_state"] in {
            "waiting_food_list_confirmation",
            "non_food_candidate",
        }:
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
    # 独立进程只导入 worker 需要的模块时，ORM 注册表不完整（job_invocations 指向
    # chat_conversations 的表没被导入），SQLAlchemy 会在配置映射时报
    # NoReferencedTableError。先导入聚合模块把全部表注册进来。
    from app.db import models as _models  # noqa: F401 - 只为注册 ORM 表

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    from app.model_settings.service import runtime_connections

    settings = Settings()
    engine, sessions = create_database(settings)
    processor = DeviceProcessor(
        args.workspace,
        args.catalog,
        connection_loader=lambda: runtime_connections(sessions, settings)["vision"],
    )
    try:
        # 进程重启：先恢复已登记调用与 checkpoint，再进入认领循环。
        recovered = recover(sessions)
        if recovered:
            logger.info("device_worker_recovered tasks=%s", recovered)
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
