"""Unwired router: A owns mounting and any service-to-service authority adapter."""

from typing import Annotated

from fastapi import APIRouter, Query, Request

from app.catalog.schemas import CatalogQuery, CatalogResult
from app.catalog.service import lookup_catalog
from app.core.dependencies import CurrentPrincipal
from app.core.protocol import Envelope, success

router = APIRouter(prefix="/api/v1/catalog", tags=["catalog"])


@router.get("/foods/resolve", response_model=Envelope[CatalogResult])
def resolve(request: Request, principal: CurrentPrincipal, query: Annotated[CatalogQuery, Query()]):
    return success(
        request.state.request_id,
        lookup_catalog(request.app.state.session_factory, principal.household_id, query),
    )
