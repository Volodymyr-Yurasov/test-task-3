"""Admin CLI: `python -m app.cli <command>`.

Commands: create-user, create-token, revoke-token, deactivate-user.
Status messages go to stderr/stdout as noted; `create-token` prints only the token on stdout.
"""

import argparse
import re
import sys
from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import get_sessionmaker
from app.models import ApiToken, User
from app.models.enums import UserRole
from app.security.tokens import generate_token, hash_token

_EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


class CliError(Exception):
    pass


def _email(raw: str) -> str:
    email = raw.strip().lower()
    if not _EMAIL_RE.fullmatch(email):
        raise CliError(f"invalid email: {raw!r}")
    return email


def _find_user(session: Session, raw_email: str) -> User:
    email = _email(raw_email)
    user = session.scalars(select(User).where(User.email == email)).first()
    if user is None:
        raise CliError(f"user {email} not found")
    return user


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m app.cli")
    sub = p.add_subparsers(dest="command", required=True)
    cu = sub.add_parser("create-user", help="create a staff user")
    cu.add_argument("--email", required=True)
    cu.add_argument("--name", required=True)
    cu.add_argument("--role", required=True, choices=[r.value for r in UserRole])
    ct = sub.add_parser("create-token", help="create an API token (printed once)")
    ct.add_argument("--email", required=True)
    ct.add_argument("--name", required=True, help="label for the token, e.g. 'laptop'")
    rt = sub.add_parser("revoke-token", help="revoke token(s) by --id, or by --email and --name")
    rt.add_argument("--id", type=int)
    rt.add_argument("--email")
    rt.add_argument("--name")
    du = sub.add_parser("deactivate-user", help="deactivate a user (their tokens stop working)")
    du.add_argument("--email", required=True)
    return p


def _create_user(session: Session, args: argparse.Namespace) -> int:
    email = _email(args.email)
    name = args.name.strip()
    if not name:
        raise CliError("name must not be empty")
    if session.scalars(select(User).where(User.email == email)).first():
        raise CliError(f"user {email} already exists")
    try:
        session.add(User(email=email, full_name=name, role=args.role))
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise CliError(f"could not create user: {exc.orig}") from exc
    print(f"created user {email} ({args.role})", file=sys.stderr)
    return 0


def _create_token(session: Session, args: argparse.Namespace) -> int:
    user = _find_user(session, args.email)
    name = args.name.strip()
    if not name:
        raise CliError("name must not be empty")
    if not user.is_active:
        print(f"warning: user {user.email} is inactive; the token will not work", file=sys.stderr)
    duplicate = f"user {user.email} already has an active token named {name!r}"
    active = select(ApiToken.id).where(
        ApiToken.user_id == user.id, ApiToken.name == name, ApiToken.revoked_at.is_(None)
    )
    if session.scalars(active).first() is not None:
        raise CliError(f"{duplicate}; revoke it first or choose another name")
    plaintext = generate_token()
    try:
        session.add(ApiToken(user_id=user.id, token_hash=hash_token(plaintext), name=name))
        session.commit()
    except IntegrityError as exc:  # concurrent create with the same name
        session.rollback()
        raise CliError(duplicate) from exc
    print("token created; it is shown only once:", file=sys.stderr)
    print(plaintext)
    return 0


def _revoke_token(session: Session, args: argparse.Namespace) -> int:
    if args.id is not None:
        tokens = [t for t in [session.get(ApiToken, args.id)] if t is not None]
        label = f"id {args.id}"
    elif args.email and args.name:
        user = _find_user(session, args.email)
        name = args.name.strip()
        tokens = list(
            session.scalars(
                select(ApiToken).where(ApiToken.user_id == user.id, ApiToken.name == name)
            )
        )
        label = f"{user.email} / {name!r}"
    else:
        raise CliError("give --id, or both --email and --name")
    if not tokens:
        raise CliError(f"token {label} not found")
    active = [t for t in tokens if t.revoked_at is None]
    if not active:
        print(f"token {label} already revoked")
        return 0
    now = datetime.now(UTC)
    for t in active:
        t.revoked_at = now
    session.commit()
    print(f"revoked {len(active)} token(s): {label}")
    return 0


def _deactivate_user(session: Session, args: argparse.Namespace) -> int:
    user = _find_user(session, args.email)
    if not user.is_active:
        print(f"user {user.email} already inactive")
        return 0
    user.is_active = False
    session.commit()
    print(f"deactivated user {user.email}")
    return 0


_HANDLERS = {
    "create-user": _create_user,
    "create-token": _create_token,
    "revoke-token": _revoke_token,
    "deactivate-user": _deactivate_user,
}


def main(argv: Sequence[str] | None = None, session: Session | None = None) -> int:
    args = _parser().parse_args(argv)
    handler = _HANDLERS[args.command]
    try:
        if session is not None:
            return handler(session, args)
        with get_sessionmaker()() as s:
            return handler(s, args)
    except CliError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
