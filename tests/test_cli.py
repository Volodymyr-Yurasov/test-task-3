import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import cli
from app.models import ApiToken, User
from app.security.tokens import hash_token


def run(db, *argv):
    return cli.main(list(argv), session=db)


def test_create_user_and_token_authenticates(app, db_session, capsys):
    assert (
        cli.main(
            ["create-user", "--email", "New@Example.com", "--name", "New One", "--role", "analyst"],
            session=db_session,
        )
        == 0
    )
    user = db_session.scalars(select(User).where(User.email == "new@example.com")).one()
    assert user.role == "analyst" and user.is_active
    capsys.readouterr()

    assert (
        cli.main(
            ["create-token", "--email", "NEW@example.com", "--name", "laptop"], session=db_session
        )
        == 0
    )
    out = capsys.readouterr().out.strip()
    assert out.startswith("dk_") and "\n" not in out
    row = db_session.scalars(select(ApiToken).where(ApiToken.user_id == user.id)).one()
    assert row.token_hash == hash_token(out) and row.name == "laptop"

    with TestClient(app) as c:
        resp = c.get("/api/v1/me", headers={"Authorization": f"Bearer {out}"})
    assert resp.status_code == 200 and resp.json()["email"] == "new@example.com"


def test_create_token_unknown_user(db_session, capsys):
    assert (
        cli.main(
            ["create-token", "--email", "ghost@example.com", "--name", "x"], session=db_session
        )
        == 1
    )
    assert "not found" in capsys.readouterr().err


def test_create_user_duplicate(db_session, capsys):
    args = ["create-user", "--email", "d@example.com", "--name", "D", "--role", "support"]
    assert cli.main(args, session=db_session) == 0
    assert cli.main(args, session=db_session) == 1
    assert "already exists" in capsys.readouterr().err


def test_invalid_role_rejected(db_session):
    with pytest.raises(SystemExit):
        cli.main(
            ["create-user", "--email", "a@b.c", "--name", "A", "--role", "root"], session=db_session
        )


def _setup(app, db_session, capsys, role="support"):
    assert (
        cli.main(
            ["create-user", "--email", "u@example.com", "--name", "U", "--role", role],
            session=db_session,
        )
        == 0
    )
    assert (
        cli.main(
            ["create-token", "--email", "u@example.com", "--name", "laptop"], session=db_session
        )
        == 0
    )
    token = capsys.readouterr().out.strip()
    return token


def _me(app, token):
    with TestClient(app) as c:
        return c.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"}).status_code


def test_revoke_token_by_email_and_name(app, db_session, capsys):
    token = _setup(app, db_session, capsys)
    assert _me(app, token) == 200
    assert (
        cli.main(
            ["revoke-token", "--email", "u@example.com", "--name", "laptop"], session=db_session
        )
        == 0
    )
    assert "revoked" in capsys.readouterr().out
    assert _me(app, token) == 401
    row = db_session.scalars(select(ApiToken)).one()
    assert row.revoked_at is not None


def test_revoke_token_by_id_and_idempotent(app, db_session, capsys):
    token = _setup(app, db_session, capsys)
    tid = db_session.scalars(select(ApiToken)).one().id
    assert run(db_session, "revoke-token", "--id", str(tid)) == 0
    capsys.readouterr()
    first = db_session.scalars(select(ApiToken)).one().revoked_at
    assert run(db_session, "revoke-token", "--id", str(tid)) == 0
    assert "already revoked" in capsys.readouterr().out
    assert db_session.scalars(select(ApiToken)).one().revoked_at == first
    assert _me(app, token) == 401


def test_revoke_token_not_found_and_bad_args(db_session, capsys):
    assert run(db_session, "revoke-token", "--id", "999999") == 1
    assert "not found" in capsys.readouterr().err
    assert (
        cli.main(
            ["revoke-token", "--email", "ghost@example.com", "--name", "x"], session=db_session
        )
        == 1
    )
    assert "not found" in capsys.readouterr().err
    assert run(db_session, "revoke-token", "--email", "a@example.com") == 1  # needs --name
    assert run(db_session, "revoke-token") == 1


def test_deactivate_user(app, db_session, capsys):
    token = _setup(app, db_session, capsys)
    assert run(db_session, "deactivate-user", "--email", "U@example.com") == 0
    assert "deactivated" in capsys.readouterr().out
    assert _me(app, token) == 401
    assert run(db_session, "deactivate-user", "--email", "u@example.com") == 0
    assert "already inactive" in capsys.readouterr().out
    assert run(db_session, "deactivate-user", "--email", "ghost@example.com") == 1


def test_create_token_warns_for_inactive_user(app, db_session, capsys):
    _setup(app, db_session, capsys)
    run(db_session, "deactivate-user", "--email", "u@example.com")
    capsys.readouterr()
    assert (
        cli.main(
            ["create-token", "--email", "u@example.com", "--name", "again"], session=db_session
        )
        == 0
    )
    cap = capsys.readouterr()
    assert "inactive" in cap.err and cap.out.strip().startswith("dk_")


def test_create_user_strips_name_and_validates_email(db_session, capsys):
    assert (
        cli.main(
            [
                "create-user",
                "--email",
                " s@example.com ",
                "--name",
                "  Padded Name  ",
                "--role",
                "support",
            ],
            session=db_session,
        )
        == 0
    )
    assert (
        db_session.scalars(select(User).where(User.email == "s@example.com")).one().full_name
        == "Padded Name"
    )
    for bad in ["nope", "a@b", "a b@c.d", "@x.com", ""]:
        assert (
            cli.main(
                ["create-user", "--email", bad, "--name", "X", "--role", "support"],
                session=db_session,
            )
            == 1
        )
        assert "invalid email" in capsys.readouterr().err
    assert (
        cli.main(
            ["create-user", "--email", "ok@example.com", "--name", "   ", "--role", "support"],
            session=db_session,
        )
        == 1
    )
    assert "name" in capsys.readouterr().err
