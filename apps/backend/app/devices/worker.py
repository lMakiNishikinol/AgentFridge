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
        row = db.execute(
            select(Job, ReceivedEdgeEvent)
            .join(ReceivedEdgeEvent, ReceivedEdgeEvent.task_id == Job.id)
            .where(Job.kind == EDGE_JOB_KIND, Job.state == "queued", Job.attempt == 0)
            .order_by(Job.created_at, Job.id)
            .limit(1)
            .with_for_update(of=Job, skip_locked=True)
        ).one_or_none()
        if row is None:
            return None
        job, event = row
        job.state = "running"
        job.attempt = 1
        job.lease_until = now + LEASE
        return ClaimedEvent(
            job.id,
            job.request_id,
            event.id,
            event.event_id,
            job.lease_until,
            event.manifest,
            event.crop,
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
