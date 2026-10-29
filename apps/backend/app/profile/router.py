from fastapi import APIRouter, Request

from app.core.dependencies import CurrentPrincipal
from app.core.protocol import Envelope, success
from app.profile.schemas import ProfileData
from app.profile.service import read_profile

router = APIRouter(prefix="/api/v1", tags=["profile"])


@router.get("/profile", response_model=Envelope[ProfileData])
def profile(request: Request, principal: CurrentPrincipal):
    return success(
        request.state.request_id,
        read_profile(
            request.app.state.session_factory,
            principal.household_id,
            request.app.state.health_reference,
        ),
    )
