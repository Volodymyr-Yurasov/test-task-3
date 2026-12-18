import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session

from app import db as app_db
from app.config import get_settings
from app.db import get_db
from app.main import create_app
from app.models.enums import UserRole
from tests.db_safety import check_test_database_url

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def make_alembic_config(url: str) -> Config:
    """Alembic config pointed at `url` (not at the app's DATABASE_URL)."""
    cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    # ConfigParser interpolation: a literal '%' must be doubled.
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    # Keep pytest's logging setup intact.
    cfg.attributes["configure_logger"] = False
    return cfg


def _clear_db_caches() -> None:
    get_settings.cache_clear()
    app_db.get_engine.cache_clear()
    app_db.get_sessionmaker.cache_clear()


@pytest.fixture(scope="session", autouse=True)
def test_database_url() -> Iterator[str]:
    """Validate TEST_DATABASE_URL, then point the app's DATABASE_URL at it for the session.

    Any code that bypasses the fixtures (get_settings / get_engine) can only reach the test DB.
    """
    url = os.environ["TEST_DATABASE_URL"]
    original = os.environ.get("DATABASE_URL")
    check_test_database_url(url, original)
    os.environ["DATABASE_URL"] = url
    _clear_db_caches()
    yield url
    if original is None:
        os.environ.pop("DATABASE_URL", None)
    else:
        os.environ["DATABASE_URL"] = original
    _clear_db_caches()


@pytest.fixture(scope="session")
def alembic_config(test_database_url: str) -> Config:
    return make_alembic_config(test_database_url)


@pytest.fixture(scope="session")
def engine(test_database_url: str, alembic_config: Config) -> Iterator[Engine]:
    """Test DB wiped and migrated to head once per session."""
    check_test_database_url(test_database_url, None)  # re-check right before DROP SCHEMA
    eng = create_engine(test_database_url, pool_pre_ping=True)
    with eng.begin() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    command.upgrade(alembic_config, "head")
    yield eng
    eng.dispose()


@pytest.fixture
def db_session(engine: Engine) -> Iterator[Session]:
    """Session inside an outer transaction that is always rolled back.

    Code under test may call commit(): with create_savepoint it only releases a
    SAVEPOINT, so nothing ever persists between tests.
    """
    conn = engine.connect()
    outer = conn.begin()
    session = Session(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False)
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        conn.close()


@pytest.fixture
def app(db_session: Session):
    application = create_app()

    def _get_test_db() -> Iterator[Session]:
        yield db_session

    application.dependency_overrides[get_db] = _get_test_db
    return application


@pytest.fixture
def client(app) -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c


# --- Authenticated clients (step 3) -------------------------------------------------------------


def _authed_client(app, db_session: Session, role: UserRole) -> Iterator[TestClient]:
    from app.security.tokens import generate_token
    from tests.factories import make_api_token, make_user

    user = make_user(db_session, role=role)
    plaintext = generate_token()
    make_api_token(db_session, user=user, plaintext=plaintext)
    with TestClient(app, headers={"Authorization": f"Bearer {plaintext}"}) as c:
        c.user = user  # type: ignore[attr-defined]
        c.token = plaintext  # type: ignore[attr-defined]
        yield c


@pytest.fixture
def as_manager(app, db_session) -> Iterator[TestClient]:
    yield from _authed_client(app, db_session, UserRole.MANAGER)


@pytest.fixture
def as_support(app, db_session) -> Iterator[TestClient]:
    yield from _authed_client(app, db_session, UserRole.SUPPORT)


@pytest.fixture
def as_analyst(app, db_session) -> Iterator[TestClient]:
    yield from _authed_client(app, db_session, UserRole.ANALYST)


@pytest.fixture
def probe_app(app):
    from tests.probe import router

    app.include_router(router)
    return app


@pytest.fixture
def probe_client(probe_app) -> Iterator[TestClient]:
    """Anonymous client with test routes; unhandled exceptions become 500 responses."""
    with TestClient(probe_app, raise_server_exceptions=False) as c:
        yield c


# --- Real commits for concurrency tests (step 4) -----------------------------------------------


class CommittedDB:
    """Sessions that really commit on the test DB, plus an app whose requests each get their
    own session (so parallel threads run in separate transactions)."""

    def __init__(self, engine: Engine) -> None:
        from sqlalchemy.orm import sessionmaker

        self.sessionmaker = sessionmaker(bind=engine, expire_on_commit=False)
        self.app = create_app()

        def _get_db() -> Iterator[Session]:
            with self.sessionmaker() as session:
                yield session

        self.app.dependency_overrides[get_db] = _get_db

    def __call__(self) -> Session:
        return self.sessionmaker()


@pytest.fixture
def committed_db(engine: Engine, test_database_url: str) -> Iterator[CommittedDB]:
    """Real commits on the test DB; every table is truncated afterwards.

    Do not combine with `db_session` / `as_*` in the same test: those run in a rolled-back
    transaction the committed sessions cannot see.
    """
    from app.models import Base

    yield CommittedDB(engine)
    check_test_database_url(test_database_url, None)  # re-check right before TRUNCATE
    tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
    with engine.begin() as conn:
        db_name = conn.execute(text("SELECT current_database()")).scalar_one()
        assert db_name.endswith("_test"), db_name
        # Fail fast instead of hanging if a leaked connection still holds a lock.
        conn.execute(text("SET LOCAL lock_timeout = '5s'"))
        conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
