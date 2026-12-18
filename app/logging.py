"""Logging setup: `deskapi.*` loggers at INFO, every record carries the current request id."""

import logging
from contextvars import ContextVar

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")

FORMAT = "%(asctime)s %(levelname)s %(name)s [%(request_id)s] %(message)s"
_factory_installed = False


def _install_record_factory() -> None:
    global _factory_installed
    if _factory_installed:
        return
    previous = logging.getLogRecordFactory()

    def factory(*args, **kwargs):
        record = previous(*args, **kwargs)
        record.request_id = request_id_var.get()
        return record

    logging.setLogRecordFactory(factory)
    _factory_installed = True


def configure_logging() -> None:
    """Idempotent. Records are stamped via a record factory so every handler (and test
    capture) sees `request_id`."""
    _install_record_factory()
    log = logging.getLogger("deskapi")
    log.setLevel(logging.INFO)
    if not any(getattr(h, "_deskapi", False) for h in log.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter(FORMAT))
        handler._deskapi = True  # type: ignore[attr-defined]
        log.addHandler(handler)
