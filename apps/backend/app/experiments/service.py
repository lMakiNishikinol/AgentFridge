"""探索配方实验区：候选版本、真实试做、评分与幂等转菜谱历史。

状态机：``saved`` --试做--> ``tried`` --评分--> ``rated`` --明确好吃--> ``promoted``；
试做带 changes 时视为配方改动，版本 +1 并把 state 退回 ``saved``，旧版本的评分不再参与判断。
"""

from sqlalchemy import func, select

from app.bridge.models import BridgeProposal
from app.core.errors import AppError
from app.core.mutations import audit, mutate
from app.core.security import new_id, utcnow
from app.experiments.models import (
    RecipeExperiment,
    RecipeExperimentRating,
    RecipeExperimentTrial,
)
from app.experiments.schemas import (
    ExperimentDetail,
    ExperimentPage,
    ExperimentPromotion,
    ExperimentRating,
    ExperimentSummary,
    ExperimentTrial,
)
from app.recipes.models import RecipeHistory


def _find(db, household_id, experiment_ref):
    row = db.scalar(
        select(RecipeExperiment).where(
            RecipeExperiment.id == experiment_ref,
            RecipeExperiment.household_id == household_id,
        )
    )
    if row is None:
        raise AppError(404, "NOT_FOUND", "实验配方不存在")
    return row


def _title(row):
    option = (row.payload or {}).get("option") or {}
    return option.get("title")


def _rating_out(row):
    return ExperimentRating(
        rating_ref=row.id,
        version=row.version,
        score=row.score,
        tasty=row.tasty,
        comment=row.comment,
        created_at=row.created_at,
    )


def _trial_out(row):
    return ExperimentTrial(
        trial_ref=row.id,
        version=row.version,
        made_at=row.made_at,
        changes=row.changes or [],
        note=row.note,
        created_at=row.created_at,
    )


def _trials(db, experiment_id):
    return db.scalars(
        select(RecipeExperimentTrial)
        .where(RecipeExperimentTrial.experiment_id == experiment_id)
        .order_by(RecipeExperimentTrial.created_at.asc(), RecipeExperimentTrial.id.asc())
    ).all()


def _ratings(db, experiment_id):
    return db.scalars(
        select(RecipeExperimentRating)
        .where(RecipeExperimentRating.experiment_id == experiment_id)
        .order_by(RecipeExperimentRating.created_at.asc(), RecipeExperimentRating.id.asc())
    ).all()


def _latest_rating(ratings, version):
    """当前版本的最新评分；改版后旧版本评分一律不参与判定。"""
    return next((row for row in reversed(ratings) if row.version == version), None)


def _detail(db, row):
    trials = _trials(db, row.id)
    ratings = _ratings(db, row.id)
    latest = _latest_rating(ratings, row.version)
    return ExperimentDetail(
        experiment_ref=row.id,
        state=row.state,
        title=_title(row),
        version=row.version,
        recipe_id=row.recipe_id,
        result_ref=row.result_ref,
        trial_count=len(trials),
        latest_rating=_rating_out(latest) if latest is not None else None,
        created_at=row.created_at,
        updated_at=row.updated_at,
        trials=[_trial_out(item) for item in trials],
        ratings=[_rating_out(item) for item in ratings],
        payload=row.payload or {},
    )


def _promotion(db, row, already_promoted):
    """转历史回执：重复调用不改库，只把 already_promoted 置真。"""
    detail = _detail(db, row)
    return ExperimentPromotion(**detail.model_dump(), already_promoted=already_promoted).model_dump(
        mode="json"
    )


def _meal_source(db, household_id, result_ref, option_id):
    """实验只能从已通过复核的 meal 提案派生，且受 household 隔离约束。"""
    row = db.scalar(
        select(BridgeProposal).where(
            BridgeProposal.id == result_ref, BridgeProposal.household_id == household_id
        )
    )
    if row is None:
        raise AppError(404, "NOT_FOUND", "提案不存在")
    if row.kind != "meal":
        raise AppError(409, "EXPERIMENT_SOURCE_INVALID", "只有用餐提案可以创建实验配方")
    if row.review_status != "passed":
        raise AppError(409, "REVIEW_REQUIRED", "该版本尚未通过独立复核")
    options = row.payload.get("options") or []
    if option_id is None:
        recommended = row.payload.get("recommended_option_id")
        option = next(
            (item for item in options if item.get("option_id") == recommended),
            options[0] if options else None,
        )
    else:
        option = next((item for item in options if item.get("option_id") == option_id), None)
        if option is None:
            raise AppError(404, "NOT_FOUND", "提案中没有该选项")
    if option is None:
        raise AppError(409, "EXPERIMENT_SOURCE_INVALID", "该提案没有可用方案")
    return row, option


def _source_snapshot(proposal, option):
    """候选快照：保留提案版本与哈希，改版时 payload 仍由它派生。"""
    return {
        "proposal_result_ref": proposal.id,
        "proposal_version": proposal.proposal_version,
        "payload_hash": proposal.payload_hash,
        "option_id": option.get("option_id"),
        "option": option,
        "sources": proposal.sources or [],
    }


def create_experiment(sessions, principal, body, key):
    option_id = body.option_id or ""

    def apply(db, home):
        # result_ref+option_id 是稳定身份：换一个幂等键重放也必须返回同一个实验。
        existing = db.scalar(
            select(RecipeExperiment).where(
                RecipeExperiment.household_id == home.id,
                RecipeExperiment.result_ref == body.result_ref,
                RecipeExperiment.option_id == option_id,
            )
        )
        if existing is not None:
            return _detail(db, existing).model_dump(mode="json")
        proposal, option = _meal_source(db, home.id, body.result_ref, body.option_id)
        now = utcnow()
        row = RecipeExperiment(
            id=new_id("experiment"),
            household_id=home.id,
            result_ref=proposal.id,
            option_id=option_id,
            version=1,
            state="saved",
            payload=_source_snapshot(proposal, option),
            created_at=now,
            updated_at=now,
        )
        db.add(row)
        audit(
            db,
            principal,
            f"experiment:{row.id}",
            {},
            {"state": row.state, "version": row.version, "result_ref": row.result_ref},
            "从已复核用餐提案创建实验配方",
        )
        return _detail(db, row).model_dump(mode="json")

    return mutate(
        sessions,
        principal,
        key,
        f"experiment.create:{body.result_ref}:{option_id}",
        body.model_dump(mode="json"),
        apply,
    )


def read_experiment(sessions, household_id, experiment_ref):
    with sessions() as db:
        return _detail(db, _find(db, household_id, experiment_ref))


def _summary(row, trial_count, latest):
    return ExperimentSummary(
        experiment_ref=row.id,
        state=row.state,
        title=_title(row),
        version=row.version,
        recipe_id=row.recipe_id,
        result_ref=row.result_ref,
        trial_count=trial_count,
        latest_rating=_rating_out(latest) if latest is not None else None,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def list_experiments(sessions, household_id, query):
    conditions = [RecipeExperiment.household_id == household_id]
    if query.state is not None:
        conditions.append(RecipeExperiment.state == query.state)
    with sessions() as db:
        total = db.scalar(select(func.count()).select_from(RecipeExperiment).where(*conditions))
        rows = db.scalars(
            select(RecipeExperiment)
            .where(*conditions)
            .order_by(RecipeExperiment.updated_at.desc(), RecipeExperiment.id.desc())
            .limit(query.limit)
            .offset(query.offset)
        ).all()
        ids = [row.id for row in rows]
        if not ids:
            return ExperimentPage(items=[], total=total or 0)
        counts = dict(
            db.execute(
                select(RecipeExperimentTrial.experiment_id, func.count())
                .where(RecipeExperimentTrial.experiment_id.in_(ids))
                .group_by(RecipeExperimentTrial.experiment_id)
            ).all()
        )
        grouped = {}
        for rating in db.scalars(
            select(RecipeExperimentRating)
            .where(RecipeExperimentRating.experiment_id.in_(ids))
            .order_by(RecipeExperimentRating.created_at.asc(), RecipeExperimentRating.id.asc())
        ):
            grouped.setdefault(rating.experiment_id, []).append(rating)
        return ExperimentPage(
            items=[
                _summary(
                    row,
                    counts.get(row.id, 0),
                    _latest_rating(grouped.get(row.id, []), row.version),
                )
                for row in rows
            ],
            total=total or 0,
        )


def record_trial(sessions, principal, experiment_ref, body, key):
    def apply(db, home):
        row = _find(db, home.id, experiment_ref)
        now = utcnow()
        before = {"state": row.state, "version": row.version}
        # 试做记录永远归属"被试做的那一版"；改动生成的新版本要重新试做才能评分。
        trial_version = row.version
        changes = [change.model_dump(by_alias=True) for change in body.changes]
        if changes:
            # 配方改动 = 新版本：改动覆盖到候选快照的方案体，state 回 saved，旧评分不再复用。
            payload = dict(row.payload or {})
            option = dict(payload.get("option") or {})
            for change in body.changes:
                option[change.field] = change.to
            payload["option"] = option
            row.payload = payload
            row.version += 1
            row.state = "saved"
            row.recipe_id = None
        else:
            row.state = "tried"
        row.updated_at = now
        db.add(
            RecipeExperimentTrial(
                id=new_id("trial"),
                household_id=home.id,
                experiment_id=row.id,
                version=trial_version,
                made_at=body.made_at,
                changes=changes or None,
                note=body.note,
                created_at=now,
            )
        )
        audit(
            db,
            principal,
            f"experiment:{row.id}",
            before,
            {"state": row.state, "version": row.version, "changes": len(changes)},
            "记录真实试做",
        )
        return _detail(db, row).model_dump(mode="json")

    return mutate(
        sessions,
        principal,
        key,
        f"experiment.trial:{experiment_ref}",
        body.model_dump(mode="json", by_alias=True),
        apply,
    )


def rate_experiment(sessions, principal, experiment_ref, body, key):
    def apply(db, home):
        row = _find(db, home.id, experiment_ref)
        before = {"state": row.state, "version": row.version}
        trial = db.scalar(
            select(RecipeExperimentTrial)
            .where(
                RecipeExperimentTrial.experiment_id == row.id,
                RecipeExperimentTrial.version == row.version,
            )
            .order_by(RecipeExperimentTrial.created_at.desc(), RecipeExperimentTrial.id.desc())
            .limit(1)
        )
        if trial is None:
            raise AppError(409, "EXPERIMENT_NOT_TRIED", "当前版本还没有试做记录")
        now = utcnow()
        db.add(
            RecipeExperimentRating(
                id=new_id("rating"),
                household_id=home.id,
                experiment_id=row.id,
                trial_id=trial.id,
                version=row.version,
                score=body.score,
                tasty=body.tasty,
                comment=body.comment,
                created_at=now,
            )
        )
        row.state = "rated"
        row.updated_at = now
        audit(
            db,
            principal,
            f"experiment:{row.id}",
            before,
            {"state": row.state, "version": row.version, "score": body.score, "tasty": body.tasty},
            "试做后评分",
        )
        return _detail(db, row).model_dump(mode="json")

    return mutate(
        sessions,
        principal,
        key,
        f"experiment.rating:{experiment_ref}",
        body.model_dump(mode="json"),
        apply,
    )


def _ingredient_line(item):
    name = item.get("name") or ""
    quantity = item.get("quantity") or ""
    unit = item.get("unit") or ""
    return f"{name} {quantity}{unit}".strip()


def _history_snapshot(row, latest, trials):
    option = (row.payload or {}).get("option") or {}
    return {
        "experiment_ref": row.id,
        "experiment_version": row.version,
        "proposal_result_ref": row.result_ref,
        "option_id": row.option_id,
        "payload_hash": (row.payload or {}).get("payload_hash"),
        "option": option,
        "rating": {
            "rating_ref": latest.id,
            "score": latest.score,
            "tasty": latest.tasty,
            "comment": latest.comment,
            "version": latest.version,
            "created_at": latest.created_at.isoformat(),
        },
        "trials": [
            {
                "trial_ref": trial.id,
                "version": trial.version,
                "made_at": trial.made_at.isoformat(),
                "note": trial.note,
                "changes": trial.changes or [],
            }
            for trial in trials
        ],
    }


def promote_experiment(sessions, principal, experiment_ref, key):
    def apply(db, home):
        row = _find(db, home.id, experiment_ref)
        if row.recipe_id is not None:
            return _promotion(db, row, True)
        trials = _trials(db, row.id)
        current = [trial for trial in trials if trial.version == row.version]
        latest = _latest_rating(_ratings(db, row.id), row.version)
        if not current or latest is None or latest.tasty is not True:
            raise AppError(409, "EXPERIMENT_NOT_TASTY", "当前版本需要先试做并给出“明确好吃”的评分")
        option = (row.payload or {}).get("option") or {}
        now = utcnow()
        snapshot = _history_snapshot(row, latest, current)
        fields = {
            "name": option.get("title") or "实验配方",
            "mode": option.get("mode") or "",
            "description": option.get("description") or "",
            "ingredients": [_ingredient_line(item) for item in option.get("ingredients") or []],
            "steps": option.get("steps") or [],
            "sources": [f"用餐提案 {row.result_ref}", f"实验配方 {row.id} · v{row.version}"],
            "proposal_snapshot": snapshot,
            "updated_at": now,
        }
        history = db.scalar(select(RecipeHistory).where(RecipeHistory.result_ref == row.id))
        if history is None:
            history = RecipeHistory(
                id=new_id("recipe"),
                household_id=home.id,
                result_ref=row.id,
                status="accepted",
                version=0,
                created_at=now,
                **fields,
            )
            db.add(history)
            # recipe_experiments.recipe_id 显式指向它，先落库再回填外键。
            db.flush()
            home.recipes_version += 1
        else:
            for name, value in fields.items():
                setattr(history, name, value)
        row.recipe_id = history.id
        row.state = "promoted"
        row.updated_at = now
        audit(
            db,
            principal,
            f"experiment:{row.id}",
            {"state": "rated", "recipe_id": None},
            {"state": row.state, "recipe_id": history.id, "version": row.version},
            "明确好吃后转入菜谱历史",
        )
        return _promotion(db, row, False)

    return mutate(
        sessions,
        principal,
        key,
        f"experiment.promote:{experiment_ref}",
        {},
        apply,
    )
