from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Query, Request

from app.chat import service
from app.chat.schemas import (
    Agent,
    ChatQuery,
    ConversationChange,
    ConversationData,
    ConversationPage,
    ConversationSummary,
    FolderData,
    FolderDeleted,
    FolderInput,
    MessageInput,
    MessageSendData,
    PinInput,
    RouteId,
)
from app.core.dependencies import CurrentPrincipal
from app.core.mutations import OperationKey, WritePrincipal
from app.core.pagination import PageQuery
from app.core.protocol import Envelope, success
from app.jobs.dependencies import CloudRuntime

router = APIRouter(prefix="/api/v1/chat", tags=["chat-history"])


@router.get("/conversations", response_model=Envelope[ConversationPage])
def conversations(
    request: Request, principal: CurrentPrincipal, query: Annotated[ChatQuery, Query()]
):
    return success(
        request.state.request_id,
        service.list_conversations(
            request.app.state.session_factory, principal.household_id, query
        ),
    )


@router.get("/conversations/{agent}/{route_id}", response_model=Envelope[ConversationData])
def conversation(
    request: Request,
    principal: CurrentPrincipal,
    agent: Agent,
    route_id: RouteId,
    query: Annotated[PageQuery, Query()],
):
    return success(
        request.state.request_id,
        service.get_conversation(
            request.app.state.session_factory, principal.household_id, agent, route_id, query
        ),
    )


@router.post("/conversations/{agent}/{route_id}/pin", response_model=Envelope[ConversationSummary])
def pin(
    request: Request,
    principal: WritePrincipal,
    key: OperationKey,
    agent: Agent,
    route_id: RouteId,
    body: PinInput,
):
    return success(
        request.state.request_id,
        service.pin_conversation(
            request.app.state.session_factory, principal, agent, route_id, body, key
        ),
    )


@router.post(
    "/conversations/{agent}/{route_id}/messages",
    response_model=Envelope[MessageSendData],
    status_code=202,
)
async def send_message(
    request: Request,
    principal: WritePrincipal,
    key: OperationKey,
    agent: Agent,
    route_id: RouteId,
    body: MessageInput,
    runtime: CloudRuntime,
    background: BackgroundTasks,
):
    """W08 异步受理：立即回 202 排队回执，云端调用在后台执行。

    后台任务由 ``BackgroundTasks`` 调度（测试环境会在响应后跑完，结果可直接读回），
    真实阶段与终态由 ``GET /api/v1/tasks/{task_id}`` 给出。
    """
    return success(
        request.state.request_id,
        await service.send_message(
            request.app.state.session_factory,
            principal,
            agent,
            route_id,
            body,
            key,
            runtime,
            request.app.state.settings.agentarts_timeout,
            # W13：回合提交/回写后唤醒状态流，页面重新读取 W09。
            request.app.state.updates_notifier,
            schedule=background.add_task,
        ),
    )


@router.post(
    "/conversations/{agent}/{route_id}/management", response_model=Envelope[ConversationSummary]
)
def manage(
    request: Request,
    principal: WritePrincipal,
    key: OperationKey,
    agent: Agent,
    route_id: RouteId,
    body: ConversationChange,
):
    return success(
        request.state.request_id,
        service.change_conversation(
            request.app.state.session_factory, principal, agent, route_id, body, key
        ),
    )


@router.get("/folders", response_model=Envelope[list[FolderData]])
def folders(request: Request, principal: CurrentPrincipal):
    return success(
        request.state.request_id,
        service.folders(request.app.state.session_factory, principal.household_id),
    )


@router.post("/folders", response_model=Envelope[FolderData])
def create_folder(
    request: Request, principal: WritePrincipal, key: OperationKey, body: FolderInput
):
    return success(
        request.state.request_id,
        service.change_folder(request.app.state.session_factory, principal, None, body.name, key),
    )


@router.put("/folders/{folder_id}", response_model=Envelope[FolderData])
def rename_folder(
    request: Request,
    principal: WritePrincipal,
    key: OperationKey,
    folder_id: str,
    body: FolderInput,
):
    return success(
        request.state.request_id,
        service.change_folder(
            request.app.state.session_factory, principal, folder_id, body.name, key
        ),
    )


@router.delete("/folders/{folder_id}", response_model=Envelope[FolderDeleted])
def delete_folder(request: Request, principal: WritePrincipal, key: OperationKey, folder_id: str):
    return success(
        request.state.request_id,
        service.change_folder(request.app.state.session_factory, principal, folder_id, None, key),
    )
