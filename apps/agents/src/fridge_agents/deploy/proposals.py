"""③④ 草稿的保存与复核：T02 保存、T04 判定、T05 记录全部经 MCP 业务工具。

复核图只负责编排顺序（保存 → 判定 → 独立复核 → 记录），真实工具调用在这里绑定。
每个提案使用自己的执行器，操作标识由提案内容与请求身份派生，重放时同标识复用。
"""

from collections.abc import Callable

from pydantic import SecretStr

from fridge_bridge.business import (
    ProposalCreated,
    ReviewRecord,
    ReviewResult,
    ValidationResult,
    proposal_hash,
)
from fridge_bridge.contracts import digest
from fridge_bridge.runtime import ReviewerRequest

from fridge_agents.orchestration.review import (
    ReviewInput,
    ReviewServices,
    ReviewVerdict,
    RuleVerdict,
    SavedDraft,
)
from fridge_agents.orchestration.transport.adapters import (
    StreamableMCPClient,
    ToolExecutor,
)


def _executor(state_dir, mcp, request) -> ToolExecutor:
    return ToolExecutor(
        state_dir,
        request.request_id,
        request.context_id,
        transport=StreamableMCPClient(
            mcp.endpoint,
            SecretStr(mcp.token),
            protocol_version=mcp.protocol_version,
            timeout=mcp.timeout,
        ),
        request_id_from_grant=True,
    )


def _data(result, model):
    if not result.ok:
        raise ValueError(result.error.code if result.error else "TOOL_FAILED")
    return model.model_validate(result.data)


def _binding(saved: SavedDraft) -> dict:
    return saved.model_dump(mode="json")


def build_review_services(
    settings,
    *,
    reviewer: Callable[[ReviewInput, SavedDraft, ReviewerRequest], object] | None = None,
) -> ReviewServices:
    """把复核图接到业务 MCP。

    `settings.mcp` 必须就绪；`reviewer` 缺省时由装配端传入独立模型复核。
    """
    if settings.mcp is None:
        raise ValueError("复核需要 AGENTFRIDGE_MCP_ENDPOINT")
    # T02/T04 属于 planner 角色；T05 必须由独立 reviewer 凭据写入。
    review_mcp = settings.review_mcp or settings.mcp

    def save(value: ReviewInput, previous: SavedDraft | None) -> SavedDraft:
        if previous is not None:
            # T02 只创建新提案；后端没有“同提案新版本”的写入工具。
            raise ValueError("PROPOSAL_REVISION_NOT_ENABLED")
        proposal = value.proposal
        logical = "proposal:" + digest(
            [proposal.kind, proposal.model_dump(mode="json")]
        )
        created = _data(
            _executor(settings.tool_state_dir, settings.mcp, value.request).execute(
                "fridge_proposal_create",
                proposal.model_dump(mode="json"),
                logical_id=logical,
            ),
            ProposalCreated,
        )
        if created.payload_hash != proposal_hash(proposal):
            raise ValueError("保存回执与草稿内容不匹配")
        return SavedDraft(
            result_ref=created.result_ref,
            expected_proposal_version=created.proposal_version,
            payload_hash=created.payload_hash,
        )

    def validate(value: ReviewInput, saved: SavedDraft) -> RuleVerdict:
        verdict = _data(
            _executor(settings.tool_state_dir, settings.mcp, value.request).execute(
                "fridge_proposal_validate",
                _binding(saved),
                logical_id="validate:" + saved.result_ref,
            ),
            ValidationResult,
        )
        if (verdict.result_ref, verdict.payload_hash) != (
            saved.result_ref,
            saved.payload_hash,
        ):
            raise ValueError("规则判定绑定了其他提案")
        # 后端没给逐项结论（eligible=None）时，表示全部选项都通过硬校验；
        # 这里必须展开成具体 option_id，否则独立复核的通过项会被判成“超出合格集合”。
        eligible = verdict.eligible_option_ids
        if eligible is None:
            payload = value.proposal.payload
            eligible = [
                option.option_id
                for option in (getattr(payload, "options", None) or [])
            ]
        return RuleVerdict(
            result_ref=saved.result_ref,
            expected_proposal_version=saved.expected_proposal_version,
            payload_hash=saved.payload_hash,
            passed=verdict.hard_ok,
            eligible_option_ids=list(eligible),
            issues=[*verdict.issues, *verdict.option_issues],
        )

    def review_identity(value: ReviewInput, saved: SavedDraft) -> ReviewerRequest:
        request = value.request
        return ReviewerRequest(
            request_id=request.request_id,
            task_id=request.task_id,
            invocation_id="rev_"
            + digest([request.request_id, saved.result_ref])[:24],
            context_id=request.context_id,
            execution_not_after=request.execution_not_after,
            reply_deadline_at=request.reply_deadline_at,
            checkpoint_id=request.checkpoint_id,
            planner_invocation_id=request.invocation_id,
            result_ref=saved.result_ref,
            expected_proposal_version=saved.expected_proposal_version,
            payload_hash=saved.payload_hash,
        )

    def review(
        value: ReviewInput, saved: SavedDraft, identity: ReviewerRequest
    ) -> ReviewVerdict:
        if reviewer is None:
            raise ValueError("缺少独立复核模型")
        return ReviewVerdict.model_validate(reviewer(value, saved, identity))

    def record(
        value: ReviewInput,
        saved: SavedDraft,
        rules: RuleVerdict,
        identity: ReviewerRequest,
        verdict: ReviewVerdict,
    ) -> None:
        # 只有与“整份提案”相关的问题才整单否决；选项级问题由 approved 集合裁剪，
        # 这样一份提案里合格的那条仍可通过复核（否则永远拿不到 passed）。
        blocking = any(
            issue.severity in {"hard", "missing"}
            and not (issue.field or "").startswith("payload.options.")
            for issue in verdict.issues
        )
        _data(
            _executor(settings.tool_state_dir, review_mcp, value.request).execute(
                "fridge_review_record",
                ReviewRecord(
                    result_ref=saved.result_ref,
                    expected_proposal_version=saved.expected_proposal_version,
                    payload_hash=saved.payload_hash,
                    approved_option_ids=[]
                    if blocking
                    else (verdict.approved_option_ids or None),
                    semantic_ok=verdict.passed and not blocking,
                    issues=verdict.issues,
                ).model_dump(mode="json"),
                logical_id="review:" + identity.invocation_id,
            ),
            ReviewResult,
        )

    return ReviewServices(
        save=save,
        validate=validate,
        review_identity=review_identity,
        review=review,
        record=record,
    )


def build_proposal_graph(settings, services: ReviewServices):
    from fridge_agents.orchestration.review import build_review_graph

    return build_review_graph(services).compile()


__all__ = ["build_proposal_graph", "build_review_services"]
