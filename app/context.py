"""Per-request context: X-Request-ID and X-DeskAPI-Client handling (pure ASGI middleware)."""

import re
import uuid

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.errors import REQUEST_ID_HEADER, error_response
from app.logging import request_id_var
from app.models.enums import RequestSource

CLIENT_HEADER = "X-DeskAPI-Client"
_REQUEST_ID_RE = re.compile(r"[A-Za-z0-9._-]{1,128}")


def resolve_request_id(value: str | None) -> str:
    if value is not None and _REQUEST_ID_RE.fullmatch(value):
        return value
    return str(uuid.uuid4())


def parse_source(value: str | None) -> RequestSource | None:
    if value is None:
        return RequestSource.API
    try:
        return RequestSource(value.lower())
    except ValueError:
        return None


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        request_id = resolve_request_id(headers.get(REQUEST_ID_HEADER))
        # Set the id first so even a failure while parsing the rest still reports it.
        scope.setdefault("state", {})
        scope["state"]["request_id"] = request_id
        source = parse_source(headers.get(CLIENT_HEADER))
        scope["state"]["source"] = source

        if source is None:
            resp = error_response(
                400,
                "invalid_client_header",
                f"Invalid {CLIENT_HEADER} header value.",
                hint="Use 'api' or 'mcp', or omit the header.",
                request_id=request_id,
            )
            await resp(scope, receive, send)
            return

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        token = request_id_var.set(request_id)
        try:
            await self.app(scope, receive, send_with_id)
        finally:
            request_id_var.reset(token)
