from typing import Annotated

from fastapi import APIRouter, Query, Request

from app.core.dependencies import CurrentPrincipal
from app.core.protocol import Envelope, success
from app.inventory.schemas import InventoryData, InventoryQuery
from app.inventory.service import list_inventory

router = APIRouter(prefix="/api/v1", tags=["inventory"])


@router.get("/inventory", response_model=Envelope[InventoryData])
def inventory(
    request: Request, principal: CurrentPrincipal, query: Annotated[InventoryQuery, Query()]
):
    data = list_inventory(request.app.state.session_factory, principal.household_id, query)
    return success(request.state.request_id, data)
