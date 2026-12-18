import logging
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.v1 import (
    me,
    orders,
    payments,
    policies,
    products,
    promo_codes,
    refunds,
    reports,
    reservations,
)
from app.auth import current_user
from app.context import RequestContextMiddleware
from app.db import get_db
from app.errors import install_error_handlers
from app.logging import configure_logging

logger = logging.getLogger("deskapi")

api_v1 = APIRouter()
api_v1.include_router(me.router)
api_v1.include_router(products.router)
api_v1.include_router(orders.router)
api_v1.include_router(payments.router)
api_v1.include_router(refunds.router)
api_v1.include_router(promo_codes.router)
api_v1.include_router(reservations.router)
api_v1.include_router(reports.router)
api_v1.include_router(policies.router)


def create_app() -> FastAPI:
    configure_logging()
    app = FastAPI(title="DeskAPI", version="0.1.0")
    install_error_handlers(app)
    app.add_middleware(RequestContextMiddleware)

    @app.get("/health", tags=["system"])
    def health(db: Annotated[Session, Depends(get_db)]):
        try:
            db.execute(text("SELECT 1"))
        except SQLAlchemyError:
            logger.warning("health check: database unavailable", exc_info=True)
            return JSONResponse(
                status_code=503, content={"status": "degraded", "db": "unavailable"}
            )
        return {"status": "ok", "db": "ok"}

    # Auth is applied to the whole /api/v1 tree, so it is always the first DB-touching dependency.
    app.include_router(api_v1, prefix="/api/v1", dependencies=[Depends(current_user)])
    return app


app = create_app()
