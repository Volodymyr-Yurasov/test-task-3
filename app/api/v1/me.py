from fastapi import APIRouter

from app.auth import CurrentUser
from app.schemas.me import MeOut

router = APIRouter(tags=["me"])


@router.get("/me", response_model=MeOut)
def read_me(user: CurrentUser):
    """The authenticated user. Any role."""
    return user
