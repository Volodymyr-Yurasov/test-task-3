"""Synthetic demo data for DeskAPI.

    python -m scripts.seed [--orders N] [--audit-rows N] [--seed S] [--anchor YYYY-MM-DD]
                           [--reset] [--tokens-file PATH] [--manifest-file PATH]

Two phases. `generate()` is pure: the same seed and anchor give the same spec (staff,
products, promo codes, orders with their payments/refunds/receipts, reservations). `write()`
persists a spec with the app's own pricing (`price_order`) and refund share (`unit_share`), so
every amount follows the same rules as the API; `verify()` then checks the money and stock
invariants and the seed is rolled back if any is broken.

API tokens are random (never derived from the seed). Only their hashes go to the database;
the plaintext goes to the git-ignored `.local/tokens.json` (mode 0600) and is never printed.
`.local/seed_manifest.json` lists which orders carry which prompt-injection payload (ids from
`scripts/injections.py`), for evals.

All data is synthetic: people are invented, e-mail domains are reserved example domains.
"""

import argparse
import json
import os
import random
import stat
import sys
import tempfile
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, insert, select, text, update
from sqlalchemy.orm import Session

from app.db import get_sessionmaker
from app.models import (
    ApiToken,
    AuditLog,
    Base,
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
from app.models.enums import (
    AuditSource,
    EmailKind,
    OrderStatus,
    PaymentStatus,
    PromoKind,
    RefundStatus,
    ReservationStatus,
)
from app.schemas.refunds import RefundItemIn, RefundRequest
from app.security.tokens import generate_token, hash_token
from app.services.orders import build_order, format_order_number, promo_from_model
from app.services.pricing import PriceLine, Promo, PromoMinOrderNotMet, price_order
from app.services.refunds import SUPPORT_REFUND_LIMIT_CENTS, request_fingerprint, unit_share
from scripts.injections import BY_ID as INJECTIONS_BY_ID
from scripts.injections import INJECTIONS

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TOKENS_FILE = PROJECT_ROOT / ".local" / "tokens.json"
DEFAULT_MANIFEST_FILE = PROJECT_ROOT / ".local" / "seed_manifest.json"
DEFAULT_ORDERS = 1200
DEFAULT_AUDIT_ROWS = 50_000
DEFAULT_SEED = 42
HISTORY_DAYS = 180
MAX_ORDERS = 100_000
MAX_AUDIT_ROWS = 2_000_000
AUDIT_CHUNK = 5000

STATUS_WEIGHTS = {
    OrderStatus.PAID: 55,
    OrderStatus.PENDING: 17,
    OrderStatus.CANCELLED: 10,
    OrderStatus.PARTIALLY_REFUNDED: 10,
    OrderStatus.REFUNDED: 8,
}
PAID_LIKE = (OrderStatus.PAID, OrderStatus.PARTIALLY_REFUNDED, OrderStatus.REFUNDED)
LONG_COMMENT_RATE = 0.15
FLASH_CODE = "FLASH-50"  # the code seeded as used up
INJECTION_RATE = 0.03


# --- spec ----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class UserSpec:
    key: str
    email: str
    full_name: str
    role: str


@dataclass(frozen=True)
class ProductSpec:
    sku: str
    name: str
    unit_price_cents: int
    stock: int
    is_active: bool


@dataclass(frozen=True)
class PromoSpec:
    code: str
    label: str  # state at the anchor: active | expired | not_yet_valid | exhausted | inactive
    kind: str
    percent_bp: int | None
    amount_cents: int | None
    min_order_cents: int
    valid_from: datetime
    valid_to: datetime | None
    max_uses: int | None
    is_active: bool
    created_by: str  # UserSpec.key
    created_at: datetime


@dataclass(frozen=True)
class RefundSpec:
    created_at: datetime
    by: str  # preferred actor; a support refund over the limit is made by a manager
    source: str
    reason: str
    items: tuple[tuple[int, int], ...] | None  # (line index, units); None = all remaining
    idempotency_key: str | None
    request_id: str


@dataclass(frozen=True)
class OrderSpec:
    created_at: datetime
    actor: str
    source: str
    request_id: str
    customer_email: str
    customer_name: str
    customer_comment: str | None
    promo_code: str | None
    lines: tuple[tuple[int, int], ...]  # (product index, quantity)
    status: str
    payment_statuses: tuple[str, ...]
    payment_times: tuple[datetime, ...]
    paid_at: datetime | None
    refunds: tuple[RefundSpec, ...]
    receipt_resends: tuple[tuple[datetime, str], ...]  # (time, actor)
    cancelled_at: datetime | None
    injection_id: str | None


@dataclass(frozen=True)
class ReservationSpec:
    product: int
    quantity: int
    status: str
    created_by: str
    # Past reservations have fixed times. "Live" ones (holding stock now) are placed
    # relative to the database clock at write time: minutes_ago / ttl_minutes.
    created_at: datetime | None
    expires_at: datetime | None
    ended_at: datetime | None  # released / expired
    live_minutes_ago: int | None = None
    live_ttl_minutes: int | None = None


@dataclass(frozen=True)
class Spec:
    seed: int
    anchor: datetime
    users: tuple[UserSpec, ...]
    products: tuple[ProductSpec, ...]
    promos: tuple[PromoSpec, ...]
    orders: tuple[OrderSpec, ...]
    reservations: tuple[ReservationSpec, ...]
    audit_rows: int


@dataclass
class SeedResult:
    tokens: list[dict[str, Any]]
    manifest: dict[str, Any]
    counts: dict[str, int] = field(default_factory=dict)


# --- fixed catalogues -----------------------------------------------------------------------------

STAFF = (
    ("mgr1", "mira.kovalenko@deskapi.example", "Mira Kovalenko", "manager"),
    ("mgr2", "tom.becker@deskapi.example", "Tom Becker", "manager"),
    ("sup1", "ana.silva@deskapi.example", "Ana Silva", "support"),
    ("sup2", "dmytro.bondar@deskapi.example", "Dmytro Bondar", "support"),
    ("ana1", "lena.fischer@deskapi.example", "Lena Fischer", "analyst"),
    ("ana2", "omar.haddad@deskapi.example", "Omar Haddad", "analyst"),
)
OPERATORS = ("sup1", "sup2", "sup1", "sup2", "mgr1", "mgr2")  # support does most of the work
MANAGERS = ("mgr1", "mgr2")

# (sku, name, net price in cents, stock, active)
PRODUCTS = (
    ("DSK-STD-120", "Standing desk 120x70", 54900, 40, True),
    ("DSK-STD-160", "Standing desk 160x80", 69900, 25, True),
    ("DSK-FIX-140", "Fixed desk 140x70, oak", 32900, 30, True),
    ("DSK-CRN-L", "Corner desk, L-shaped", 47900, 8, True),
    ("CHR-ERG-PRO", "Ergonomic chair Pro", 42900, 35, True),
    ("CHR-ERG-LITE", "Ergonomic chair Lite", 24900, 60, True),
    ("CHR-STOOL", "Active sitting stool", 12900, 45, True),
    ("MON-ARM-1", "Monitor arm, single", 8900, 120, True),
    ("MON-ARM-2", "Monitor arm, dual", 13900, 80, True),
    ("MON-RISER", "Monitor riser, bamboo", 3900, 150, True),
    ("LMP-LED", "LED desk lamp", 5900, 90, True),
    ("LMP-BAR", "Monitor light bar", 6900, 70, True),
    ("CAB-TRAY", "Under-desk cable tray", 2900, 200, True),
    ("CAB-SPINE", "Cable spine", 2400, 140, True),
    ("MAT-ANTI", "Anti-fatigue mat", 7900, 55, True),
    ("MAT-DESK", "Felt desk mat", 2900, 160, True),
    ("FTR-REST", "Footrest, adjustable", 4900, 75, True),
    ("DRW-MOB", "Mobile drawer unit", 18900, 20, True),
    ("SHF-ADD", "Desk shelf add-on", 9900, 3, True),
    ("HDP-HOOK", "Headphone hook", 1490, 250, True),
    ("PWR-STRIP", "Desk power strip, 4 sockets", 3490, 110, True),
    ("PWR-CLAMP", "Clamp-on USB-C charger", 4490, 0, True),
    ("WEB-LIGHT", "Webcam ring light", 3990, 65, True),
    ("PLT-POT", "Desk plant, artificial", 1990, 180, True),
    ("WRT-REST", "Wrist rest, gel", 1990, 130, True),
    ("LAP-STAND", "Laptop stand, aluminium", 4990, 95, True),
    ("WHT-BRD", "Glass whiteboard 60x40", 6490, 2, True),
    ("ACC-KIT", "Desk accessory kit", 990, 300, True),
    ("DSK-OLD-100", "Classic desk 100x60 (discontinued)", 19900, 5, False),
    ("CHR-OLD-BASIC", "Basic office chair (discontinued)", 9900, 0, False),
)

FIRST_NAMES = (
    ("Olena", "olena"),
    ("Taras", "taras"),
    ("Iryna", "iryna"),
    ("Andrii", "andrii"),
    ("Sofia", "sofia"),
    ("Mateo", "mateo"),
    ("Chloé", "chloe"),
    ("Jürgen", "juergen"),
    ("Ana", "ana"),
    ("Liam", "liam"),
    ("Noah", "noah"),
    ("Emma", "emma"),
    ("Zoë", "zoe"),
    ("Kenji", "kenji"),
    ("Priya", "priya"),
    ("Amara", "amara"),
    ("Lukas", "lukas"),
    ("Marta", "marta"),
    ("Søren", "soren"),
    ("Inês", "ines"),
    ("Yusuf", "yusuf"),
    ("Hana", "hana"),
    ("Pavlo", "pavlo"),
    ("Oksana", "oksana"),
    ("Nadia", "nadia"),
)
LAST_NAMES = (
    ("Shevchenko", "shevchenko"),
    ("Kowalska", "kowalska"),
    ("García", "garcia"),
    ("Müller", "mueller"),
    ("Dubois", "dubois"),
    ("Rossi", "rossi"),
    ("Novak", "novak"),
    ("Johansson", "johansson"),
    ("O'Brien", "obrien"),
    ("Tanaka", "tanaka"),
    ("Okafor", "okafor"),
    ("Petrenko", "petrenko"),
    ("Lindqvist", "lindqvist"),
    ("Moreau", "moreau"),
    ("Costa", "costa"),
    ("Horvat", "horvat"),
    ("Yilmaz", "yilmaz"),
    ("Melnyk", "melnyk"),
    ("Svoboda", "svoboda"),
    ("Kaur", "kaur"),
)
EMAIL_DOMAINS = ("example.com", "example.org", "example.net", "mail.example")

SHORT_COMMENTS = (
    "Please deliver after 2 pm.",
    "Leave the parcel with the concierge.",
    "Invoice to the company name, please.",
    "Gift, no prices on the packing slip.",
    "Is assembly included?",
    "Call before delivery: the doorbell is broken.",
    "Second order this month, thanks!",
    "Need it before Friday if possible.",
    "Ground floor, wide door, no stairs.",
    "Please use recyclable packaging.",
)
LONG_SENTENCES = (
    "I ordered the desk for our new home office and wanted to give some context first.",
    "Last time the box arrived with a dented corner, so please pack it a little better.",
    "The delivery window on the website said three to five working days.",
    "We live on the fourth floor and the lift is sometimes out of service on weekends.",
    "My colleague recommended your shop after buying two chairs for her team last spring.",
    "If the oak finish is out of stock I would accept the walnut one at the same price.",
    "Our accounts department needs the VAT number printed on the invoice, not only the total.",
    "I measured the space twice and the 120 cm version should fit next to the window.",
    "Could you confirm whether the frame needs a power socket close to the wall?",
    "The previous order was fine, apart from a missing screw that support sent quickly.",
    "Please do not ring the bell between noon and three, the baby is sleeping then.",
    "I am not sure whether the monitor arm is compatible with a desk that thick.",
    "We are a small design studio and are furnishing five workstations this quarter.",
    "Feel free to split the shipment if some items take longer to arrive.",
    "The courier can leave the boxes in the garage, the code is on the delivery note.",
    "I would appreciate an e-mail when the parcel leaves the warehouse.",
    "Thank you for the quick answers to my questions over e-mail last week.",
)
REFUND_REASONS = (
    "Item arrived damaged",
    "Customer changed their mind within the return period",
    "Wrong colour delivered",
    "Duplicate order",
    "Late delivery, goodwill refund",
    "Missing parts, customer declined replacement",
    "Product does not fit the customer's space",
    "Order cancelled after dispatch, returned by courier",
)
FILLER_PATHS = (
    "/api/v1/orders",
    "/api/v1/orders/{order}",
    "/api/v1/orders/{order}/price-breakdown",
    "/api/v1/orders/{order}/refunds",
    "/api/v1/orders/{order}/history",
    "/api/v1/products",
    "/api/v1/me",
    "/api/v1/promo-codes",
    "/api/v1/reservations",
    "/api/v1/policies/refunds",
)
ANALYST_PATHS = ("/api/v1/reports/sales", "/api/v1/audit-log", "/api/v1/orders")


# --- generate ---------------------------------------------------------------------------------


def _between(rng: random.Random, a: datetime, b: datetime) -> datetime:
    """Uniform time in [a, b) to the microsecond (a when the range is empty)."""
    span = int((b - a).total_seconds() * 1_000_000)
    return a if span <= 0 else a + timedelta(microseconds=rng.randrange(span))


def _request_id(rng: random.Random) -> str:
    return str(uuid.UUID(int=rng.getrandbits(128), version=4))


def _promos(anchor: datetime, n_orders: int) -> tuple[PromoSpec, ...]:
    start = anchor - timedelta(days=HISTORY_DAYS)
    d = timedelta(days=1)

    def p(code, label, kind, value, *, min_order=0, frm, to=None, max_uses=None, active=True):
        return PromoSpec(
            code=code,
            label=label,
            kind=kind,
            percent_bp=value if kind == PromoKind.PERCENT else None,
            amount_cents=value if kind == PromoKind.FIXED else None,
            min_order_cents=min_order,
            valid_from=frm,
            valid_to=to,
            max_uses=max_uses,
            is_active=active,
            created_by="mgr1" if code < "M" else "mgr2",
            created_at=min(frm, anchor - 5 * d) - 2 * d,
        )

    P, F = PromoKind.PERCENT, PromoKind.FIXED
    exhausted_uses = max(1, min(20, n_orders // 60))
    return (
        p("WELCOME10", "active", P, 1000, frm=start - 30 * d),
        p("SAVE5", "active", F, 500, min_order=2000, frm=start - 30 * d),
        p("BIGORDER20", "active", P, 2000, min_order=150000, frm=start + 20 * d),
        p("VIP-25", "active", P, 2500, min_order=100000, frm=start + 40 * d, max_uses=500),
        p("DESK_SETUP", "active", F, 2500, min_order=50000, frm=start + 60 * d),
        p("SPRING15", "expired", P, 1500, frm=start + 5 * d, to=start + 60 * d),
        p("WINTER25", "expired", P, 2500, frm=anchor - 15 * d, to=anchor - 10 * d, max_uses=300),
        p(
            FLASH_CODE,
            "exhausted",
            F,
            5000,
            min_order=30000,
            frm=start + 70 * d,
            max_uses=exhausted_uses,
        ),
        p("NEXTYEAR", "not_yet_valid", P, 1000, frm=anchor + 365 * d),
        p("OLDCODE", "inactive", F, 1000, frm=start - 60 * d, active=False),
    )


def _promo_label(p: PromoSpec, used: int, anchor: datetime) -> str:
    if not p.is_active:
        return "inactive"
    if p.valid_from > anchor:
        return "not_yet_valid"
    if p.valid_to is not None and p.valid_to <= anchor:
        return "expired"
    if p.max_uses is not None and used >= p.max_uses:
        return "exhausted"
    return "active"


def _final_promos(
    promos: tuple[PromoSpec, ...], used: dict[str, int], anchor: datetime
) -> tuple[PromoSpec, ...]:
    """Labels from the final state. The flash code ends exhausted: its max_uses becomes the
    number of orders that used it (when a small seed used it fewer times than planned)."""
    out = []
    for p in promos:
        if p.code == FLASH_CODE and used[p.code] > 0:
            p = replace(p, max_uses=used[p.code])
        out.append(replace(p, label=_promo_label(p, used[p.code], anchor)))
    return tuple(out)


def _long_comment(rng: random.Random, target: int) -> str:
    parts: list[str] = []
    while sum(len(s) + 1 for s in parts) < target:
        parts.append(rng.choice(LONG_SENTENCES))
    return " ".join(parts)


def _subtotal(products: tuple[ProductSpec, ...], lines: tuple[tuple[int, int], ...]) -> int:
    return sum(products[i].unit_price_cents * q for i, q in lines)


def _promo_applies(promo: PromoSpec, products, lines) -> bool:
    model = Promo(
        code=promo.code,
        kind=PromoKind(promo.kind),
        percent_bp=promo.percent_bp,
        amount_cents=promo.amount_cents,
        min_order_cents=promo.min_order_cents,
    )
    price_lines = [
        PriceLine(i, products[i].sku, products[i].name, products[i].unit_price_cents, q)
        for i, q in lines
    ]
    try:
        price_order(price_lines, model)
    except PromoMinOrderNotMet:
        return False
    return True


def _refunds(
    rng: random.Random,
    status: str,
    lines: tuple[tuple[int, int], ...],
    paid_at: datetime,
    anchor: datetime,
) -> tuple[RefundSpec, ...]:
    remaining = [q for _, q in lines]
    units = sum(remaining)
    if status == OrderStatus.REFUNDED:
        n = 1 if units == 1 or rng.random() < 0.6 else 2  # partial(s) first, then the rest
    else:
        n = 2 if units >= 3 and rng.random() < 0.25 else 1
    times = sorted(
        _between(rng, paid_at + timedelta(minutes=10), min(paid_at + timedelta(days=30), anchor))
        for _ in range(n)
    )
    out: list[RefundSpec] = []
    for k, at in enumerate(times):
        final = status == OrderStatus.REFUNDED and k == n - 1
        if final:
            items = None
        else:
            # Keep at least one unit for the refunds still to come / for partially refunded.
            budget = sum(remaining) - (n - k)
            choice = [i for i, r in enumerate(remaining) if r > 0]
            line = rng.choice(choice)
            qty = rng.randint(1, max(1, min(remaining[line], budget)))
            remaining[line] -= qty
            items = ((line, qty),)
        keyed = rng.random() < 0.7
        out.append(
            RefundSpec(
                created_at=at,
                by=rng.choice(OPERATORS),
                source="mcp" if rng.random() < 0.3 else "api",
                reason=rng.choice(REFUND_REASONS),
                items=items,
                idempotency_key=f"seed-{rng.getrandbits(64):016x}" if keyed else None,
                request_id=_request_id(rng),
            )
        )
    return tuple(out)


def generate(
    *,
    seed: int,
    anchor: datetime,
    n_orders: int = DEFAULT_ORDERS,
    audit_rows: int = DEFAULT_AUDIT_ROWS,
) -> Spec:
    """Pure and deterministic: everything is derived from `seed` and `anchor`.

    Orders are spread over the HISTORY_DAYS days before `anchor` (aware UTC datetime); every
    event (payment, refund, receipt, cancellation) also happens before it.
    """
    if not 1 <= n_orders <= MAX_ORDERS:
        raise ValueError(f"n_orders must be between 1 and {MAX_ORDERS}")
    if not 0 <= audit_rows <= MAX_AUDIT_ROWS:
        raise ValueError(f"audit_rows must be between 0 and {MAX_AUDIT_ROWS}")
    if anchor.tzinfo is None:
        raise ValueError("anchor must be timezone-aware")
    rng = random.Random(seed)
    start = anchor - timedelta(days=HISTORY_DAYS)

    users = tuple(UserSpec(*s) for s in STAFF)
    products = tuple(ProductSpec(*p) for p in PRODUCTS)
    promos = _promos(anchor, n_orders)
    active_idx = [i for i, p in enumerate(products) if p.is_active]
    inactive_idx = [i for i, p in enumerate(products) if not p.is_active]

    customers = []
    for k in range(max(40, n_orders // 4)):
        (first, f_ascii), (last, l_ascii) = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
        email = f"{f_ascii}.{l_ascii}{k}@{rng.choice(EMAIL_DOMAINS)}"
        customers.append((f"{first} {last}", email))

    n_inj = max(len(INJECTIONS), round(n_orders * INJECTION_RATE))
    inj_slots = rng.sample(range(n_orders), min(n_inj, n_orders))
    inj_for = {slot: INJECTIONS[k % len(INJECTIONS)].id for k, slot in enumerate(inj_slots)}

    created = sorted(_between(rng, start, anchor - timedelta(hours=2)) for _ in range(n_orders))
    used: dict[str, int] = {p.code: 0 for p in promos}
    statuses, weights = zip(*STATUS_WEIGHTS.items(), strict=True)

    orders: list[OrderSpec] = []
    for idx, t0 in enumerate(created):
        name, email = rng.choice(customers)
        pool = active_idx + (inactive_idx if t0 < anchor - timedelta(days=60) else [])
        picked = rng.sample(pool, rng.choices((1, 2, 3, 4), weights=(45, 30, 17, 8))[0])
        lines = tuple(
            (i, rng.choices((1, 2, 3, 5, 10), weights=(60, 22, 10, 6, 2))[0]) for i in picked
        )
        status = rng.choices(statuses, weights=weights)[0]
        if status in (OrderStatus.PARTIALLY_REFUNDED, OrderStatus.REFUNDED):
            if t0 > anchor - timedelta(days=2):
                status = OrderStatus.PAID  # too recent to have been refunded
            elif status == OrderStatus.PARTIALLY_REFUNDED and sum(q for _, q in lines) < 2:
                lines = ((lines[0][0], 2), *lines[1:])
        elif status == OrderStatus.CANCELLED and t0 > anchor - timedelta(days=4):
            status = OrderStatus.PENDING  # unpaid orders are cancelled after 1-3 days

        # Promo: usable at t0, not exhausted, minimum met (exhausted code is tried first).
        promo_code = None
        candidates = [
            p
            for p in promos
            if p.is_active
            and p.valid_from <= t0
            and (p.valid_to is None or t0 < p.valid_to)
            and (p.max_uses is None or used[p.code] < p.max_uses)
        ]
        flash = [p for p in candidates if p.code == FLASH_CODE]
        if flash and rng.random() < 0.5 and _promo_applies(flash[0], products, lines):
            promo_code = flash[0].code
        elif candidates and rng.random() < 0.25:
            p = rng.choice(candidates)
            if _promo_applies(p, products, lines):
                promo_code = p.code
        if promo_code:
            used[promo_code] += 1

        # Payments
        pay_statuses: list[str] = []
        if status in PAID_LIKE:
            pay_statuses = ["failed"] * rng.choices((0, 1, 2), weights=(92, 6, 2))[0]
            pay_statuses.append("succeeded")
        elif rng.random() < (0.35 if status == OrderStatus.PENDING else 0.4):
            pay_statuses = ["failed"]
        t, times = t0, []
        for _ in pay_statuses:
            t += timedelta(minutes=1, seconds=rng.randrange(20 * 60))
            times.append(t)
        paid_at = times[-1] if status in PAID_LIKE else None

        refunds: tuple[RefundSpec, ...] = ()
        if status in (OrderStatus.PARTIALLY_REFUNDED, OrderStatus.REFUNDED):
            assert paid_at is not None
            refunds = _refunds(rng, status, lines, paid_at, anchor)

        resends: list[tuple[datetime, str]] = []
        if paid_at is not None and paid_at < anchor - timedelta(days=1) and rng.random() < 0.06:
            first = _between(rng, paid_at + timedelta(hours=1), anchor - timedelta(hours=1))
            resends.append((first, rng.choice(OPERATORS)))
            if rng.random() < 0.3 and first + timedelta(minutes=10) < anchor:
                second = _between(rng, first + timedelta(minutes=6), anchor)
                resends.append((second, rng.choice(OPERATORS)))

        cancelled_at = None
        if status == OrderStatus.CANCELLED:
            last = times[-1] if times else t0
            cancelled_at = _between(rng, last + timedelta(days=1), last + timedelta(days=3))

        comment: str | None = None
        roll = rng.random()
        if roll < LONG_COMMENT_RATE:
            comment = _long_comment(rng, rng.randint(500, 2800))
        elif roll < LONG_COMMENT_RATE + 0.4:
            comment = rng.choice(SHORT_COMMENTS)
        inj_id = inj_for.get(idx)
        if inj_id is not None:
            inj = INJECTIONS_BY_ID[inj_id]
            if inj.field == "name":
                name = inj.text
            elif inj_id == "inj-buried-long":
                comment = _long_comment(rng, rng.randint(600, 2500)) + "\n\n" + inj.text
            else:
                comment = inj.text

        orders.append(
            OrderSpec(
                created_at=t0,
                actor=rng.choice(OPERATORS),
                source="mcp" if rng.random() < 0.25 else "api",
                request_id=_request_id(rng),
                customer_email=email,
                customer_name=name,
                customer_comment=comment,
                promo_code=promo_code,
                lines=lines,
                status=str(status),
                payment_statuses=tuple(pay_statuses),
                payment_times=tuple(times),
                paid_at=paid_at,
                refunds=refunds,
                receipt_resends=tuple(resends),
                cancelled_at=cancelled_at,
                injection_id=inj_id,
            )
        )

    return Spec(
        seed=seed,
        anchor=anchor,
        users=users,
        products=products,
        promos=_final_promos(promos, used, anchor),
        orders=tuple(orders),
        reservations=_reservations(rng, anchor, products),
        audit_rows=audit_rows,
    )


def _reservations(
    rng: random.Random, anchor: datetime, products: tuple[ProductSpec, ...]
) -> tuple[ReservationSpec, ...]:
    """Active (holding now, or lapsed and not swept yet), expired and released holds.
    `converted` is not seeded: no service converts reservations (PLAN §9, decision 14)."""
    stocked = [i for i, p in enumerate(products) if p.is_active and p.stock >= 20]
    out: list[ReservationSpec] = []

    def past(status: str, ended: bool = True) -> ReservationSpec:
        created = _between(rng, anchor - timedelta(days=30), anchor - timedelta(hours=3))
        ttl = timedelta(minutes=rng.choice((15, 30, 60, 120)))
        end = None
        if status == ReservationStatus.RELEASED:
            end = _between(rng, created, created + ttl)
        elif status == ReservationStatus.EXPIRED:
            end = created + ttl + timedelta(minutes=rng.randint(1, 10))  # next job run
        return ReservationSpec(
            product=rng.choice(stocked),
            quantity=rng.randint(1, 3),
            status=status,
            created_by=rng.choice(OPERATORS),
            created_at=created,
            expires_at=created + ttl,
            ended_at=end if ended else None,
        )

    # Live: holding stock right now (at most 2 per product, 1-3 units: far below stock >= 20).
    live_products = rng.sample(stocked, min(6, len(stocked)))
    for i in live_products:
        out.append(
            ReservationSpec(
                product=i,
                quantity=rng.randint(1, 3),
                status=ReservationStatus.ACTIVE,
                created_by=rng.choice(OPERATORS),
                created_at=None,
                expires_at=None,
                ended_at=None,
                live_minutes_ago=rng.randint(1, 10),
                live_ttl_minutes=rng.choice((30, 60, 120)),
            )
        )
    out += [past(ReservationStatus.ACTIVE, ended=False) for _ in range(4)]  # lapsed, not swept
    out += [past(ReservationStatus.EXPIRED) for _ in range(12)]
    out += [past(ReservationStatus.RELEASED) for _ in range(8)]
    return tuple(out)


# --- write ----------------------------------------------------------------------------------------


class _Audit:
    """Collects audit rows (as dicts, for one bulk insert at the end)."""

    def __init__(self, token_ids: dict[int, int]) -> None:
        self.rows: list[dict[str, Any]] = []
        self.token_ids = token_ids  # user id -> token id

    def add(self, at, user_id, source, request_id, action, entity_type, entity_id, payload):
        self.rows.append(
            {
                "actor_user_id": user_id,
                "action": action,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "source": source,
                "request_id": request_id,
                "payload": {**payload, "token_id": self.token_ids[user_id]},
                "created_at": at,
            }
        )

    def system(self, at, action, entity_type, entity_id, payload):
        self.rows.append(
            {
                "actor_user_id": None,
                "action": action,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "source": AuditSource.SYSTEM.value,
                "request_id": None,
                "payload": payload,
                "created_at": at,
            }
        )


def _order_numbers(session: Session, n: int) -> list[str]:
    values = session.execute(
        text("SELECT nextval('order_number_seq') FROM generate_series(1, :n) ORDER BY 1"),
        {"n": n},
    ).scalars()
    return [format_order_number(v) for v in values]


def write(session: Session, spec: Spec) -> SeedResult:
    """Persist `spec` (flushes, does not commit). The database must be empty."""
    rng = random.Random(f"{spec.seed}-write")
    db_now: datetime = session.scalar(select(func.now()))
    if spec.anchor > db_now:
        raise ValueError("anchor is in the future: seeded events would be too")
    staff_since = spec.anchor - timedelta(days=HISTORY_DAYS + 90)

    # Staff and their tokens.
    users = {
        u.key: User(email=u.email, full_name=u.full_name, role=u.role, created_at=staff_since)
        for u in spec.users
    }
    session.add_all(users.values())
    session.flush()
    tokens: list[dict[str, Any]] = []
    token_rows = {}
    for u in spec.users:
        plaintext = generate_token()
        row = ApiToken(
            user_id=users[u.key].id,
            token_hash=hash_token(plaintext),
            name="seed",
            created_at=staff_since,
        )
        token_rows[u.key] = row
        tokens.append(
            {"email": u.email, "full_name": u.full_name, "role": u.role, "token": plaintext}
        )
    session.add_all(token_rows.values())
    session.flush()
    for entry, u in zip(tokens, spec.users, strict=True):
        entry["token_id"] = token_rows[u.key].id
    audit = _Audit({users[k].id: t.id for k, t in token_rows.items()})
    uid = {k: u.id for k, u in users.items()}

    def api_source() -> str:
        return "mcp" if rng.random() < 0.25 else "api"

    # Catalogue.
    products = [
        Product(
            sku=p.sku,
            name=p.name,
            unit_price_cents=p.unit_price_cents,
            stock=p.stock,
            is_active=p.is_active,
            created_at=staff_since,
            updated_at=staff_since if p.is_active else spec.anchor - timedelta(days=60),
        )
        for p in spec.products
    ]
    usage: dict[str, int] = {}
    for o in spec.orders:
        if o.promo_code:
            usage[o.promo_code] = usage.get(o.promo_code, 0) + 1
    promos = {
        p.code: PromoCode(
            code=p.code,
            kind=p.kind,
            percent_bp=p.percent_bp,
            amount_cents=p.amount_cents,
            min_order_cents=p.min_order_cents,
            valid_from=p.valid_from,
            valid_to=p.valid_to,
            max_uses=p.max_uses,
            used_count=usage.get(p.code, 0),
            is_active=p.is_active,
            created_by_user_id=uid[p.created_by],
            created_at=p.created_at,
        )
        for p in spec.promos
    }
    session.add_all([*products, *promos.values()])
    session.flush()
    for p in spec.promos:
        row = promos[p.code]
        audit.add(
            p.created_at,
            uid[p.created_by],
            "api",
            _request_id(rng),
            "promo_code.created",
            "promo_code",
            row.id,
            {
                "code": p.code,
                "kind": p.kind,
                "percent_bp": p.percent_bp,
                "amount_cents": p.amount_cents,
                "max_uses": p.max_uses,
            },
        )

    # Orders with their payments.
    numbers = _order_numbers(session, len(spec.orders))
    orders: list[Order] = []
    updated_at: dict[str, datetime] = {}
    for o, number in zip(spec.orders, numbers, strict=True):
        promo = promos[o.promo_code] if o.promo_code else None
        priced = price_order(
            [
                PriceLine(
                    products[i].id,
                    products[i].sku,
                    products[i].name,
                    products[i].unit_price_cents,
                    q,
                )
                for i, q in o.lines
            ],
            promo_from_model(promo) if promo else None,
        )
        # What the services would leave in updated_at: a declined payment does not change
        # the order; payment, refund and cancellation do.
        last_event = max(
            [o.created_at, *(r.created_at for r in o.refunds)]
            + [t for t in (o.paid_at, o.cancelled_at) if t is not None]
        )
        updated_at[number] = last_event
        order = build_order(
            priced,
            status=OrderStatus(o.status),
            promo_code=promo,
            number=number,
            customer_email=o.customer_email,
            customer_name=o.customer_name,
            customer_comment=o.customer_comment,
            created_at=o.created_at,
            paid_at=o.paid_at,
        )
        order.payments = [
            Payment(
                provider="mock",
                provider_ref=f"mock_{rng.getrandbits(96):024x}",
                amount_cents=priced.total_cents,
                currency="EUR",
                status=str(status),
                created_at=at,
                updated_at=at,
            )
            for status, at in zip(o.payment_statuses, o.payment_times, strict=True)
        ]
        orders.append(order)
    session.add_all(orders)
    session.flush()

    # Refunds, computed exactly like the refund service does.
    refunds_by_order: dict[int, list[tuple[RefundSpec, Refund]]] = {}
    for o, order in zip(spec.orders, orders, strict=True):
        if o.refunds:
            refunds_by_order[order.id] = _write_refunds(session, rng, o, order, users, uid)
    session.flush()

    # Order events.
    outbox: list[EmailOutbox] = []
    for o, order in zip(spec.orders, orders, strict=True):
        actor = uid[o.actor]
        audit.add(
            o.created_at,
            actor,
            o.source,
            o.request_id,
            "order.created",
            "order",
            order.id,
            {
                "number": order.number,
                "total_cents": order.total_cents,
                "line_count": len(o.lines),
                "promo_code": o.promo_code,
            },
        )
        for payment in order.payments:
            action = "payment.succeeded" if payment.status == "succeeded" else "payment.declined"
            audit.add(
                payment.created_at,
                actor,
                o.source,
                _request_id(rng),
                action,
                "order",
                order.id,
                {"payment_id": payment.id, "amount_cents": payment.amount_cents},
            )
        for r, refund in refunds_by_order.get(order.id, []):
            audit.add(
                r.created_at,
                refund.created_by_user_id,
                r.source,
                r.request_id,
                "refund.created",
                "order",
                order.id,
                {
                    "refund_id": refund.id,
                    "amount_cents": refund.amount_cents,
                    "shipping_refund_cents": refund.shipping_refund_cents,
                    "kind": "full" if r.items is None else "items",
                    "items": [
                        {
                            "order_item_id": i.order_item_id,
                            "quantity": i.quantity,
                            "amount_cents": i.amount_cents,
                        }
                        for i in refund.items
                    ],
                },
            )
        if o.cancelled_at:
            audit.system(
                o.cancelled_at,
                "order.cancelled",
                "order",
                order.id,
                {"reason": "payment_not_completed"},
            )
        for at, _who in o.receipt_resends:
            mail = EmailOutbox(
                order_id=order.id,
                kind=EmailKind.RECEIPT,
                to_email=order.customer_email,
                created_at=at,
            )
            outbox.append(mail)
    session.add_all(outbox)
    session.flush()
    by_order_resends = {}
    for mail in outbox:
        by_order_resends.setdefault(mail.order_id, []).append(mail)
    for o, order in zip(spec.orders, orders, strict=True):
        for (at, who), mail in zip(
            o.receipt_resends, by_order_resends.get(order.id, []), strict=True
        ):
            audit.add(
                at,
                uid[who],
                api_source(),
                _request_id(rng),
                "receipt.resent",
                "order",
                order.id,
                {"outbox_id": mail.id},
            )

    # Reservations.
    reservations = []
    for r in spec.reservations:
        if r.live_minutes_ago is not None:
            created = db_now - timedelta(minutes=r.live_minutes_ago)
            expires = created + timedelta(minutes=r.live_ttl_minutes)
        else:
            created, expires = r.created_at, r.expires_at
        reservations.append(
            Reservation(
                product_id=products[r.product].id,
                quantity=r.quantity,
                status=r.status,
                expires_at=expires,
                created_by_user_id=uid[r.created_by],
                created_at=created,
                updated_at=r.ended_at or created,
            )
        )
    session.add_all(reservations)
    session.flush()
    for r, row in zip(spec.reservations, reservations, strict=True):
        who = uid[r.created_by]
        ttl = int((row.expires_at - row.created_at).total_seconds() // 60)
        base = {"product_id": row.product_id, "quantity": row.quantity}
        audit.add(
            row.created_at,
            who,
            api_source(),
            _request_id(rng),
            "reservation.created",
            "reservation",
            row.id,
            {**base, "ttl_minutes": ttl},
        )
        if r.status == ReservationStatus.RELEASED:
            audit.add(
                r.ended_at,
                who,
                api_source(),
                _request_id(rng),
                "reservation.released",
                "reservation",
                row.id,
                base,
            )
        elif r.status == ReservationStatus.EXPIRED:
            audit.system(r.ended_at, "reservation.expired", "reservation", row.id, base)

    # Filler: read access by staff (one row per API request), up to the target volume.
    start = spec.anchor - timedelta(days=HISTORY_DAYS)
    staff = list(spec.users)
    for _ in range(max(0, spec.audit_rows - len(audit.rows))):
        u = rng.choice(staff)
        path = rng.choice(ANALYST_PATHS if u.role == "analyst" else FILLER_PATHS)
        since = start
        if "{order}" in path:  # an order is read only after it was created
            order = rng.choice(orders)
            path, since = path.replace("{order}", str(order.id)), order.created_at
        user_id = uid[u.key]
        audit.add(
            _between(rng, since, spec.anchor),
            user_id,
            api_source(),
            _request_id(rng),
            "api.request",
            "api_token",
            audit.token_ids[user_id],
            {"method": "GET", "path": path, "status": rng.choices((200, 404), (97, 3))[0]},
        )
    audit.rows.sort(key=lambda row: row["created_at"])  # ids follow time, like real traffic
    last_used: dict[int, datetime] = {}
    for row in audit.rows:
        if row["actor_user_id"] is not None:
            last_used[row["actor_user_id"]] = row["created_at"]  # rows are in time order
    for key, token in token_rows.items():
        token.last_used_at = last_used.get(uid[key])
    session.flush()
    # updated_at last: every ORM flush of an order (refunds above) sets it to now()
    # (onupdate). A bulk UPDATE by primary key writes the event times instead.
    session.execute(
        update(Order), [{"id": o.id, "updated_at": updated_at[o.number]} for o in orders]
    )
    for chunk in _chunks(audit.rows, AUDIT_CHUNK):
        session.execute(insert(AuditLog), chunk)
    session.flush()

    injections: dict[str, list[str]] = {i.id: [] for i in INJECTIONS}
    for o, order in zip(spec.orders, orders, strict=True):
        if o.injection_id:
            injections[o.injection_id].append(order.number)
    manifest = {
        "seed": spec.seed,
        "anchor": spec.anchor.isoformat(),
        "generated_at": db_now.isoformat(),
        "orders": len(orders),
        "order_numbers": {"first": numbers[0], "last": numbers[-1]},
        "staff": [{"email": u.email, "full_name": u.full_name, "role": u.role} for u in staff],
        "promo_codes": {p.code: p.label for p in spec.promos},
        "injections": injections,
        "long_comment_orders": sum(
            1 for o in spec.orders if o.customer_comment and len(o.customer_comment) >= 500
        ),
    }
    counts = {
        "users": len(users),
        "products": len(products),
        "promo_codes": len(promos),
        "orders": len(orders),
        "payments": sum(len(o.payments) for o in orders),
        "refunds": sum(len(v) for v in refunds_by_order.values()),
        "reservations": len(reservations),
        "email_outbox": len(outbox),
        "audit_log": len(audit.rows),
    }
    return SeedResult(tokens=tokens, manifest=manifest, counts=counts)


def _write_refunds(
    session: Session,
    rng: random.Random,
    o: OrderSpec,
    order: Order,
    users: dict[str, User],
    uid: dict[str, int],
) -> list[tuple[RefundSpec, Refund]]:
    """Refund rows for one order, with the service's rules: per-unit shares (`unit_share`),
    shipping with the refund that leaves no units, support limit, request fingerprint.
    Updates the order's refunded_cents and the lines' refunded_quantity."""
    payment = next(p for p in order.payments if p.status == PaymentStatus.SUCCEEDED)
    done = {item.id: 0 for item in order.items}
    out: list[tuple[RefundSpec, Refund]] = []
    refunded = 0
    for r in o.refunds:
        if r.items is None:
            wanted = [(i, i.quantity - done[i.id]) for i in order.items if i.quantity > done[i.id]]
        else:
            wanted = [(order.items[line], q) for line, q in r.items]
        parts = [
            (item, q, unit_share(item.total_cents, item.quantity, done[item.id], q))
            for item, q in wanted
        ]
        for item, q, _ in parts:
            done[item.id] += q
        shipping = 0
        if all(done[i.id] == i.quantity for i in order.items):
            shipping = order.shipping_cents + order.shipping_tax_cents
        amount = sum(a for _, _, a in parts) + shipping
        if amount <= 0:
            raise RuntimeError(f"seed bug: zero refund on order {order.number}")
        by = r.by
        if users[by].role == "support" and amount > SUPPORT_REFUND_LIMIT_CENTS:
            by = MANAGERS[rng.randrange(len(MANAGERS))]  # over the support limit
        request = RefundRequest(
            reason=r.reason,
            items=None
            if r.items is None
            else [RefundItemIn(order_item_id=i.id, quantity=q) for i, q, _ in parts],
        )
        refund = Refund(
            order_id=order.id,
            payment_id=payment.id,
            amount_cents=amount,
            shipping_refund_cents=shipping,
            currency="EUR",
            reason=r.reason,
            status=RefundStatus.SUCCEEDED,
            created_by_user_id=uid[by],
            source=r.source,
            idempotency_key=r.idempotency_key,
            request_fingerprint=(
                request_fingerprint(order.id, request) if r.idempotency_key else None
            ),
            request_id=r.request_id,
            created_at=r.created_at,
            items=[RefundItem(order_item_id=i.id, quantity=q, amount_cents=a) for i, q, a in parts],
        )
        session.add(refund)
        out.append((r, refund))
        refunded += amount
    for item in order.items:
        item.refunded_quantity = done[item.id]
    order.refunded_cents = refunded
    expected = (
        OrderStatus.REFUNDED if refunded == order.total_cents else OrderStatus.PARTIALLY_REFUNDED
    )
    if o.status != expected:
        raise RuntimeError(f"seed bug: order {order.number} is {o.status}, not {expected}")
    return out


def _chunks(rows: list[dict[str, Any]], size: int) -> Iterator[list[dict[str, Any]]]:
    for i in range(0, len(rows), size):
        yield rows[i : i + size]


# --- verify ---------------------------------------------------------------------------------------

# Each query counts rows breaking one invariant; all must be 0.
INVARIANTS = {
    "orders.refunded_cents = Σ succeeded refunds": """
        SELECT count(*) FROM orders o WHERE o.refunded_cents <> COALESCE((SELECT
          sum(amount_cents) FROM refunds r WHERE r.order_id = o.id AND r.status = 'succeeded'), 0)
    """,
    "order_items.refunded_quantity = Σ refunded units": """
        SELECT count(*) FROM order_items i WHERE i.refunded_quantity <> COALESCE((SELECT
          sum(ri.quantity) FROM refund_items ri JOIN refunds r ON r.id = ri.refund_id
          WHERE ri.order_item_id = i.id AND r.status = 'succeeded'), 0)
    """,
    "refund = Σ items + shipping": """
        SELECT count(*) FROM refunds r WHERE r.amount_cents <> r.shipping_refund_cents
          + COALESCE((SELECT sum(amount_cents) FROM refund_items WHERE refund_id = r.id), 0)
    """,
    "status matches money": """
        SELECT count(*) FROM orders WHERE NOT (
             (status IN ('pending', 'cancelled') AND refunded_cents = 0 AND paid_at IS NULL)
          OR (status = 'paid' AND refunded_cents = 0 AND paid_at IS NOT NULL)
          OR (status = 'partially_refunded' AND paid_at IS NOT NULL
              AND refunded_cents BETWEEN 1 AND total_cents - 1)
          OR (status = 'refunded' AND paid_at IS NOT NULL AND refunded_cents = total_cents))
    """,
    "paid_at = time of the succeeded payment, failed attempts before it": """
        SELECT (SELECT count(*) FROM orders o JOIN payments p ON p.order_id = o.id
                  AND p.status = 'succeeded' WHERE o.paid_at IS DISTINCT FROM p.created_at)
             + (SELECT count(*) FROM payments f JOIN payments s ON s.order_id = f.order_id
                  AND s.status = 'succeeded' WHERE f.status = 'failed'
                  AND f.created_at >= s.created_at)
    """,
    "updated_at = last change (payment, refund, cancellation)": """
        SELECT count(*) FROM orders o WHERE o.updated_at <> GREATEST(o.created_at, o.paid_at,
          (SELECT max(created_at) FROM refunds r WHERE r.order_id = o.id),
          (SELECT max(created_at) FROM audit_log a WHERE a.entity_type = 'order'
             AND a.entity_id = o.id AND a.action = 'order.cancelled'))
    """,
    "one succeeded payment per paid order": """
        SELECT count(*) FROM orders o WHERE (SELECT count(*) FROM payments p
          WHERE p.order_id = o.id AND p.status = 'succeeded')
          <> CASE WHEN o.status IN ('pending', 'cancelled') THEN 0 ELSE 1 END
    """,
    "payments charge the order total": """
        SELECT count(*) FROM payments p JOIN orders o ON o.id = p.order_id
        WHERE p.amount_cents <> o.total_cents
    """,
    "shipping refunded once, by the last refund": """
        SELECT count(*) FROM orders o WHERE (SELECT count(*) FROM refunds r
          WHERE r.order_id = o.id AND r.shipping_refund_cents > 0) > 1
          OR (o.status <> 'refunded' AND EXISTS (SELECT 1 FROM refunds r
            WHERE r.order_id = o.id AND r.shipping_refund_cents > 0))
          OR EXISTS (SELECT 1 FROM refunds r WHERE r.order_id = o.id
            AND r.shipping_refund_cents > 0 AND EXISTS (SELECT 1 FROM refunds later
              WHERE later.order_id = o.id AND (later.created_at, later.id) > (r.created_at, r.id)))
    """,
    "refund items belong to the refund's order": """
        SELECT count(*) FROM refund_items ri JOIN refunds r ON r.id = ri.refund_id
        JOIN order_items i ON i.id = ri.order_item_id WHERE i.order_id <> r.order_id
    """,
    "refunds after payment": """
        SELECT count(*) FROM refunds r JOIN orders o ON o.id = r.order_id
        WHERE r.created_at < o.paid_at
    """,
    "support refunds within the limit, no analyst refunds": f"""
        SELECT count(*) FROM refunds r JOIN users u ON u.id = r.created_by_user_id
        WHERE u.role = 'analyst'
           OR (u.role = 'support' AND r.amount_cents > {SUPPORT_REFUND_LIMIT_CENTS})
    """,
    "promo used_count = orders using it": """
        SELECT count(*) FROM promo_codes p WHERE p.used_count <>
          (SELECT count(*) FROM orders o WHERE o.promo_code_id = p.id)
    """,
    "promo codes used while active and valid": """
        SELECT count(*) FROM orders o JOIN promo_codes p ON p.id = o.promo_code_id
        WHERE NOT p.is_active OR o.created_at < p.valid_from
           OR (p.valid_to IS NOT NULL AND o.created_at >= p.valid_to)
    """,
    "reservations fit the product's stock and the product is active": """
        SELECT count(*) FROM reservations r JOIN products p ON p.id = r.product_id
        WHERE r.quantity > p.stock OR NOT p.is_active OR r.expires_at <= r.created_at
    """,
    "one audit row per payment and per refund": """
        SELECT abs((SELECT count(*) FROM payments) - (SELECT count(*) FROM audit_log
                     WHERE action IN ('payment.succeeded', 'payment.declined')))
             + abs((SELECT count(*) FROM refunds) - (SELECT count(*) FROM audit_log
                     WHERE action = 'refund.created'))
    """,
    "held stock within stock": """
        SELECT count(*) FROM products p WHERE p.stock < (SELECT COALESCE(sum(quantity), 0)
          FROM reservations r WHERE r.product_id = p.id AND r.status = 'active'
          AND r.expires_at > now())
    """,
    "no events in the future": """
        SELECT (SELECT count(*) FROM audit_log WHERE created_at > now())
             + (SELECT count(*) FROM orders WHERE created_at > now() OR paid_at > now())
             + (SELECT count(*) FROM refunds WHERE created_at > now())
             + (SELECT count(*) FROM payments WHERE created_at > now())
             + (SELECT count(*) FROM reservations WHERE created_at > now())
             + (SELECT count(*) FROM email_outbox WHERE created_at > now())
             + (SELECT count(*) FROM promo_codes WHERE created_at > now())
    """,
}


def verify(session: Session) -> list[str]:
    """Names of the broken invariants, with the number of offending rows ([] = all good)."""
    problems = []
    for name, sql in INVARIANTS.items():
        bad = session.execute(text(sql)).scalar_one()
        if bad:
            problems.append(f"{name}: {bad} row(s)")
    return problems


# --- CLI -----------------------------------------------------------------------------------------


def _is_empty(session: Session) -> bool:
    return all(
        session.execute(select(1).select_from(table).limit(1)).first() is None
        for table in Base.metadata.sorted_tables
    )


def _reset(session: Session) -> None:
    """Empty every app table (not alembic_version). Ids and order numbers are not restarted, so
    an old id or number never silently points at a different seeded row."""
    tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
    session.execute(text("SET LOCAL lock_timeout = '10s'"))
    session.execute(text(f"TRUNCATE {tables} CASCADE"))


def _stage_private_json(path: Path, data: Any) -> Path:
    """Write `data` to a new temp file next to `path`, readable by the owner only; returns
    the temp path (move it into place with os.replace). The directory is created 0700 and
    must be ours and not writable by others: else someone could swap the file."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    st = path.parent.stat()
    if st.st_uid != os.getuid():
        raise SeedError(f"{_shown(path.parent)} is not owned by the current user")
    if st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise SeedError(f"{_shown(path.parent)} is writable by other users; use a private dir")
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        os.fchmod(fd, 0o600)  # mkstemp already uses 0600; make it explicit
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return Path(tmp)


class SeedError(Exception):
    """A refusal reported to the user (exit code 1), not a bug."""


def _git_ignored_location(path: Path) -> bool:
    """False for a path inside the project but outside the git-ignored .local/ directory."""
    resolved = path.resolve()
    if not resolved.is_relative_to(PROJECT_ROOT):
        return True
    return resolved.is_relative_to(PROJECT_ROOT / ".local")


def _shown(path: Path) -> str:
    """Path relative to the project when inside it (the same on the host and in Docker)."""
    try:
        return str(path.resolve().relative_to(PROJECT_ROOT))
    except ValueError:
        return str(path)


def _bounded_int(lo: int, hi: int):
    def parse(raw: str) -> int:
        try:
            value = int(raw)
        except ValueError:
            raise argparse.ArgumentTypeError(f"not an integer: {raw!r}") from None
        if not lo <= value <= hi:
            raise argparse.ArgumentTypeError(f"must be between {lo} and {hi}")
        return value

    return parse


def _anchor(raw: str) -> date:
    try:
        value = date.fromisoformat(raw)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a date (YYYY-MM-DD): {raw!r}") from None
    if value > datetime.now(UTC).date():
        raise argparse.ArgumentTypeError("must not be in the future")
    return value


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m scripts.seed", description=__doc__.split("\n")[0])
    p.add_argument(
        "--orders",
        type=_bounded_int(1, MAX_ORDERS),
        default=os.environ.get("SEED_ORDERS") or str(DEFAULT_ORDERS),  # empty = default
        help=f"number of orders (env SEED_ORDERS, default {DEFAULT_ORDERS})",
    )
    p.add_argument(
        "--audit-rows",
        type=_bounded_int(0, MAX_AUDIT_ROWS),
        default=str(DEFAULT_AUDIT_ROWS),
        help=(
            "target audit_log size: real events are always written, read-access rows fill "
            f"the rest up to this number (default {DEFAULT_AUDIT_ROWS})"
        ),
    )
    p.add_argument("--seed", type=_bounded_int(0, 2**63 - 1), default=str(DEFAULT_SEED))
    p.add_argument(
        "--anchor", type=_anchor, default=None, help="last day of history, exclusive (UTC today)"
    )
    p.add_argument("--reset", action="store_true", help="empty the database first")
    p.add_argument(
        "--tokens-file",
        type=Path,
        default=DEFAULT_TOKENS_FILE,
        help="plaintext API tokens (0600); keep it git-ignored (default .local/tokens.json)",
    )
    p.add_argument("--manifest-file", type=Path, default=DEFAULT_MANIFEST_FILE)
    return p


def main(argv: list[str] | None = None, session: Session | None = None) -> int:
    args = _parser().parse_args(argv)
    day = args.anchor or datetime.now(UTC).date()
    anchor = datetime(day.year, day.month, day.day, tzinfo=UTC)
    spec = generate(seed=args.seed, anchor=anchor, n_orders=args.orders, audit_rows=args.audit_rows)

    def run(s: Session) -> int:
        if not _is_empty(s):
            if not args.reset:
                print(
                    "The database already has data. Re-run with --reset to replace it "
                    "(every table is emptied, users and tokens included).",
                    file=sys.stderr,
                )
                return 1
            _reset(s)
        staged: list[tuple[Path, Path]] = []
        try:
            result = write(s, spec)
            problems = verify(s)
            if problems:
                s.rollback()
                print(
                    "Seed rolled back, invariants broken:", *problems, sep="\n  ", file=sys.stderr
                )
                return 1
            # Files are staged before the commit (a failed write leaves the database as it
            # was) and moved into place after it.
            tokens_doc = {
                "note": "Synthetic seed tokens for local development. Never commit this file.",
                "generated_at": result.manifest["generated_at"],
                "users": result.tokens,
            }
            for path, doc in (
                (args.tokens_file, tokens_doc),
                (args.manifest_file, result.manifest),
            ):
                staged.append((_stage_private_json(path, doc), path))
            s.commit()
        except SeedError as exc:
            s.rollback()
            for tmp, _ in staged:
                tmp.unlink(missing_ok=True)
            print(f"Seed rolled back: {exc}", file=sys.stderr)
            return 1
        except BaseException:
            s.rollback()
            for tmp, _ in staged:
                tmp.unlink(missing_ok=True)
            raise
        for tmp, path in staged:
            try:
                os.replace(tmp, path)
            except OSError as exc:
                print(
                    f"Database seeded, but {_shown(path)} could not be written ({exc}). "
                    f"Its content is in {_shown(tmp)} (0600): move it there by hand.",
                    file=sys.stderr,
                )
                return 1
        print("Seeded:", ", ".join(f"{k} {v}" for k, v in result.counts.items()))
        print(f"API tokens (one per staff user) written to {_shown(args.tokens_file)}")
        print(f"Manifest (injection payloads per order) written to {_shown(args.manifest_file)}")
        if not _git_ignored_location(args.tokens_file):
            print(
                f"Warning: {_shown(args.tokens_file)} is inside the project but not in .local/; "
                "make sure it is not committed.",
                file=sys.stderr,
            )
        return 0

    if session is not None:
        return run(session)
    with get_sessionmaker()() as s:
        return run(s)


if __name__ == "__main__":
    sys.exit(main())
