import logging

from app.main import create_app


def test_deskapi_logger_configured_by_create_app():
    create_app()
    create_app()  # idempotent: no duplicate handlers
    log = logging.getLogger("deskapi")
    assert log.level == logging.INFO
    assert len([h for h in log.handlers if getattr(h, "_deskapi", False)]) == 1
    fmt = log.handlers[0].formatter._fmt
    for field in ("asctime", "levelname", "name", "message", "request_id"):
        assert f"%({field})" in fmt


def test_auth_failure_record_carries_request_id(client, caplog):
    with caplog.at_level("INFO", logger="deskapi.auth"):
        client.get("/api/v1/me", headers={"X-Request-ID": "rid-log-1"})
    recs = [r for r in caplog.records if r.name == "deskapi.auth"]
    assert recs and recs[0].request_id == "rid-log-1"


def test_request_id_dash_outside_request():
    rec = logging.getLogger("deskapi").makeRecord("deskapi", 20, "f", 1, "m", (), None)
    assert rec.request_id == "-"
