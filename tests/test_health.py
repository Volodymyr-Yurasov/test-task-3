from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.db import get_db


def test_health_ok(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "db": "ok"}


def test_health_degraded_when_db_unreachable(app, client):
    # Nothing listens on port 1: connection is refused immediately.
    bad_engine = create_engine(
        "postgresql+psycopg://u:p@127.0.0.1:1/none", connect_args={"connect_timeout": 1}
    )
    factory = sessionmaker(bind=bad_engine)

    def _bad_db() -> Iterator[Session]:
        with factory() as session:
            yield session

    app.dependency_overrides[get_db] = _bad_db
    resp = client.get("/health")
    assert resp.status_code == 503
    assert resp.json() == {"status": "degraded", "db": "unavailable"}
    text = resp.text.lower()
    assert "traceback" not in text
    assert "psycopg" not in text
    assert "127.0.0.1" not in text
