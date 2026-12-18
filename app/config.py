from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore")

    database_url: str
    # API sessions stop waiting for a row lock after this long (503 lock_timeout).
    db_lock_timeout_ms: int = 5000


@lru_cache
def get_settings() -> Settings:
    return Settings()
