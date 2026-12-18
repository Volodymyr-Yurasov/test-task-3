from app import db


def test_engine_sets_connect_timeout(monkeypatch):
    captured = {}

    def fake_create_engine(url, **kwargs):
        captured.update(kwargs)
        return object()

    db.get_engine.cache_clear()
    monkeypatch.setattr(db, "create_engine", fake_create_engine)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@localhost/x")
    from app.config import get_settings

    get_settings.cache_clear()
    try:
        db.get_engine()
    finally:
        db.get_engine.cache_clear()
        get_settings.cache_clear()
    assert captured["connect_args"]["connect_timeout"] == 3
