"""⑤ computes a frozen business workset. Only the A-side coordinator commits it."""

from datetime import UTC, datetime

from fridge_bridge.contracts import digest
from fridge_bridge.night_learning import (
    FrozenNightWorkset,
    LearningView,
    NightLearningComputation,
)

from fridge_agents.errors import AgentFailure
from fridge_agents.planning.night.learning_v2 import (
    diff_view,
    merge_revisions,
    recompute,
)
from fridge_agents.planning.night.signals_v2 import build_signal_graph


def build_night_compute(
    extract_model,
    review_model,
    *,
    extraction_identity,
    review_identity,
    checkpointer,
    clock=lambda: datetime.now(UTC),
):
    if (
        not extraction_identity
        or not review_identity
        or extraction_identity == review_identity
    ):
        raise ValueError("取证、复核必须配置不同服务身份")
    graph = build_signal_graph(extract_model, review_model).compile(
        checkpointer=checkpointer
    )

    def compute(workset: FrozenNightWorkset):
        def assert_live():
            if clock() >= workset.expires_at:
                raise AgentFailure("EXECUTION_EXPIRED", "夜间证据批次已过期")

        assert_live()
        latest = merge_revisions(workset.current, workset.changes)
        active = {item.source for item in latest if item.record is not None}
        reviewed = [
            row.model_dump(mode="json")
            for row in workset.reviewed
            if row.source in active
        ]
        new_text = [
            item.record.model_dump(mode="json")
            for item in workset.changes
            if item.record is not None and item.record.feedback_text
        ]
        for start in range(0, len(new_text), 100):
            assert_live()
            page = new_text[start : start + 100]
            key = digest([workset.snapshot_ref, start, page])
            config = {"configurable": {"thread_id": key}}
            saved = graph.get_state(config)
            if saved.values:
                output = (
                    graph.invoke(None, config=config, durability="sync")
                    if saved.next
                    else saved.values
                )
            else:
                output = graph.invoke(
                    {
                        "records": page,
                        "extraction_invocation_id": digest([extraction_identity, key]),
                        "review_invocation_id": digest([review_identity, key]),
                    },
                    config=config,
                    durability="sync",
                )
            reviewed.extend(output["signals"])
        assert_live()
        views = [
            recompute(latest, reviewed, as_of=workset.as_of, event=event)
            for event in (None, *workset.events)
        ]
        candidates = {
            item.candidate_id: item for view in views for item in view.candidates
        }
        combined = LearningView(
            candidates=tuple(candidates[key] for key in sorted(candidates)),
            effective_dates=tuple(
                sorted({day for view in views for day in view.effective_dates})
            ),
            preparation_count=views[0].preparation_count,
        )
        delta = diff_view(workset.previous, combined)
        return NightLearningComputation(
            snapshot_ref=workset.snapshot_ref,
            delta=delta if delta.changed else None,
            reviewed=reviewed,
        )

    return compute


def configured_night_adapter():
    """Use two deployment-owned structured-model factories and a durable checkpoint path."""
    import os
    from pathlib import Path

    from fridge_agents.deploy.factory import instantiate
    from fridge_agents.orchestration.checkpoints import FileCheckpointSaver

    extraction = instantiate(os.environ["AGENTFRIDGE_NIGHT_EXTRACT_FACTORY"])
    review = instantiate(os.environ["AGENTFRIDGE_NIGHT_REVIEW_FACTORY"])
    if not callable(extraction) or not callable(review):
        raise TypeError("Night model factories must return structured callables")
    extract_identity = os.environ["AGENTFRIDGE_NIGHT_EXTRACT_IDENTITY"]
    review_identity = os.environ["AGENTFRIDGE_NIGHT_REVIEW_IDENTITY"]
    return {
        "compute": build_night_compute(
            extraction,
            review,
            extraction_identity=extract_identity,
            review_identity=review_identity,
            checkpointer=FileCheckpointSaver(
                Path(os.environ["AGENTFRIDGE_CHECKPOINT_DIR"]) / "night-v2"
            ),
        )
    }
