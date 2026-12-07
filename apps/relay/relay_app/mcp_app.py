import asyncio
import json
from functools import partial

import anyio
from fridge_bridge.business import (
    validate_result_binding,
)
from fridge_bridge.contracts import NIGHT_READ_TOOL, BusinessResult, ErrorBody, ToolInput
from fridge_bridge.night_transport import (
    TRANSPORT_INPUTS,
    TRANSPORT_OUTPUTS,
    validate_transport_result,
)
from mcp.server.lowlevel import Server
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, ListToolsResult, TextContent, Tool
from pydantic import ValidationError

from relay_app.db import now
from relay_app.errors import RelayError


def create_mcp_app(service, settings, *, json_response=True):
    async def run(function, *args, **kwargs):
        return await anyio.to_thread.run_sync(partial(function, *args, **kwargs))

    async def list_tools(ctx, params):
        grant_id = ctx.request.state.relay_grant_id
        names = await run(service.tools, grant_id)
        return ListToolsResult(
            tools=[
                Tool(
                    name=name,
                    description=(
                        "Access an authorized phone tool. Transport IDs must be "
                        "supplied by a trusted caller wrapper."
                    ),
                    input_schema=TRANSPORT_INPUTS[name].model_json_schema(),
                    output_schema=TRANSPORT_OUTPUTS[name].model_json_schema(),
                )
                for name in names
            ]
        )

    async def call_tool(ctx, params):
        grant_id = ctx.request.state.relay_grant_id
        request_id = await run(service.request_id, grant_id)
        delivered = False
        call = None
        enqueued = False
        try:
            if params.name not in TRANSPORT_INPUTS:
                raise RelayError(404, "TOOL_NOT_FOUND", "Unknown business tool")
            wire = TRANSPORT_INPUTS[params.name].model_validate(params.arguments or {})
            call = ToolInput.model_validate(wire.model_dump(mode="json"))
            await run(service.enqueue, grant_id, params.name, call)
            enqueued = True
            while True:
                state = await run(service.grant_status, grant_id, call.execution_id)
                if state["business_result"] is not None and state["mode"] == "active":
                    try:
                        result = validate_transport_result(
                            params.name, state["business_result"], request_id=request_id
                        )
                        if params.name != NIGHT_READ_TOOL:
                            validate_result_binding(params.name, call, result)
                    except ValueError:
                        raise RelayError(
                            502, "TOOL_RESULT_INVALID", "Invalid tool result"
                        ) from None
                    delivered = True
                    break
                if now().isoformat() >= state["reply_deadline_at"]:
                    raise RelayError(
                        504,
                        "OUTCOME_UNKNOWN" if state["delivery_attempt"] else "NOT_STARTED",
                        "The tool wait ended; use the same execution ID for reconciliation",
                    )
                await asyncio.sleep(settings.poll_seconds)
        except RelayError as exc:
            result = BusinessResult(
                ok=False,
                request_id=request_id,
                data=None,
                error=ErrorBody(code=exc.code, message=exc.message),
            )
        except ValidationError:
            result = BusinessResult(
                ok=False,
                request_id=request_id,
                data=None,
                error=ErrorBody(
                    code="TOOL_INPUT_INVALID", message="Tool arguments do not match the schema"
                ),
            )
        finally:
            if enqueued:
                # A cancelled caller does not cancel already committed phone work.
                with anyio.CancelScope(shield=True):
                    await run(service.finish_wait, grant_id, call.execution_id, delivered)
        return CallToolResult(
            content=[
                TextContent(
                    type="text", text=json.dumps(result.model_dump(mode="json"), ensure_ascii=False)
                )
            ],
            structured_content=result.model_dump(mode="json"),
            is_error=not result.ok,
        )

    server = Server(
        "AgentFridge relay",
        version="0.1.0",
        on_list_tools=list_tools,
        on_call_tool=call_tool,
        get_tool_input_schema=lambda name: (
            TRANSPORT_INPUTS[name].model_json_schema() if name in TRANSPORT_INPUTS else None
        ),
    )
    return server.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=json_response,
        max_request_body_size=settings.max_request_bytes,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[f"{host}:*" for host in settings.allowed_hosts] + settings.allowed_hosts,
            allowed_origins=settings.allowed_origins,
        ),
    )
