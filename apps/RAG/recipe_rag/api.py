from contextlib import asynccontextmanager
import hmac
import uuid

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.exceptions import HTTPException

from fridge_bridge.nutrition_rag import NutritionSearchRequest, NutritionSearchResponse

from .config import Settings
from .models import Model, RagError, SearchData, SearchRequest, TASTE_LABELS
from .service import RetrievalService


class SearchResponse(Model):
    data: SearchData
    request_id: str


def create_app(settings=None, service_factory=RetrievalService):
    settings = settings or Settings.from_env()
    if len(settings.api_token.get_secret_value()) < 32:
        raise RagError("API_TOKEN_MISSING", "Set a random RAG_API_TOKEN of at least 32 characters")

    @asynccontextmanager
    async def lifespan(app):
        service = service_factory(settings)
        app.state.service = service
        try:
            yield
        finally:
            service.close()

    app = FastAPI(title="AgentFridge RAG", version="0.1.0", lifespan=lifespan)
    bearer = HTTPBearer(auto_error=False)

    def authorize(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        if credentials is None or not hmac.compare_digest(credentials.credentials.encode(), settings.api_token.get_secret_value().encode()):
            raise RagError("UNAUTHORIZED", "A valid RAG bearer token is required", 401)

    @app.middleware("http")
    async def request_id(request, call_next):
        request.state.request_id = uuid.uuid4().hex
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        response.headers["Cache-Control"] = "no-store"
        return response

    def error(request, code, message, status):
        return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}, "request_id": request.state.request_id},
                            headers={"WWW-Authenticate": "Bearer"} if status == 401 else None)

    @app.exception_handler(RagError)
    async def rag_error(request, exc):
        return error(request, exc.code, exc.message, exc.status)

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request, exc):
        return error(request, "INVALID_REQUEST", "Request does not match the endpoint schema", 422)

    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        return error(request, "HTTP_ERROR", "Request could not be handled", exc.status_code)

    @app.exception_handler(Exception)
    async def internal_error(request, exc):
        return error(request, "INTERNAL_ERROR", "Retrieval is temporarily unavailable", 500)

    @app.get("/health/live")
    def live():
        return {"status": "ok"}

    @app.get("/health/ready", dependencies=[Depends(authorize)])
    def ready(request: Request):
        return {"status": "ok", **request.app.state.service.ready()}

    @app.get("/v1/recipes/preferences", dependencies=[Depends(authorize)])
    def preferences():
        return {"labels": TASTE_LABELS}

    @app.post("/v1/recipes/search", response_model=SearchResponse, dependencies=[Depends(authorize)])
    def search(body: SearchRequest, request: Request):
        return SearchResponse(data=request.app.state.service.search(body), request_id=request.state.request_id)

    @app.post("/v1/nutrition/search", response_model=NutritionSearchResponse, dependencies=[Depends(authorize)])
    def search_nutrition(body: NutritionSearchRequest, request: Request):
        return NutritionSearchResponse(data=request.app.state.service.search_nutrition(body),
                                       request_id=request.state.request_id)

    return app
