# DeskAPI architecture

How the code is organised, how a request flows through it, and what each class is for.
Design decisions and their reasons are in [`PLAN.md`](PLAN.md). This document describes the
code as it is.

Diagrams are Mermaid. They render on GitHub and in VS Code's Markdown preview.

## 1. Layers

```mermaid
flowchart TB
    client["Client: curl, Swagger UI, deskapi-mcp"]
    subgraph app["app/ (FastAPI)"]
        mw["context.py<br/>RequestContextMiddleware<br/>(X-Request-ID, X-DeskAPI-Client)"]
        auth["auth.py<br/>current_user, require_role,<br/>RequestContext"]
        api["api/v1/*.py<br/>routers: HTTP only"]
        schemas["schemas/*.py<br/>Pydantic request / response"]
        services["services/*.py<br/>business rules, transactions,<br/>row locks, audit"]
        pricing["services/pricing.py<br/>pure functions, no DB"]
        models["models/*.py<br/>SQLAlchemy tables + CHECKs"]
        errors["errors.py<br/>APIError, uniform error JSON"]
    end
    db[("PostgreSQL 16")]
    mig["migrations/ (Alembic)"]
    cli["cli.py, jobs.py, scripts/seed.py"]

    client --> mw --> auth --> api
    api --> schemas
    api --> services
    services --> pricing
    services --> models --> db
    mig --> db
    cli --> services
    cli --> models
    services -. raise .-> errors
```

| Layer | Folder | Responsibility | Rule |
|---|---|---|---|
| Middleware | `app/context.py` | Reads or generates `X-Request-ID`, parses `X-DeskAPI-Client`, echoes the id back | No DB |
| Auth | `app/auth.py` | Bearer token → `ApiToken` → `User`; role checks; `RequestContext` | Applied to the whole `/api/v1` router, so no route can forget it |
| Routers | `app/api/v1/` | Path, query and body parameters, status codes, role dependency | No business logic; one call into a service |
| Schemas | `app/schemas/` | Validate input (strict ints, length limits, `DbSafeStr`), shape output | Input validation only, no DB |
| Services | `app/services/` | Rules, transactions, locks, audit rows | All state changes live here |
| Pricing | `app/services/pricing.py` | Price an order and explain each step | Pure: same input, same output, no DB |
| Models | `app/models/` | Tables, relationships, CHECK constraints | The DB is the last line of defence (e.g. no over-refund) |
| Errors | `app/errors.py` | `APIError` and handlers → `{"error": {code, message, hint, details}}` | Every error has a machine code and a human hint |
| Tooling | `app/cli.py`, `app/jobs.py`, `scripts/seed.py` | Users and tokens, reservation expiry, demo data | Reuse the services and the pricing code |

## 2. Folder map

```text
deskapi/
├── app/
│   ├── main.py            create_app(): routers, middleware, error handlers, /health
│   ├── config.py          Settings (DATABASE_URL, lock timeout) from env
│   ├── db.py              engine (lock_timeout per connection), sessionmaker, get_db
│   ├── auth.py            token → user, require_role, RequestContext
│   ├── context.py         request id + client label middleware
│   ├── errors.py          APIError + exception handlers
│   ├── logging.py         text logs, each line stamped with the request id
│   ├── cli.py             create-user / create-token / revoke-token / deactivate-user
│   ├── jobs.py            expire-reservations (cron)
│   ├── security/tokens.py generate_token (dk_…), hash_token (sha256)
│   ├── models/            SQLAlchemy models (section 3)
│   ├── schemas/           Pydantic models per area
│   ├── services/          one module per area (section 4)
│   └── api/v1/            one router per area
├── migrations/versions/   0001 … 0006 (rerunnable, safe on large tables)
├── policies/refunds.md    refund policy served by /api/v1/policies/refunds
├── scripts/               seed.py, injections.py
├── tests/                 pytest: unit, API, concurrency, migrations
└── docs/                  PLAN.md, ARCHITECTURE.md
```

## 3. Data model

### 3.1 Class diagram (ORM models)

All ids are `BIGINT` identity columns, money is integer **cents** (`BIGINT`, EUR only), and
timestamps are `timestamptz` set by the database clock.

```mermaid
classDiagram
    direction LR

    class User {
        id
        email (unique, lowercase)
        full_name
        role: manager | support | analyst
        is_active
        created_at
    }
    class ApiToken {
        id
        user_id → User
        token_hash: sha256 hex (unique)
        name
        last_used_at
        revoked_at
    }
    class Product {
        id
        sku (unique)
        name
        unit_price_cents (net)
        stock
        is_active
    }
    class PromoCode {
        id
        code (unique, A-Z 0-9 _ -, 3-32 chars)
        kind: percent | fixed
        percent_bp | amount_cents
        min_order_cents
        valid_from, valid_to
        max_uses, used_count
        is_active
        created_by_user_id → User
    }
    class Order {
        id
        number: DA-000123 (unique)
        status
        customer_email, customer_name
        customer_comment (untrusted text)
        promo_code_id → PromoCode
        subtotal_cents, discount_cents
        shipping_cents, tax_cents
        shipping_tax_cents, total_cents
        refunded_cents
        price_breakdown: JSONB
        created_at, updated_at, paid_at
    }
    class OrderItem {
        id
        order_id → Order
        product_id → Product
        sku, name, unit_price_cents (snapshot)
        quantity
        line_total_cents
        discount_cents, tax_cents
        total_cents (refundable)
        refunded_quantity
    }
    class Payment {
        id
        order_id → Order
        provider: mock
        provider_ref (unique)
        amount_cents
        status: pending | succeeded | failed
    }
    class Refund {
        id
        order_id → Order
        payment_id → Payment (same order)
        amount_cents
        shipping_refund_cents
        reason
        status
        created_by_user_id → User
        source: api | mcp
        idempotency_key, request_fingerprint
        request_id
    }
    class RefundItem {
        id
        refund_id → Refund
        order_item_id → OrderItem
        quantity
        amount_cents
    }
    class Reservation {
        id
        product_id → Product
        quantity
        status: active | released | expired | converted
        expires_at
        order_id → Order (nullable)
        created_by_user_id → User
    }
    class AuditLog {
        id
        actor_user_id → User (null = system)
        action: e.g. refund.created
        entity_type, entity_id
        source: api | mcp | system
        request_id
        payload: JSONB
        created_at
    }
    class EmailOutbox {
        id
        order_id → Order
        kind: receipt
        to_email
        created_at
    }

    User "1" --> "*" ApiToken : tokens
    User "1" --> "*" PromoCode : created
    PromoCode "0..1" <-- "*" Order : used by
    Order "1" *-- "1..*" OrderItem : items
    Product "1" <-- "*" OrderItem : snapshot of
    Order "1" *-- "*" Payment : payments
    Order "1" *-- "*" Refund : refunds
    Payment "1" <-- "*" Refund : refunds against
    Refund "1" *-- "*" RefundItem : items
    OrderItem "1" <-- "*" RefundItem : refunds units of
    Product "1" <-- "*" Reservation : holds
    User "1" <-- "*" Refund : created by
    User "1" <-- "*" Reservation : created by
    User "0..1" <-- "*" AuditLog : actor
    Order "1" <-- "*" EmailOutbox : receipts
```

### 3.2 What each model is for

| Model | Purpose | Key invariants (DB CHECKs unless noted) |
|---|---|---|
| `User` | Staff member. Customers are not users; they are fields on the order | email lowercase; role in enum |
| `ApiToken` | Bearer credential. Plaintext `dk_` + 43 chars is shown once; only `sha256` is stored | hash is 64 hex; revoked tokens fail with 401 |
| `Product` | Catalogue item with net price and stock | price ≥ 0, stock ≥ 0 |
| `PromoCode` | Discount: percent (basis points, 1000 = 10%) or fixed cents | exactly one of `percent_bp` / `amount_cents`; `used_count ≤ max_uses`; `valid_to > valid_from` |
| `Order` | Customer order with every amount frozen at creation and an explained `price_breakdown` | `total = subtotal − discount + shipping + tax`; `refunded_cents ≤ total_cents` |
| `OrderItem` | Line with a snapshot of sku/name/price and its share of discount and VAT | `line_total = price × qty`; `total = line_total − discount + tax`; `refunded_quantity ≤ quantity` |
| `Payment` | One attempt through the mock gateway; retries after failure allowed | at most **one succeeded** payment per order (partial unique index) |
| `Refund` | Money returned. Idempotent per user + key | `shipping ≤ amount`; key needs a fingerprint; payment must belong to the same order (composite FK) |
| `RefundItem` | Units of one line in one refund | — |
| `Reservation` | Temporary stock hold; never changes `stock` | `converted` requires an order |
| `AuditLog` | Append-only trail of every change (and of denied refunds) | source in api/mcp/system |
| `EmailOutbox` | Queued e-mails (receipt resends); no mail is actually sent | — |

### 3.3 State machines

```mermaid
stateDiagram-v2
    [*] --> pending : POST /orders
    pending --> pending : payment declined (402)
    pending --> paid : POST /orders/:id/pay
    pending --> cancelled : (seed history only, no endpoint)
    paid --> partially_refunded : refund of some units
    paid --> refunded : refund of everything
    partially_refunded --> partially_refunded : another partial refund
    partially_refunded --> refunded : refund of the remaining units (+ shipping)
    refunded --> [*]
    cancelled --> [*]
```

```mermaid
stateDiagram-v2
    [*] --> active : POST /reservations (stock check under row lock)
    active --> released : POST /reservations/:id/release
    active --> expired : python -m app.jobs expire-reservations
    note right of active
        "Effective" status: an active row past
        expires_at is reported as expired and
        no longer holds stock, even before the job runs.
    end note
```

## 4. Services and logic

### 4.1 Request flow

Every `/api/v1` request goes through the same chain. Example: a support agent refunds one line.

```mermaid
sequenceDiagram
    autonumber
    actor C as Client
    participant M as RequestContextMiddleware
    participant A as auth.current_user
    participant R as refunds router
    participant G as refund_role_guard
    participant S as services.refunds
    participant DB as PostgreSQL

    C->>M: POST /api/v1/orders/42/refunds<br/>Authorization, Idempotency-Key, X-DeskAPI-Client: mcp
    M->>M: request_id = header or new uuid
    M->>A: call
    A->>DB: SELECT token by sha256(token)
    A-->>R: User (else 401)
    R->>G: role support|manager? (else 403 + refund.denied audit)
    R->>R: validate body (RefundRequest), 422 on error
    R->>S: create_refund(ctx, order_id, data, dry_run, key)
    S->>DB: SELECT order FOR UPDATE (lock_timeout 5s → 503)
    S->>DB: existing refund with this user+key? → replay or 409
    S->>S: plan_refund: unit shares, shipping on last refund
    S->>S: support limit 200 EUR (else 403 + audit)
    S->>DB: INSERT refund, items; UPDATE refunded_cents, refunded_quantity
    S->>DB: INSERT audit_log refund.created
    S->>DB: COMMIT
    S-->>C: 201 refund JSON, replayed=false, X-Request-ID
```

### 4.2 Service modules

| Module | Main functions | What it does |
|---|---|---|
| `pricing.py` | `price_order(lines, promo) → PriceResult`, `allocate`, `format_eur` | Pure pricing: line totals → promo → shipping (4.90, free from 50.00 after discount) → VAT 20% → total. Half-up rounding, largest-remainder allocation of discount and VAT across lines. Builds `breakdown` with a sentence per step |
| `orders.py` | `create_order`, `get_order_detail`, `get_price_breakdown`, `search_orders`, `lock_order`, `build_order` | Validates products and promo (locks the promo row and increments `used_count`), prices, stores, audits `order.created`. Search uses keyset pagination |
| `payments.py` | `pay_order` | Locks the order, creates a mock payment; success sets `paid`/`paid_at`, a decline is committed and then raised as 402 |
| `refunds.py` | `create_refund`, `plan_refund`, `unit_share`, `request_fingerprint`, `record_denial`, `list_refunds` | The most complex area (4.3) |
| `promo_codes.py` | `create_promo_code`, `list_promo_codes` | Manager only; 409 on a duplicate code |
| `reservations.py` | `create_reservation`, `release_reservation`, `list_reservations`, `expire_due`, `held_quantity` | Stock check under a product row lock: available = stock − active holds |
| `receipts.py` | `resend_receipt` | Paid orders only; at most once per 5 minutes (429 + `Retry-After`); writes `EmailOutbox` |
| `reports.py` | `sales_report` | Cash basis: orders by `paid_at`, refunds by refund date; by day, top products, promo usage |
| `audit.py` | `record`, `record_system` | Adds an audit row inside the caller's transaction (actor, source, request id, token id) |
| `audit_queries.py` | `list_audit_log`, `order_history` | Filtered audit list; an order's timeline |
| `products.py`, `policies.py`, `cursor.py` | list products with `available`; load `policies/*.md`; opaque base64 cursors | |

### 4.3 Value classes in services

```mermaid
classDiagram
    direction LR
    class PriceLine {
        product_id
        sku
        name
        unit_price_cents
        quantity
    }
    class Promo {
        code
        kind
        percent_bp
        amount_cents
        min_order_cents
    }
    class PricedLine {
        line_total_cents
        discount_cents
        tax_cents
        total_cents
    }
    class PriceResult {
        lines: PricedLine[]
        subtotal_cents
        discount_cents
        shipping_cents
        tax_cents
        shipping_tax_cents
        total_cents
        breakdown: dict
    }
    class RefundPlan {
        kind: full | items
        lines: PlannedLine[]
        shipping_refund_cents
        amount_cents
        order_status_after
        remaining_refundable_cents
    }
    class PlannedLine {
        item: OrderItem
        quantity
        amount_cents
    }
    class RequestContext {
        user: User
        source: api | mcp
        request_id
        token_id
    }
    class APIError {
        status_code
        code
        message
        hint
        details
        headers
    }
    PriceLine --> PricedLine : price_order()
    Promo --> PriceResult : price_order()
    PriceResult *-- PricedLine
    RefundPlan *-- PlannedLine
```

- **`RequestContext`** is passed to every service that changes state. It records *who*
  (user and token), *through what* (`api` or `mcp`) and *which request*. All three end up in
  `AuditLog`.
- **`APIError`** is the only exception services raise for business problems. The handlers
  in `errors.py` turn it into `{"error": {"code", "message", "hint", "details"}}`. The `code` is
  stable for programs, for example the MCP server; the `hint` says what to do next.

### 4.4 Refund rules (`services/refunds.py`)

1. **Who:** analysts are refused before anything else (403, and the attempt is audited as
   `refund.denied`). Support may refund at most **200.00 EUR per refund**; managers have no
   limit.
2. **What:** no `items` means everything still refundable. `items` means those lines and units.
   The client never sends an amount; the server computes it.
3. **How much per unit:** each line's `total_cents` is split across its units so the shares add
   up exactly:
   `share(k units, a already refunded) = ⌊T·(a+k)/Q⌋ − ⌊T·a/Q⌋`.
4. **Shipping:** shipping and its VAT are refunded only by the refund that leaves no units.
5. **Safety:**
   - The order row is locked (`FOR UPDATE`, 5 s lock timeout → 503).
   - `refunded_cents` and `refunded_quantity` are incremented atomically.
   - DB CHECKs (`refunded_cents ≤ total_cents`, `refunded_quantity ≤ quantity`) stop an
     over-refund even if the code had a bug.
6. **Dry run:** `?dry_run=true` runs the same checks under the same lock and returns the plan
   with `status: preview`, writing nothing.
7. **Idempotency:** `Idempotency-Key` is unique per user. The same key with the same request
   (sha256 fingerprint) returns the original refund with `replayed: true`. The same key with a
   different request gives 409 `idempotency_key_reused`.

### 4.5 Concurrency

| Race | Protection |
|---|---|
| Two refunds of the same order | Order row lock + atomic increments + CHECK constraints |
| Two payments of the same order | Order row lock + partial unique index (one succeeded payment) |
| Two orders using the last promo use | Promo row lock + `used_count ≤ max_uses` CHECK |
| Two reservations of the last unit | Product row lock while computing `available` |
| Two receipt resends | Order row lock + the 5-minute check uses the DB clock |
| A lock held for too long | `lock_timeout = 5s` per connection → 503 `lock_timeout`, retry |

The tests in `tests/test_*_concurrency.py` run these races with real threads and commits. Each
one was checked by removing the lock and watching the test fail.

## 5. Cross-cutting pieces

- **Pagination:** keyset (`created_at, id`) with opaque base64 cursors (`cursor.py`). There is
  no `OFFSET`, so pages stay fast on large tables.
- **Input hardening:** `DbSafeStr` rejects NUL bytes and lone surrogates, which PostgreSQL
  cannot store. Money ints are strict, so `"1"`, `1.0` and `true` are rejected.
- **Migrations:** large-table pattern: constant default, then `CHECK … NOT VALID`, then
  batched backfill, then `VALIDATE`. Indexes are built `CONCURRENTLY` and rebuilt if left
  invalid. Every migration can be rerun safely.
- **Seed (`scripts/seed.py`):** `generate()` is a pure, deterministic spec; `write()` uses the
  same pricing and refund-share functions as the API; `verify()` checks every invariant before
  commit. Prompt-injection payloads from `scripts/injections.py` are planted in customer text
  so agents can be tested.

## 6. Tests

| Kind | Examples |
|---|---|
| Unit | `test_pricing.py` (rounding, allocation), `test_refund_amounts.py` |
| API | `test_orders_api.py`, `test_refunds.py`, `test_reports_api.py`, … |
| Permissions | `test_permissions_matrix.py` (every route × role), `test_router_auth.py` |
| Concurrency | `test_refund_concurrency.py`, `test_promo_concurrency.py`, `test_reservation_concurrency.py`, `test_receipt_concurrency.py` |
| DB | `test_constraints.py`, `test_migration_000N.py`, `test_migration_rerun.py` |
| Seed | `test_seed.py` (determinism, invariants, tokens, reset guard) |

Most tests run inside a transaction that is rolled back (`db_session`). Concurrency tests use
`committed_db`, which really commits and truncates afterwards, and only on a database whose
name ends in `_test`.
