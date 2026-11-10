from sqlalchemy import and_, or_, select
from sqlalchemy.exc import SQLAlchemyError

from app.catalog.models import CatalogAlias, CatalogCategory, CatalogFood
from app.catalog.schemas import (
    NORMALIZER_VERSION,
    CatalogQuery,
    CatalogResult,
    CategoryRef,
    FoodCandidate,
    MatchEvidence,
    normalize_name,
)
from app.core.errors import AppError


def lookup_statement(household_id: str, query: CatalogQuery):
    normalized = normalize_name(query.name)
    # One statement gives the food, category and evidence a single DB snapshot.
    return (
        select(CatalogFood, CatalogCategory, CatalogAlias)
        .join(CatalogCategory, CatalogCategory.id == CatalogFood.category_id)
        .outerjoin(
            CatalogAlias,
            and_(
                CatalogAlias.food_id == CatalogFood.id,
                CatalogAlias.normalized_alias == normalized,
                CatalogAlias.locale == query.locale,
                CatalogAlias.normalizer_version == NORMALIZER_VERSION,
                CatalogAlias.status == "active",
                or_(CatalogAlias.household_id.is_(None), CatalogAlias.household_id == household_id),
            ),
        )
        .where(
            CatalogFood.status == "active",
            or_(
                and_(
                    CatalogFood.normalized_name == normalized,
                    CatalogFood.locale == query.locale,
                    CatalogFood.normalizer_version == NORMALIZER_VERSION,
                ),
                CatalogAlias.id.is_not(None),
            ),
        )
        .order_by(CatalogFood.id, CatalogAlias.id)
    )


def lookup_catalog(session_factory, household_id: str, query: CatalogQuery) -> CatalogResult:
    """Union exact canonical/global/household hits, merging evidence by food_id.

    No scope overrides another: distinct food IDs remain ambiguous.
    household_id must come from server authentication, never model/client input.
    """
    if not household_id:
        raise AppError(403, "FORBIDDEN", "缺少可信家庭作用域")
    normalized = normalize_name(query.name)
    try:
        with session_factory() as db:
            rows = db.execute(lookup_statement(household_id, query)).all()
    except SQLAlchemyError as exc:
        raise AppError(503, "UPSTREAM_UNAVAILABLE", "食品目录暂不可用") from exc

    candidates = {}
    for food, category, alias in rows:
        entry = candidates.setdefault(food.id, (food, category, {}))
        evidence = entry[2]
        if (
            food.normalized_name == normalized
            and food.locale == query.locale
            and food.normalizer_version == NORMALIZER_VERSION
        ):
            evidence[("canonical", food.id)] = _evidence("canonical", food, food.canonical_name)
        if alias is not None:
            kind = "global_alias" if alias.household_id is None else "household_alias"
            evidence[(kind, alias.id)] = _evidence(kind, alias, alias.alias_text)
    values = [
        FoodCandidate(
            food_id=food.id,
            food_version=food.version,
            name=food.canonical_name,
            category=CategoryRef(
                category_id=category.id, name=category.name, version=category.version
            ),
            evidence=[evidence[key] for key in sorted(evidence)],
        )
        for food, category, evidence in (candidates[key] for key in sorted(candidates))
    ]
    return CatalogResult(
        query=query.name,
        normalized_name=normalized,
        status="unmatched" if not values else "matched" if len(values) == 1 else "ambiguous",
        candidates=values,
    )


def _evidence(kind, record, text):
    return MatchEvidence(
        kind=kind,
        record_id=record.id,
        record_version=record.version,
        matched_text=text,
        source_ref=record.source_ref,
        source_version=record.source_version,
    )
