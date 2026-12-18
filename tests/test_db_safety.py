import os

import pytest

from app.config import get_settings
from app.db import get_engine
from tests.db_safety import UnsafeTestDatabase, check_test_database_url

APP = "postgresql+psycopg://u:p@db:5432/deskapi"


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://u:p@db:5432/deskapi",
        "postgresql+psycopg://u:p@db:5432/deskapi_testing",
        "postgresql+psycopg://u:p@db:5432/",
    ],
)
def test_guard_rejects_non_test_database(url: str):
    with pytest.raises(UnsafeTestDatabase):
        check_test_database_url(url, APP)


def test_guard_rejects_test_url_equal_to_app_database():
    url = "postgresql+psycopg://u:p@db:5432/deskapi_test"
    with pytest.raises(UnsafeTestDatabase):
        check_test_database_url(url, url)


def test_guard_accepts_separate_test_database():
    check_test_database_url("postgresql+psycopg://u:p@db:5432/deskapi_test", APP)
    check_test_database_url("postgresql+psycopg://u:p@db:5432/deskapi_test", None)


def test_app_settings_point_at_the_test_database(engine):
    assert os.environ["DATABASE_URL"] == os.environ["TEST_DATABASE_URL"]
    assert get_settings().database_url == os.environ["TEST_DATABASE_URL"]
    assert get_engine().url.database.endswith("_test")
