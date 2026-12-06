"""可嵌入的原话取证子图。模型只用临时句柄，事实和复核身份由调用方绑定。"""

import itertools
from pathlib import Path
from typing import Literal, NotRequired, TypedDict

from fridge_bridge.business import Text
from fridge_bridge.contracts import ID, digest
from langgraph.graph import END, START, StateGraph
from pydantic import Field

from fridge_agents.planning.night.learning_v2 import (
    Axis,
    Feedback,
    MealRecord,
    ReviewedFeedback,
    Stance,
)
from fridge_agents.planning.night.preferences import NightDTO


class TextClaim(NightDTO):
    evidence_handle: ID
    target_quote: Text
    evidence_quote: Text
    subject_quote: Text | None = None
    reason_quote: Text | None = None
    axis: Axis
    stance: Stance
    scope_hint: Literal["explicitly_recurring", "this_meal", "unclear"]


class Extraction(NightDTO):
    items: list[TextClaim] = Field(max_length=300)


class Verdict(NightDTO):
    claim_handle: ID
    verdict: Literal["accept", "reject", "abstain"]
    reason: Literal[
        "grounded",
        "wrong_subject",
        "wrong_stance",
        "wrong_target",
        "unsupported_reason",
        "scope_uncertain",
    ]


class Review(NightDTO):
    items: list[Verdict] = Field(max_length=300)


class State(TypedDict):
    records: list[dict]
    extraction_invocation_id: ID
    review_invocation_id: ID
    claims: NotRequired[list[dict]]
    grounded: NotRequired[dict[str, dict]]
    verdicts: NotRequired[list[dict]]
    signals: NotRequired[list[dict]]


def _instruction(name):
    return (Path(__file__).parent / "instructions" / name / "SKILL.md").read_text(
        encoding="utf-8"
    )


def build_signal_graph(extract_model, review_model):
    extract_prompt = _instruction("night-extract-v2")
    review_prompt = _instruction("night-review-v1")

    def records(state):
        rows = [MealRecord.model_validate(record) for record in state["records"]]
        if len(rows) > 100 or len({row.source.record_id for row in rows}) != len(rows):
            raise ValueError("证据页超限或同一记录重复")
        return {str(i): row for i, row in enumerate(rows) if row.feedback_text}

    def model_context(record):
        return {
            "text": record.feedback_text,
            "kind": record.kind,
            "setting": record.setting,
            "tasted": record.tasted,
            "occurred_on": record.occurred_on.isoformat()
            if record.occurred_on
            else None,
            "subject_known": record.subject_id is not None,
            "household_consensus": record.household_consensus,
            "scope": record.scope.kind,
            "targets": [
                {
                    "label": t.label,
                    "axis": t.axis,
                    "actual_revision_known": t.recipe is not None,
                }
                for t in record.targets
            ],
        }

    def extract(state):
        if state["extraction_invocation_id"] == state["review_invocation_id"]:
            raise ValueError("取证与独立复核须使用不同调用身份")
        page = records(state)
        if not page:
            return {"claims": []}
        raw = extract_model(
            Extraction,
            extract_prompt,
            {
                "evidence": [
                    {"evidence_handle": k, **model_context(v)} for k, v in page.items()
                ],
            },
        )
        return {
            "claims": Extraction.model_validate(raw).model_dump(mode="json")["items"]
        }

    def ground(state):
        page = records(state)
        grounded = {}
        for item in Extraction.model_validate({"items": state["claims"]}).items:
            record = page.get(item.evidence_handle)
            if (
                record is None
                or item.evidence_quote not in record.feedback_text
                or any(
                    value is not None and value not in item.evidence_quote
                    for value in (
                        item.target_quote,
                        item.subject_quote,
                        item.reason_quote,
                    )
                )
            ):
                continue
            matches = [
                target
                for target in record.targets
                if target.label == item.target_quote
                and target.axis == item.axis
                and record.permits(target)
            ]
            if len(matches) != 1:
                continue
            payload = {
                "claim": item.model_dump(mode="json"),
                "target": matches[0].model_dump(mode="json"),
            }
            grounded[digest(payload)] = payload
        return {"grounded": grounded}

    def review(state):
        if not state["grounded"]:
            return {"verdicts": []}
        page = records(state)
        items = [
            {
                "claim_handle": key,
                "claim": value["claim"],
                "evidence": model_context(page[value["claim"]["evidence_handle"]]),
            }
            for key, value in state["grounded"].items()
        ]
        raw = review_model(Review, review_prompt, {"claims": items})
        return {"verdicts": Review.model_validate(raw).model_dump(mode="json")["items"]}

    def collect(state):
        page = records(state)
        verdicts = Review.model_validate({"items": state["verdicts"]}).items
        if len(verdicts) != len(state["grounded"]) or {
            item.claim_handle for item in verdicts
        } != set(state["grounded"]):
            raise ValueError("复核必须逐项返回且句柄唯一")
        result = []
        for item in verdicts:
            if item.verdict != "accept":
                continue
            if item.reason != "grounded":
                raise ValueError("复核通过须具有一致依据")
            bound = state["grounded"][item.claim_handle]
            claim = TextClaim.model_validate(bound["claim"])
            record = page[claim.evidence_handle]
            result.append(
                ReviewedFeedback(
                    source=record.source,
                    feedback=Feedback(
                        target=bound["target"],
                        stance=claim.stance,
                        reason_quote=claim.reason_quote,
                        evidence_quote=claim.evidence_quote,
                    ),
                ).model_dump(mode="json")
            )
        return {"signals": result}

    graph = StateGraph(State)
    nodes = ("extract_quoted", "ground_claim", "independent_review", "collect_signals")
    for name, action in zip(nodes, (extract, ground, review, collect), strict=True):
        graph.add_node(name, action)
    chain = (START, *nodes, END)
    for source, target in itertools.pairwise(chain):
        graph.add_edge(source, target)
    return graph
