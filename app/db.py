from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings


def make_engine(url: str, *, lock_timeout_ms: int) -> Engine:
    """Engine for API sessions: a request waiting on a row lock (e.g. an order being
    refunded) gives up after lock_timeout_ms with LockNotAvailable (-> 503 lock_timeout).
    Migrations use their own engine, without this limit."""
    return create_engine(
        url,
        pool_pre_ping=True,
        connect_args={"connect_timeout": 3, "options": f"-c lock_timeout={lock_timeout_ms}"},
    )


@lru_cache
def get_engine() -> Engine:
    settings = get_settings()
    return make_engine(settings.database_url, lock_timeout_ms=settings.db_lock_timeout_ms)


@lru_cache
def get_sessionmaker() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


def get_db() -> Iterator[Session]:
    with get_sessionmaker()() as session:
        yield session
