from app.core.errors import AppError
from app.profile.models import HouseholdProfile
from app.profile.schemas import InferredNeed, ProfileData
from app.sessions.models import Household

_INFERRED_TITLES = {
    "food_preference": "食物偏好",
    "meal_time": "用餐时间",
    "cooking_preference": "烹饪偏好",
}


def _inferred_needs(values) -> list[InferredNeed]:
    needs = []
    for value in values or []:
        if {"key", "value", "evidence_ids"} <= value.keys():
            key = value["key"]
            needs.append(
                InferredNeed(
                    title=_INFERRED_TITLES[key],
                    description=value["value"],
                    source="基于对话证据的待确认推测",
                    evidence_refs=value["evidence_ids"],
                    updated_at=None,
                )
            )
        else:
            needs.append(InferredNeed.model_validate(value))
    return needs


def read_profile(session_factory, household_id, reference):
    with session_factory() as db:
        home = db.get(Household, household_id)
        if home is None:
            raise AppError(404, "NOT_FOUND", "资源不存在")
        row = db.get(HouseholdProfile, household_id)
        personalized = bool(row and row.personalized)
        return ProfileData(
            profile_version=home.profile_version,
            mode="personalized" if personalized else "default",
            label="已保存的家庭健康资料" if personalized else "默认，未个性化",
            explicit_preferences=row.explicit_preferences if row else [],
            restrictions=row.restrictions if row else [],
            targets=row.targets if personalized else [],
            inferred=_inferred_needs(row.inferred if row else []),
            sources=row.sources if row else [],
            default_reference=reference,
            missing_fields=[] if personalized else ["personalized_profile"],
        )
