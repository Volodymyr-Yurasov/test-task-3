"""Test-only routes mounted on the app by the `probe_app` fixture (never in production code)."""

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.auth import RequestContext, get_request_context, require_role
from app.models import User
from app.models.enums import UserRole

router = APIRouter(prefix="/_probe")

ManagerOnly = Annotated[User, Depends(require_role(UserRole.MANAGER))]
ManagerOrSupport = Annotated[User, Depends(require_role(UserRole.MANAGER, UserRole.SUPPORT))]


@router.get("/manager")
def manager_only(user: ManagerOnly):
    return {"id": user.id}


@router.get("/manager-support")
def manager_or_support(user: ManagerOrSupport):
    return {"id": user.id}


@router.get("/context")
def context(ctx: Annotated[RequestContext, Depends(get_request_context)]):
    return {
        "user_id": ctx.user.id,
        "source": str(ctx.source),
        "request_id": ctx.request_id,
        "token_id": ctx.token_id,
    }


@router.get("/boom")
def boom():
    raise RuntimeError("secret internal detail xyz")


class Body(BaseModel):
    qty: int


@router.post("/validate")
def validate(body: Body, limit: int = 1):
    return {"ok": True}
