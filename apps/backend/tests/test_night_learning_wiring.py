"""免 PostgreSQL 的接线契约用例：W08 规划上下文登记与 W11 消费校验。

现有用例只在真实 PostgreSQL 上覆盖这两个能力（tests/test_night_learning_postgres.py）。
这里用假 SessionFactory 固定它们对入口的契约：可信主体必填、同一标识幂等、
以及 W11 采纳事务在消费校验失败时整体回滚。用例不连库、不做迁移。
"""

from contextlib import contextmanager
from datetime import date, timedelta

import pytest
from fridge_bridge.night_learning import LearningView, MealLearningScope, NightConsumption
from sqlalchemy import inspect as sa_inspect

from app.core.errors import AppError
from app.core.security import utcnow
from app.night_learning import service
from app.night_learning.models import NightLearningState, NightPlanningContext
from app.recipes.models import RecipeHistory
from app.sessions.models import Household

HOME = "home_wiring"
TASK = "task_wiring"
USER = "user_wiring"
CONTEXT = "ctx_wiring"


def primary_key(row):
    """按模型主键列取存储键；NightLearningState 的主键是 household_id 而非 id。"""
    return tuple(getattr(row, column.key) for column in sa_inspect(type(row)).primary_key)


class FakeSession:
    """只实现本模块用到的读取与挂起写入；写入在事务边界才落到存储。"""

    def __init__(self, store):
        self._store = store
        self.pending = []

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def get(self, model, key):
        return self._store.get((model, key if isinstance(key, tuple) else (key,)))

    def add(self, row):
        self.pending.append(row)

    def flush(self):
        return None

    def scalar(self, statement):  # lock_household 的 with_for_update()
        # 单家庭 MVP：存储内只有一台冰箱所属家庭，锁定目标即该家庭。
        for (model, _key), row in self._store.items():
            if model is Household:
                return row
        return None

    def scalars(self, statement):  # revisions() 的证据投影，用例内无证据
        return []


class FakeSessions:
    """最小 session factory：begin() 提供真正的提交/回滚语义。"""

    def __init__(self, *rows):
        self._store = {(type(row), primary_key(row)): row for row in rows}
        self.commits = 0
        self.rollbacks = 0

    def __call__(self):
        return FakeSession(self._store)

    def find(self, model, key):
        return self._store.get((model, (key,)))

    def count(self, model):
        return sum(1 for (stored, _key) in self._store if stored is model)

    @contextmanager
    def begin(self):
        db = FakeSession(self._store)
        try:
            yield db
        except BaseException:
            self.rollbacks += 1
            raise
        else:
            for row in db.pending:
                self._store[(type(row), primary_key(row))] = row
            self.commits += 1


def household(profile_version=3):
    return Household(id=HOME, name="测试家庭", profile_version=profile_version)


def register(sessions, *, principal_id=USER, context_id=CONTEXT, **overrides):
    options = {
        "household_id": HOME,
        "task_id": TASK,
        "principal_id": principal_id,
        "context_id": context_id,
        "scope": MealLearningScope(planned_on=date(2026, 12, 10)),
        "expires_at": utcnow() + timedelta(minutes=5),
    }
    options.update(overrides)
    service.register_planning_context(sessions, **options)


def test_register_records_context_and_exposes_scope():
    sessions = FakeSessions(household())
    register(sessions)
    row = sessions.find(NightPlanningContext, CONTEXT)
    assert (row.household_id, row.task_id, row.principal_id) == (HOME, TASK, USER)
    assert sessions.commits == 1
    scope = service.planning_scope(sessions, HOME, TASK, USER, CONTEXT)
    assert scope.planned_on == date(2026, 12, 10)


@pytest.mark.parametrize("principal", [None, "", "   "])
def test_register_refuses_missing_principal(principal):
    sessions = FakeSessions(household())
    with pytest.raises(AppError) as error:
        register(sessions, principal_id=principal)
    assert (error.value.status, error.value.code) == (403, "FORBIDDEN")
    # 拒绝发生在事务之前：既不落库也不产生一次提交。
    assert sessions.commits == 0
    assert sessions.find(NightPlanningContext, CONTEXT) is None


def test_register_is_idempotent_for_same_identity():
    sessions = FakeSessions(household())
    register(sessions)
    register(sessions, scope=MealLearningScope(planned_on=date(2026, 12, 11)))
    assert sessions.count(NightPlanningContext) == 1
    assert sessions.commits == 2
    assert service.planning_scope(sessions, HOME, TASK, USER, CONTEXT).planned_on == date(
        2026, 12, 11
    )


def test_register_refuses_reusing_context_for_another_identity():
    sessions = FakeSessions(household())
    register(sessions)
    with pytest.raises(AppError) as error:
        register(sessions, principal_id="user_other")
    assert (error.value.status, error.value.code) == (403, "FORBIDDEN")
    assert sessions.find(NightPlanningContext, CONTEXT).principal_id == USER


def adoption(sessions, **consume):
    """W11 采纳事务：先写所选菜谱快照，再在同一事务内校验消费绑定。"""
    with sessions.begin() as db:
        db.add(
            RecipeHistory(
                id="recipe_wiring",
                household_id=HOME,
                result_ref="result_wiring",
                name="番茄炒蛋",
            )
        )
        service.validate_consumption(
            sessions,
            HOME,
            TASK,
            USER,
            NightConsumption(context_id=CONTEXT, **{"profile_version": 3, **consume}),
        )


def test_adoption_commits_when_consumption_matches():
    sessions = FakeSessions(household())
    register(sessions)
    adoption(sessions, learning_version=0)
    assert sessions.find(RecipeHistory, "recipe_wiring") is not None
    assert (sessions.commits, sessions.rollbacks) == (2, 0)


def test_adoption_rolls_back_when_candidate_left_the_view():
    sessions = FakeSessions(household())
    register(sessions)
    with pytest.raises(AppError) as error:
        adoption(sessions, learning_version=0, candidate_ids=("fish_taste",))
    assert (error.value.status, error.value.code) == (409, "VERSION_CONFLICT")
    assert "偏好已变化" in error.value.message
    assert sessions.rollbacks == 1
    # 入选快照与校验在同一事务：校验失败后不得留下任何快照。
    assert sessions.find(RecipeHistory, "recipe_wiring") is None


def learning_sessions(learning_version=4):
    return FakeSessions(
        household(),
        NightLearningState(
            household_id=HOME,
            source_cursor=0,
            consumed_cursor=0,
            learning_version=learning_version,
            view=LearningView().model_dump(mode="json"),
            reviewed=[],
            withdrawals={},
        ),
    )


def test_adoption_accepts_matching_learning_version():
    sessions = learning_sessions(4)
    register(sessions)
    adoption(sessions, learning_version=4)
    assert sessions.find(RecipeHistory, "recipe_wiring") is not None
    assert (sessions.commits, sessions.rollbacks) == (2, 0)


def test_adoption_rolls_back_when_learning_version_is_stale():
    sessions = learning_sessions(4)
    register(sessions)
    with pytest.raises(AppError) as error:
        adoption(sessions, learning_version=0)
    assert (error.value.status, error.value.code) == (409, "VERSION_CONFLICT")
    assert sessions.find(RecipeHistory, "recipe_wiring") is None


def test_consumption_is_refused_after_context_expires():
    sessions = FakeSessions(household())
    register(sessions, expires_at=utcnow() - timedelta(minutes=1))
    with pytest.raises(AppError) as error:
        adoption(sessions, learning_version=0)
    assert (error.value.status, error.value.code) == (403, "FORBIDDEN")
    assert sessions.find(RecipeHistory, "recipe_wiring") is None
