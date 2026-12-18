"""One error shape everywhere: {"error": {"code", "message", "hint", "details"}}.

`hint` and `details` are always present (null when not applicable).
"""

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger("deskapi")

REQUEST_ID_HEADER = "X-Request-ID"


class APIError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        hint: str | None = None,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.hint = hint
        self.details = details
        self.headers = headers


def error_response(
    status_code: int,
    code: str,
    message: str,
    hint: str | None = None,
    details: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    request_id: str | None = None,
) -> JSONResponse:
    headers = dict(headers or {})
    if request_id:
        headers[REQUEST_ID_HEADER] = request_id
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message, "hint": hint, "details": details}},
        headers=headers,
    )


def _rid(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


_HTTP_CODES = {
    404: ("not_found", "The requested resource was not found."),
    405: ("method_not_allowed", "This method is not allowed for this resource."),
}


async def _api_error(request: Request, exc: APIError) -> JSONResponse:
    return error_response(
        exc.status_code, exc.code, exc.message, exc.hint, exc.details, exc.headers, _rid(request)
    )


async def _http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    code, message = _HTTP_CODES.get(exc.status_code, ("http_error", str(exc.detail)))
    headers = dict(exc.headers or {})
    return error_response(exc.status_code, code, message, headers=headers, request_id=_rid(request))


async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    errors = [
        {"field": ".".join(str(p) for p in e["loc"]), "problem": e["msg"]} for e in exc.errors()
    ]
    return error_response(
        422,
        "validation_error",
        "The request is invalid.",
        hint="Fix the listed fields and retry.",
        details={"errors": errors},
        request_id=_rid(request),
    )


LOCK_NOT_AVAILABLE = "55P03"


async def _db_operational(request: Request, exc: OperationalError) -> JSONResponse:
    if getattr(exc.orig, "sqlstate", None) == LOCK_NOT_AVAILABLE:
        logger.info(
            "lock_timeout request_id=%s %s %s", _rid(request), request.method, request.url.path
        )
        return error_response(
            503,
            "lock_timeout",
            "The resource is locked by another request and did not become free in time.",
            hint="The order is busy; retry shortly.",
            headers={"Retry-After": "1"},
            request_id=_rid(request),
        )
    return await _unhandled(request, exc)


async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
    rid = _rid(request)
    logger.error(
        "unhandled exception request_id=%s %s %s",
        rid,
        request.method,
        request.url.path,
        exc_info=exc,
    )
    return error_response(
        500,
        "internal_error",
        "An internal error occurred.",
        hint="Retry later; quote the request_id if it persists.",
        details={"request_id": rid},
        request_id=rid,
    )


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(APIError, _api_error)  # type: ignore[arg-type]
    app.add_exception_handler(StarletteHTTPException, _http_error)  # type: ignore[arg-type]
    app.add_exception_handler(RequestValidationError, _validation_error)  # type: ignore[arg-type]
    app.add_exception_handler(OperationalError, _db_operational)  # type: ignore[arg-type]
    app.add_exception_handler(Exception, _unhandled)
