"""Guard against running the destructive test setup (DROP SCHEMA) on a non-test database."""

from sqlalchemy.engine import make_url


class UnsafeTestDatabase(RuntimeError):
    pass


def check_test_database_url(test_url: str, app_url: str | None) -> None:
    """Raise unless `test_url` names a `*_test` database different from the app's database."""
    test = make_url(test_url)
    if not test.database or not test.database.endswith("_test"):
        raise UnsafeTestDatabase(
            f"TEST_DATABASE_URL must name a database ending in '_test', got {test.database!r}"
        )
    if app_url:
        app = make_url(app_url)
        same_server = (test.host, test.port) == (app.host, app.port)
        if same_server and test.database == app.database:
            raise UnsafeTestDatabase("TEST_DATABASE_URL points at the application database")
