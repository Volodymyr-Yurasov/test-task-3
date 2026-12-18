from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.v1.orders import OrderId, SupportOrManager
from app.auth import RequestContext, get_request_context
from app.db import get_db
from app.schemas.payments import PayRequest, PayResult
from app.services import payments as service

router = APIRouter(tags=["payments"])


@router.post(
    "/orders/{order_id}/pay",
    response_model=PayResult,
    status_code=201,
    dependencies=[SupportOrManager],
    responses={402: {"description": "payment_declined"}, 409: {"description": "order_not_payable"}},
)
def pay_order(
    order_id: OrderId,
    db: Annotated[Session, Depends(get_db)],
    ctx: Annotated[RequestContext, Depends(get_request_context)],
    body: PayRequest | None = None,
):
    """Pay a pending order with the mock gateway (support, manager). Charges the order total.

    `{"simulate": "decline"}` records a failed payment and returns 402 `payment_declined`;
    the order stays pending and can be paid again.
    """
    decline = body is not None and body.simulate == "decline"
    payment = service.pay_order(db, ctx, order_id, decline)
    return {"payment": payment, "order_status": "paid"}
