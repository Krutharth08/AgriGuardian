from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "AgriGuardian"
    app_env: str = "development"
    app_version: str = "0.1.0"

    # Either a complete connection URL (cloud: the Supabase transaction pooler, set as the DATABASE_URL
    # environment variable in the hosting dashboard) or the POSTGRES_* parts (local .env, unchanged).
    database_url: str = ""
    postgres_user: str = ""
    postgres_password: str = ""
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "agriguardian"
    supabase_url: str = ""
    supabase_anon_key: str = ""
    weather_provider: str = ""
    weather_api_key: str = ""
    satellite_provider: str = ""
    satellite_api_key: str = ""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @model_validator(mode="after")
    def _require_connection(self) -> "Settings":
        # Local runs still refuse to start without POSTGRES_USER and POSTGRES_PASSWORD. A deployment that
        # has not been given DATABASE_URL yet starts (so health, readiness and static pages work) and
        # reports the database as unavailable until the owner sets it.
        if not self.database_url and (not self.postgres_user or not self.postgres_password):
            import os

            if os.getenv("AGRIGUARDIAN_RUNTIME", "local").strip().lower() != "vercel":
                raise ValueError("Set POSTGRES_USER and POSTGRES_PASSWORD (or DATABASE_URL).")
        return self


settings = Settings()
