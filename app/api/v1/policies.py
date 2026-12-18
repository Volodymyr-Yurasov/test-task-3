from typing import Annotated

from fastapi import APIRouter, Path
from pydantic import BaseModel

from app.auth import CurrentUser
from app.services.policies import load_policy

router = APIRouter(tags=["policies"])


class PolicyOut(BaseModel):
    name: str
    version: str
    updated: str
    content_type: str
    content: str


@router.get("/policies/{name}", response_model=PolicyOut)
def get_policy(name: Annotated[str, Path(max_length=32)], _user: CurrentUser):
    """A policy document (markdown), e.g. `refunds`. Any role."""
    return load_policy(name)
