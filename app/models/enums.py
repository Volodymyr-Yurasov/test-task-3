from enum import StrEnum


class UserRole(StrEnum):
    MANAGER = "manager"
    SUPPORT = "support"
    ANALYST = "analyst"


class PromoKind(StrEnum):
    PERCENT = "percent"
    FIXED = "fixed"


class OrderStatus(StrEnum):
    PENDING = "pending"
    PAID = "paid"
    PARTIALLY_REFUNDED = "partially_refunded"
    REFUNDED = "refunded"
    CANCELLED = "cancelled"


class PaymentStatus(StrEnum):
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class RefundStatus(StrEnum):
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class RequestSource(StrEnum):
    """Client that issued a request (X-DeskAPI-Client). A label, not a security boundary."""

    API = "api"
    MCP = "mcp"


class AuditSource(StrEnum):
    """Who caused an audited change: a client request or the system (e.g. expiry job)."""

    API = "api"
    MCP = "mcp"
    SYSTEM = "system"


class ReservationStatus(StrEnum):
    ACTIVE = "active"
    CONVERTED = "converted"
    RELEASED = "released"
    EXPIRED = "expired"


class EmailKind(StrEnum):
    RECEIPT = "receipt"


CURRENCY_EUR = "EUR"
