"""DB-level constraints: each case must be rejected by PostgreSQL with the expected constraint."""

from collections.abc import Callable

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import OrderItem, PromoCode, Refund, RefundItem
from app.models.enums import (
    PaymentStatus,
    PromoKind,
    RefundStatus,
    RequestSource,
    ReservationStatus,
)
from tests import factories as f


def assert_violates(
    session: Session, constraint: str | set[str], action: Callable[[], object]
) -> None:
    """Run `action` + flush and assert PostgreSQL rejected it via `constraint`.

    A set is accepted where the bad value necessarily breaks more than one CHECK and
    PostgreSQL reports whichever it evaluates first.
    """
    expected = {constraint} if isinstance(constraint, str) else constraint
    with pytest.raises(IntegrityError) as exc_info:
        action()
        session.flush()
    assert exc_info.value.orig.diag.constraint_name in expected
    session.rollback()


def _update(session: Session, obj, **values) -> Callable[[], object]:
    def action():
        for key, value in values.items():
            setattr(obj, key, value)

    return action


# --- money ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "field", ["subtotal_cents", "discount_cents", "shipping_cents", "tax_cents"]
)
def test_order_money_cannot_be_negative(db_session: Session, field: str):
    # total_cents >= 0 is also enforced but cannot be violated on its own: with
    # total = subtotal - discount + shipping + tax and discount <= subtotal it is implied.
    order = f.make_order(db_session)
    parts = {
        "subtotal_cents": order.subtotal_cents,
        "discount_cents": 0,
        "shipping_cents": order.shipping_cents,
        "tax_cents": order.tax_cents,
        field: -1,
    }
    total = (
        parts["subtotal_cents"]
        - parts["discount_cents"]
        + parts["shipping_cents"]
        + parts["tax_cents"]
    )
    expected = {f"ck_orders_{field}_non_negative"}
    if field == "subtotal_cents":
        # subtotal >= discount >= 0, so a negative subtotal also breaks this one.
        expected.add("ck_orders_discount_within_subtotal")
    if field == "tax_cents":
        expected.add("ck_orders_shipping_tax_within_tax")  # shipping_tax >= 0 > tax
    assert_violates(db_session, expected, _update(db_session, order, total_cents=total, **parts))


@pytest.mark.parametrize(
    ("factory", "field", "value", "constraint"),
    [
        ("product", "unit_price_cents", -1, "ck_products_unit_price_cents_non_negative"),
        ("product", "stock", -1, "ck_products_stock_non_negative"),
        ("promo", "min_order_cents", -1, "ck_promo_codes_min_order_cents_non_negative"),
        ("promo", "used_count", -1, "ck_promo_codes_used_count_non_negative"),
        ("payment", "amount_cents", 0, "ck_payments_amount_cents_positive"),
        ("refund", "amount_cents", 0, "ck_refunds_amount_cents_positive"),
    ],
)
def test_money_and_counters_bounds(db_session: Session, factory, field, value, constraint):
    obj = {
        "product": f.make_product,
        "promo": f.make_promo_code,
        "payment": f.make_payment,
        "refund": f.make_refund,
    }[factory](db_session)
    assert_violates(db_session, constraint, _update(db_session, obj, **{field: value}))


def test_order_item_unit_price_cannot_be_negative(db_session: Session):
    item = f.make_order(db_session).items[0]
    line_total = -item.quantity
    assert_violates(
        db_session,
        # 0 <= discount <= line_total is impossible for a negative line total.
        {"ck_order_items_unit_price_cents_non_negative", "ck_order_items_discount_within_line"},
        _update(
            db_session,
            item,
            unit_price_cents=-1,
            line_total_cents=line_total,
            total_cents=line_total - item.discount_cents + item.tax_cents,
        ),
    )


def test_refund_item_amount_cannot_be_negative(db_session: Session):
    refund = f.make_refund(db_session)
    item = f.make_order(db_session).items[0]
    assert_violates(
        db_session,
        "ck_refund_items_amount_cents_non_negative",
        lambda: db_session.add(
            RefundItem(refund=refund, order_item=item, quantity=1, amount_cents=-1)
        ),
    )


def test_order_total_must_match_parts(db_session: Session):
    order = f.make_order(db_session)
    assert_violates(
        db_session,
        "ck_orders_total_consistent",
        _update(db_session, order, total_cents=order.total_cents + 1),
    )


def test_order_discount_cannot_exceed_subtotal(db_session: Session):
    order = f.make_order(db_session)
    discount = order.subtotal_cents + 1
    total = order.subtotal_cents - discount + order.shipping_cents + order.tax_cents
    assert_violates(
        db_session,
        "ck_orders_discount_within_subtotal",
        _update(db_session, order, discount_cents=discount, total_cents=total),
    )


def test_line_total_must_match_price_times_quantity(db_session: Session):
    item = f.make_order(db_session).items[0]
    assert_violates(
        db_session,
        "ck_order_items_line_total_consistent",
        # total moves with it, so only the line-total identity is broken
        _update(
            db_session,
            item,
            line_total_cents=item.line_total_cents + 1,
            total_cents=item.total_cents + 1,
        ),
    )


# --- quantities -----------------------------------------------------------------------


def test_order_item_quantity_must_be_positive(db_session: Session):
    order = f.make_order(db_session)
    product = order.items[0].product
    assert_violates(
        db_session,
        "ck_order_items_quantity_positive",
        lambda: db_session.add(
            OrderItem(
                order=order,
                product=product,
                sku=product.sku,
                name=product.name,
                unit_price_cents=product.unit_price_cents,
                quantity=0,
                line_total_cents=0,
                discount_cents=0,
                tax_cents=0,
                total_cents=0,
            )
        ),
    )


def test_reservation_quantity_must_be_positive(db_session: Session):
    assert_violates(
        db_session,
        "ck_reservations_quantity_positive",
        lambda: f.make_reservation(db_session, quantity=0),
    )


def test_refund_item_quantity_must_be_positive(db_session: Session):
    item = f.make_order(db_session).items[0]
    assert_violates(
        db_session,
        "ck_refund_items_quantity_positive",
        lambda: f.make_refund(db_session, items=[(item, 0)], amount_cents=1),
    )


# --- users ----------------------------------------------------------------------------


def test_duplicate_user_email_rejected(db_session: Session):
    f.make_user(db_session, email="dup@example.com")
    assert_violates(
        db_session, "uq_users_email", lambda: f.make_user(db_session, email="dup@example.com")
    )


def test_user_email_must_be_lower_case(db_session: Session):
    assert_violates(
        db_session,
        "ck_users_email_lowercase",
        lambda: f.make_user(db_session, email="Upper@Example.com"),
    )


# --- promo codes ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "values",
    [
        {"kind": PromoKind.PERCENT, "percent_bp": 1000, "amount_cents": 500},
        {"kind": PromoKind.PERCENT, "percent_bp": 0},
        {"kind": PromoKind.PERCENT, "percent_bp": 10001},
        {"kind": PromoKind.PERCENT, "percent_bp": None},
        {"kind": PromoKind.FIXED, "amount_cents": 500, "percent_bp": 1000},
        {"kind": PromoKind.FIXED, "amount_cents": 0},
        {"kind": PromoKind.FIXED, "amount_cents": None},
    ],
    ids=[
        "percent_with_amount",
        "percent_bp_0",
        "percent_bp_over_10000",
        "percent_without_bp",
        "fixed_with_percent",
        "fixed_amount_0",
        "fixed_without_amount",
    ],
)
def test_promo_kind_fields(db_session: Session, values: dict):
    user = f.make_user(db_session)

    def action():
        db_session.add(PromoCode(code="BADCODE", created_by=user, **values))

    assert_violates(db_session, "ck_promo_codes_kind_fields", action)


@pytest.mark.parametrize("bp", [1, 10000])
def test_promo_percent_bounds_are_inclusive(db_session: Session, bp: int):
    f.make_promo_code(db_session, kind=PromoKind.PERCENT, percent_bp=bp)


def test_promo_used_count_cannot_exceed_max_uses(db_session: Session):
    promo = f.make_promo_code(db_session, max_uses=3)
    assert_violates(
        db_session,
        "ck_promo_codes_used_count_within_max_uses",
        _update(db_session, promo, used_count=4),
    )


def test_promo_code_must_be_upper_case(db_session: Session):
    assert_violates(
        db_session,
        # lower case also breaks the format CHECK (0006); PostgreSQL reports either first
        {"ck_promo_codes_code_uppercase", "ck_promo_codes_code_format"},
        lambda: f.make_promo_code(db_session, code="summer10"),
    )


def test_promo_valid_to_after_valid_from(db_session: Session):
    promo = f.make_promo_code(db_session)
    assert_violates(
        db_session,
        "ck_promo_codes_valid_range",
        _update(db_session, promo, valid_to=promo.valid_from),
    )


# --- enum-like columns ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("factory", "field", "constraint"),
    [
        ("user", "role", "ck_users_role_valid"),
        ("promo", "kind", "ck_promo_codes_kind_valid"),
        ("order", "status", "ck_orders_status_valid"),
        ("payment", "status", "ck_payments_status_valid"),
        ("refund", "status", "ck_refunds_status_valid"),
        ("refund", "source", "ck_refunds_source_valid"),
        ("reservation", "status", "ck_reservations_status_valid"),
        ("audit", "source", "ck_audit_log_source_valid"),
        ("email", "kind", "ck_email_outbox_kind_valid"),
    ],
)
def test_invalid_enum_value_rejected(db_session: Session, factory, field, constraint):
    obj = {
        "user": f.make_user,
        "promo": f.make_promo_code,
        "order": f.make_order,
        "payment": f.make_payment,
        "refund": f.make_refund,
        "reservation": f.make_reservation,
        "audit": f.make_audit_log,
        "email": f.make_email_outbox,
    }[factory](db_session)
    expected = {constraint}
    if constraint == "ck_promo_codes_kind_valid":
        expected.add("ck_promo_codes_kind_fields")  # an unknown kind matches neither branch
    assert_violates(db_session, expected, _update(db_session, obj, **{field: "bogus"}))


def test_promo_kind_has_its_own_enum_check(engine):
    checks = {c["name"]: c["sqltext"] for c in inspect(engine).get_check_constraints("promo_codes")}
    assert "'percent'" in checks["ck_promo_codes_kind_valid"]
    assert "'fixed'" in checks["ck_promo_codes_kind_valid"]


# --- currency -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("factory", "constraint"),
    [
        ("order", "ck_orders_currency_eur"),
        ("payment", "ck_payments_currency_eur"),
        ("refund", "ck_refunds_currency_eur"),
    ],
)
def test_currency_must_be_eur(db_session: Session, factory, constraint):
    obj = {"order": f.make_order, "payment": f.make_payment, "refund": f.make_refund}[factory](
        db_session
    )
    assert_violates(db_session, constraint, _update(db_session, obj, currency="USD"))


def test_currency_defaults_to_eur(db_session: Session):
    payment = f.make_payment(db_session)
    refund = f.make_refund(db_session, payment=payment)
    db_session.refresh(payment.order)
    assert (payment.order.currency, payment.currency, refund.currency) == ("EUR",) * 3


# --- refunds --------------------------------------------------------------------------


@pytest.mark.parametrize("reason", ["", "   ", "\n\t", " \r\n "])
def test_refund_reason_cannot_be_blank(db_session: Session, reason: str):
    assert_violates(
        db_session, "ck_refunds_reason_not_blank", lambda: f.make_refund(db_session, reason=reason)
    )


def test_duplicate_idempotency_key_rejected_for_same_user(db_session: Session):
    user = f.make_user(db_session)
    f.make_refund(db_session, created_by=user, idempotency_key="key-1")
    assert_violates(
        db_session,
        "uq_refunds_created_by_user_id_idempotency_key",
        lambda: f.make_refund(db_session, created_by=user, idempotency_key="key-1"),
    )


def test_same_idempotency_key_allowed_for_different_users(db_session: Session):
    f.make_refund(db_session, created_by=f.make_user(db_session), idempotency_key="key-1")
    f.make_refund(db_session, created_by=f.make_user(db_session), idempotency_key="key-1")


def test_idempotency_key_requires_request_fingerprint(db_session: Session):
    assert_violates(
        db_session,
        "ck_refunds_fingerprint_with_key",
        lambda: f.make_refund(db_session, idempotency_key="key-2", request_fingerprint=None),
    )


def test_refund_payment_must_belong_to_the_same_order(db_session: Session):
    payment = f.make_payment(db_session)
    other_order = f.make_order(db_session)
    user = f.make_user(db_session)
    assert_violates(
        db_session,
        "fk_refunds_payment_id_payments",
        lambda: db_session.add(
            Refund(
                order_id=other_order.id,
                payment_id=payment.id,
                amount_cents=100,
                reason="wrong order",
                status=RefundStatus.SUCCEEDED,
                source=RequestSource.API,
                created_by_user_id=user.id,
            )
        ),
    )


def test_null_idempotency_keys_do_not_collide(db_session: Session):
    f.make_refund(db_session)
    f.make_refund(db_session)


def test_duplicate_refund_item_rejected(db_session: Session):
    refund = f.make_refund(db_session)
    item = f.make_order(db_session).items[0]
    db_session.add(RefundItem(refund=refund, order_item=item, quantity=1, amount_cents=1))
    db_session.flush()
    assert_violates(
        db_session,
        "uq_refund_items_refund_id_order_item_id",
        lambda: db_session.add(
            RefundItem(refund=refund, order_item=item, quantity=1, amount_cents=1)
        ),
    )


# --- other unique keys ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("factory", "field", "constraint"),
    [
        ("product", "sku", "uq_products_sku"),
        ("promo", "code", "uq_promo_codes_code"),
        ("order", "number", "uq_orders_number"),
        ("payment", "provider_ref", "uq_payments_provider_ref"),
        ("token", "token_hash", "uq_api_tokens_token_hash"),
    ],
)
def test_unique_keys(db_session: Session, factory, field, constraint):
    make = {
        "product": f.make_product,
        "promo": f.make_promo_code,
        "order": f.make_order,
        "payment": f.make_payment,
        "token": f.make_api_token,
    }[factory]
    first = make(db_session)
    second = make(db_session)
    assert_violates(
        db_session, constraint, _update(db_session, second, **{field: getattr(first, field)})
    )


# --- foreign keys ---------------------------------------------------------------------


def test_order_with_items_cannot_be_deleted(db_session: Session):
    order = f.make_order(db_session)
    assert_violates(
        db_session,
        "fk_order_items_order_id_orders",
        lambda: db_session.execute(text("DELETE FROM orders WHERE id = :id"), {"id": order.id}),
    )


def test_paid_order_cannot_be_deleted(db_session: Session):
    payment = f.make_payment(db_session)
    db_session.execute(
        text("DELETE FROM order_items WHERE order_id = :id"), {"id": payment.order_id}
    )
    assert_violates(
        db_session,
        "fk_payments_order_id_orders",
        lambda: db_session.execute(
            text("DELETE FROM orders WHERE id = :id"), {"id": payment.order_id}
        ),
    )


# --- order line allocation --------------------------------------------------------------


def test_order_item_discount_cannot_exceed_line_total(db_session: Session):
    item = f.make_order(db_session).items[0]
    discount = item.line_total_cents + 1
    assert_violates(
        db_session,
        "ck_order_items_discount_within_line",
        _update(
            db_session,
            item,
            discount_cents=discount,
            total_cents=item.line_total_cents - discount + item.tax_cents,
        ),
    )


@pytest.mark.parametrize("field", ["discount_cents", "tax_cents"])
def test_order_item_allocations_cannot_be_negative(db_session: Session, field: str):
    item = f.make_order(db_session).items[0]
    values = {"discount_cents": item.discount_cents, "tax_cents": item.tax_cents, field: -1}
    values["total_cents"] = item.line_total_cents - values["discount_cents"] + values["tax_cents"]
    assert_violates(
        db_session, f"ck_order_items_{field}_non_negative", _update(db_session, item, **values)
    )


def test_order_item_total_must_match_parts(db_session: Session):
    item = f.make_order(db_session).items[0]
    assert_violates(
        db_session,
        "ck_order_items_total_consistent",
        _update(db_session, item, total_cents=item.total_cents + 1),
    )


def test_order_shipping_tax_cannot_be_negative(db_session: Session):
    order = f.make_order(db_session)
    assert_violates(
        db_session,
        "ck_orders_shipping_tax_cents_non_negative",
        _update(db_session, order, shipping_tax_cents=-1),
    )


def test_order_shipping_tax_cannot_exceed_tax(db_session: Session):
    order = f.make_order(db_session)
    assert_violates(
        db_session,
        "ck_orders_shipping_tax_within_tax",
        _update(db_session, order, shipping_tax_cents=order.tax_cents + 1),
    )


# --- customer email, tokens, promo limits ---------------------------------------------


def test_order_customer_email_must_be_lower_case(db_session: Session):
    assert_violates(
        db_session,
        "ck_orders_customer_email_lowercase",
        lambda: f.make_order(db_session, customer_email="Jane@Example.com"),
    )


@pytest.mark.parametrize(
    "token_hash",
    ["A" * 64, "g" * 64, "a" * 63, "a" * 63 + " "],
    ids=["upper_hex", "non_hex", "too_short", "trailing_space"],
)
def test_token_hash_must_be_lower_hex_sha256(db_session: Session, token_hash: str):
    token = f.make_api_token(db_session)
    assert_violates(
        db_session,
        "ck_api_tokens_token_hash_sha256_hex",
        _update(db_session, token, token_hash=token_hash),
    )


def test_promo_max_uses_must_be_positive(db_session: Session):
    assert_violates(
        db_session,
        "ck_promo_codes_max_uses_positive",
        lambda: f.make_promo_code(db_session, max_uses=0),
    )


# --- payments -------------------------------------------------------------------------


def test_only_one_succeeded_payment_per_order(db_session: Session):
    payment = f.make_payment(db_session)
    assert_violates(
        db_session,
        "uq_payments_order_id_succeeded",
        lambda: f.make_payment(db_session, order=payment.order),
    )


def test_failed_then_succeeded_payment_allowed(db_session: Session):
    order = f.make_order(db_session)
    f.make_payment(db_session, order=order, status=PaymentStatus.FAILED)
    f.make_payment(db_session, order=order, status=PaymentStatus.FAILED)
    f.make_payment(db_session, order=order, status=PaymentStatus.SUCCEEDED)


# --- reservations ---------------------------------------------------------------------


def test_converted_reservation_needs_an_order(db_session: Session):
    assert_violates(
        db_session,
        "ck_reservations_converted_has_order",
        lambda: f.make_reservation(db_session, status=ReservationStatus.CONVERTED),
    )


def test_converted_reservation_with_order_allowed(db_session: Session):
    f.make_reservation(
        db_session, status=ReservationStatus.CONVERTED, order=f.make_order(db_session)
    )


@pytest.mark.parametrize(
    "fingerprint", ["A" * 64, "z" * 64, "a" * 63], ids=["upper_hex", "non_hex", "too_short"]
)
def test_request_fingerprint_must_be_lower_hex_sha256(db_session: Session, fingerprint: str):
    refund = f.make_refund(db_session, idempotency_key="key-fp")
    assert_violates(
        db_session,
        "ck_refunds_request_fingerprint_sha256_hex",
        _update(db_session, refund, request_fingerprint=fingerprint),
    )


def test_factory_request_fingerprint_accepted(db_session: Session):
    refund = f.make_refund(db_session, idempotency_key="key-ok")
    assert len(refund.request_fingerprint) == 64


def test_no_shipping_tax_without_shipping(db_session: Session):
    product = f.make_product(db_session, unit_price_cents=6000)
    order = f.make_order(db_session, items=[(product, 1)])
    assert order.shipping_cents == 0
    assert_violates(
        db_session,
        "ck_orders_shipping_tax_requires_shipping",
        _update(db_session, order, shipping_tax_cents=1),
    )
