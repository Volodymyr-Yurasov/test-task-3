from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    ApiToken,
    AuditLog,
    EmailOutbox,
    Order,
    Payment,
    Product,
    PromoCode,
    Refund,
    RefundItem,
    Reservation,
    User,
)
from app.models.enums import OrderStatus, PaymentStatus, PromoKind, RefundStatus, UserRole
from tests import factories as f


def test_every_factory_persists_a_valid_row(db_session: Session):
    user = f.make_user(db_session, role=UserRole.MANAGER)
    token = f.make_api_token(db_session, user=user)
    product = f.make_product(db_session)
    percent = f.make_promo_code(db_session, created_by=user, kind=PromoKind.PERCENT)
    fixed = f.make_promo_code(db_session, created_by=user, kind=PromoKind.FIXED)
    order = f.make_order(db_session, items=[(product, 2)], promo_code=percent)
    payment = f.make_payment(db_session, order=order)
    refund = f.make_refund(
        db_session, payment=payment, created_by=user, items=[(order.items[0], 1)]
    )
    reservation = f.make_reservation(db_session, product=product, created_by=user)
    audit = f.make_audit_log(db_session, actor=user, entity_id=order.id)
    email = f.make_email_outbox(db_session, order=order)
    db_session.commit()
    db_session.expire_all()

    for model, row in [
        (User, user),
        (ApiToken, token),
        (Product, product),
        (PromoCode, percent),
        (PromoCode, fixed),
        (Order, order),
        (Payment, payment),
        (Refund, refund),
        (Reservation, reservation),
        (AuditLog, audit),
        (EmailOutbox, email),
    ]:
        assert db_session.get(model, row.id) is not None, model

    assert db_session.scalars(select(RefundItem).where(RefundItem.refund_id == refund.id)).one()
    assert order.status == OrderStatus.PAID  # make_payment(succeeded) marks it paid
    assert order.total_cents == (
        order.subtotal_cents - order.discount_cents + order.shipping_cents + order.tax_cents
    )
    assert order.subtotal_cents == sum(i.line_total_cents for i in order.items)
    assert order.discount_cents > 0
    assert payment.amount_cents == order.total_cents
    assert refund.order_id == order.id
    assert user.created_at is not None and user.is_active is True
    assert audit.payload == {}


def test_factories_generate_unique_values(db_session: Session):
    a, b = f.make_user(db_session), f.make_user(db_session)
    assert a.email != b.email
    o1, o2 = f.make_order(db_session), f.make_order(db_session)
    assert o1.number != o2.number


def test_order_lines_add_up_to_order_totals(db_session: Session):
    """Cross-row invariant (not expressible as a CHECK) that factory orders must satisfy."""
    p1 = f.make_product(db_session, unit_price_cents=1999)
    p2 = f.make_product(db_session, unit_price_cents=333)
    p3 = f.make_product(db_session, unit_price_cents=1)
    promo = f.make_promo_code(db_session, kind=PromoKind.PERCENT, percent_bp=1250)
    order = f.make_order(db_session, items=[(p1, 1), (p2, 3), (p3, 7)], promo_code=promo)
    items = order.items
    assert sum(i.total_cents for i in items) + order.shipping_cents + order.shipping_tax_cents == (
        order.total_cents
    )
    assert sum(i.discount_cents for i in items) == order.discount_cents
    assert sum(i.tax_cents for i in items) + order.shipping_tax_cents == order.tax_cents


def test_order_pricing_example_with_percent_promo(db_session: Session):
    p1 = f.make_product(db_session, unit_price_cents=1999)
    p2 = f.make_product(db_session, unit_price_cents=999)
    promo = f.make_promo_code(db_session, kind=PromoKind.PERCENT, percent_bp=1000)
    order = f.make_order(db_session, items=[(p1, 2), (p2, 1)], promo_code=promo)
    # subtotal 4997; 10% = 499.7 -> 500; discounted 4497 < 5000 -> shipping 490;
    # VAT 20% of 4987 = 997.4 -> 997; total 4497 + 490 + 997 = 5984
    assert (order.subtotal_cents, order.discount_cents) == (4997, 500)
    assert (order.shipping_cents, order.tax_cents, order.total_cents) == (490, 997, 5984)
    # shipping VAT share: 997 * 490 / 4987 = 97.96 -> 98 (largest remainder)
    assert order.shipping_tax_cents == 98
    # discount 500 over lines 3998/999: 400.04 / 99.96 -> 400 / 100
    assert [i.discount_cents for i in order.items] == [400, 100]


def test_order_pricing_half_up_rounding(db_session: Session):
    product = f.make_product(db_session, unit_price_cents=1005)
    promo = f.make_promo_code(db_session, kind=PromoKind.PERCENT, percent_bp=1000)
    order = f.make_order(db_session, items=[(product, 1)], promo_code=promo)
    assert order.discount_cents == 101  # 100.5 -> 101 (half-up, not banker's 100)


def test_order_free_shipping_from_50_eur_after_discount(db_session: Session):
    product = f.make_product(db_session, unit_price_cents=5000)
    order = f.make_order(db_session, items=[(product, 1)])
    assert (order.shipping_cents, order.shipping_tax_cents) == (0, 0)
    assert (order.tax_cents, order.total_cents) == (1000, 6000)
    promo = f.make_promo_code(db_session, kind=PromoKind.FIXED, amount_cents=1)
    discounted = f.make_order(db_session, items=[(product, 1)], promo_code=promo)
    assert discounted.shipping_cents == 490  # 4999 < 5000


def test_fixed_promo_is_capped_at_subtotal(db_session: Session):
    product = f.make_product(db_session, unit_price_cents=300)
    promo = f.make_promo_code(db_session, kind=PromoKind.FIXED, amount_cents=1000)
    order = f.make_order(db_session, items=[(product, 1)], promo_code=promo)
    assert order.discount_cents == 300
    assert order.total_cents == 490 + 98


def test_succeeded_payment_marks_order_paid(db_session: Session):
    payment = f.make_payment(db_session)
    assert payment.order.status == OrderStatus.PAID
    assert payment.order.paid_at is not None
    failed = f.make_payment(db_session, status=PaymentStatus.FAILED)
    assert failed.order.status == OrderStatus.PENDING
    assert failed.order.paid_at is None


def test_make_refund_items_use_the_service_share_formula(db_session: Session):
    """Factory refunds split a line exactly like the service: the last unit takes the rest."""
    product = f.make_product(db_session, unit_price_cents=1000)
    order = f.make_paid_order(db_session, items=[(product, 3)])
    line = order.items[0]
    assert order.status == OrderStatus.PAID
    assert order.payments[0].amount_cents == order.total_cents
    r1 = f.make_refund(db_session, payment=order.payments[0], items=[(line, 1)])
    r2 = f.make_refund(db_session, payment=order.payments[0], items=[(line, 1)])
    r3 = f.make_refund(db_session, payment=order.payments[0], items=[(line, 1)])
    shares = [r.items[0].amount_cents for r in (r1, r2, r3)]
    assert sum(shares) == line.total_cents
    assert shares[-1] == line.total_cents - 2 * (line.total_cents // 3)


def test_make_refund_ignores_failed_refunds_when_splitting(db_session: Session):
    product = f.make_product(db_session, unit_price_cents=1000)
    order = f.make_paid_order(db_session, items=[(product, 3)])
    line = order.items[0]
    f.make_refund(
        db_session, payment=order.payments[0], items=[(line, 2)], status=RefundStatus.FAILED
    )
    r = f.make_refund(db_session, payment=order.payments[0], items=[(line, 3)])
    assert r.items[0].amount_cents == line.total_cents


def test_make_refund_adds_shipping_to_amount(db_session: Session):
    order = f.make_paid_order(db_session)
    line = order.items[0]
    shipping = order.shipping_cents + order.shipping_tax_cents
    r = f.make_refund(
        db_session, payment=order.payments[0], items=[(line, 1)], shipping_refund_cents=shipping
    )
    assert r.amount_cents == order.total_cents
