from functools import lru_cache

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_JWT_SECRET = "local-development-secret-change-me-please"
DEV_WEBHOOK_SECRET = "local-webhook-secret"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: str = "development"
    database_url: str = "sqlite:///./tasweya.db"

    jwt_secret: str = DEV_JWT_SECRET
    access_token_minutes: int = 30

    provider_base_url: str = "http://127.0.0.1:9000"
    provider_api_key: str = "local-provider-key"
    provider_timeout_seconds: float = 5.0
    webhook_secret: str = DEV_WEBHOOK_SECRET
    webhook_tolerance_seconds: int = 300

    # Contract terms with the provider: 2% + QAR 1.00 per payment, paid after 2 days.
    fee_basis_points: int = 200
    fee_fixed_minor: int = 100
    fee_tolerance_minor: int = 1
    settlement_lag_days: int = 2

    max_upload_bytes: int = 5_000_000

    @model_validator(mode="after")
    def refuse_unsafe_production_settings(self) -> "Settings":
        if self.environment == "production":
            if self.jwt_secret == DEV_JWT_SECRET or len(self.jwt_secret) < 32:
                raise ValueError("Set a private JWT_SECRET of at least 32 characters")
            if self.webhook_secret == DEV_WEBHOOK_SECRET:
                raise ValueError("Set a private WEBHOOK_SECRET")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
