import re

from sqlalchemy import select

from app.models import ApiToken
from app.security.tokens import generate_token, hash_token
from tests.factories import make_api_token, make_user


def test_tokens_unique_and_prefixed():
    tokens = {generate_token() for _ in range(200)}
    assert len(tokens) == 200
    assert all(t.startswith("dk_") and len(t) > 40 for t in tokens)


def test_hash_is_sha256_hex_matching_db_check():
    h = hash_token(generate_token())
    assert re.fullmatch(r"[0-9a-f]{64}", h)
    assert hash_token("abc") == hash_token("abc")
    assert hash_token("abc") != hash_token("abd")


def test_plaintext_never_stored(db_session):
    plaintext = generate_token()
    user = make_user(db_session)
    make_api_token(db_session, user=user, plaintext=plaintext)
    row = db_session.scalars(select(ApiToken).where(ApiToken.user_id == user.id)).one()
    assert row.token_hash == hash_token(plaintext)
    assert plaintext not in (row.token_hash, row.name)
