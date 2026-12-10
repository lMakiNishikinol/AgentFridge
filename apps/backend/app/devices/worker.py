"""Run one initial device investigation per committed W04 receipt."""

import argparse
import json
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
from app.core.security import new_id, utcnow
from app.db.session import create_database
from app.devices.contracts import EdgeEventMetadata
from app.devices.models import ReceivedEdgeEvent
from app.devices.service import EDGE_JOB_KIND
from app.jobs.models import Job, JobInvocation
from app.sessions.models import Household

logger = logging.getLogger(__name__)
LEASE = timedelta(minutes=5)
CROP_SUFFIX = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}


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
            stale.error = {
                "code": "INITIAL_RESULT_UNKNOWN",
                "message": "首次识图处理已中断。请人工标注或通过原事件补拍",
            }
            stale.lease_until = None
            _mark_unknown(db, stale.id, now)
        row = db.execute(
            select(Job, ReceivedEdgeEvent)
            .join(ReceivedEdgeEvent, ReceivedEdgeEvent.task_id == Job.id)
            .where(Job.kind == EDGE_JOB_KIND, Job.state == "queued")
            .order_by(Job.created_at, Job.id)
            .limit(1)
            .with_for_update(of=Job, skip_locked=True)
        ).one_or_none()
        if row is None:
            return None
        job, event = row
        job.state = "running"
        job.attempt += 1
        job.lease_until = now + LEASE
        invocation = _register_invocation(db, job, event, now)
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
            event.crop,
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
        from langchain_core.runnables import RunnableLambda

        self.provider.diagnostics = {}
        manifest = EdgeEventMetadata.model_validate(event.manifest)
        frame = manifest.frames[0]
        if sha256(event.crop).hexdigest() != frame.sha256:
            raise ValueError("stored crop digest mismatch")

        graph = build_vision_agent(self.provider, self.workspace)
        validation_errors = []

        def recognize(state):
            result = graph.invoke(state)
            validation_errors.extend(result.get("model_validation_errors", []))
            return result

        device = build_device_graph(
            build_orchestration_tools(RunnableLambda(recognize), self.analysis)
        ).compile()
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
        result = {}
        for key in ("vision_result", "analysis_result", "outcome"):
            model = state.get(key)
            result[key] = model.model_dump(mode="json") if model is not None else None
        return {
            **result,
            "model_diagnostics": self.provider.diagnostics,
            "model_validation_errors": validation_errors,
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
            {"model_diagnostics": processor.provider.diagnostics},
            state="failed",
            error={"code": "DEVICE_PROCESSING_FAILED", "message": "设备事件处理未完成"},
        )
    else:
        outcome = result["outcome"]
        if outcome["error"] is not None:
            saved = finish(sessions, event, result, state="failed", error=outcome["error"])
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
