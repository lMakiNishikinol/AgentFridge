from fastapi import APIRouter, Request, Response

from app.core.dependencies import CurrentPrincipal
from app.media.service import read_photo

router = APIRouter(prefix="/api/v1", tags=["media"])


@router.get(
    "/media/{photo_id}",
    response_class=Response,
    responses={200: {"content": {"image/jpeg": {}, "image/png": {}, "image/webp": {}}}},
)
def media(request: Request, principal: CurrentPrincipal, photo_id: str):
    body, media_type = read_photo(
        request.app.state.session_factory,
        request.app.state.settings,
        principal.household_id,
        photo_id,
    )
    return Response(content=body, media_type=media_type)
