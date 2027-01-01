"""Settings, read once from the environment (or backend/.env when developing).

Everything that changes between the Test Runner, the Evaluator and our own
deployment lives here. No other module reads environment variables.
"""

from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Every setting of the service, with a safe default for local work."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Byte City: only these two change between the Test Runner and the Evaluator.
    city_url: str = "http://localhost:12027"
    city_key: str = ""

    database_url: str = "postgresql+asyncpg://golden:golden@127.0.0.1:5440/golden"

    # Language models, tried in this order. See infrastructure/llm.
    gemini_api_key: str = ""
    groq_api_key: str = ""
    gemini_models: str = "gemini-3.5-flash-lite,gemini-3.1-flash-lite"
    llm_requests_per_minute: int = 15
    llm_timeout_seconds: float = 12.0

    # Mixed into the fingerprint of a phone number, so numbers can be compared but not read.
    fingerprint_salt: str = "golden-hour"

    # First sign-ins, created at startup when they do not exist yet.
    admin_email: str = ""
    admin_password: str = ""
    bcb_email: str = ""
    bcb_password: str = ""
    neon_email: str = ""
    neon_password: str = ""

    cookie_secure: bool = False
    session_hours: int = 12

    event_concurrency: int = Field(default=8, ge=1, le=32)

    @field_validator("database_url")
    @classmethod
    def use_async_driver(cls, url: str) -> str:
        """Hosts such as Railway hand out postgres:// URLs; we need the asyncpg driver."""
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                return "postgresql+asyncpg://" + url.removeprefix(prefix)
        return url

    def owns_login(self, email: str) -> bool:
        """Does this sign-in come from the settings? Then a restart would undo a new password."""
        first = (self.admin_email, self.bcb_email, self.neon_email)
        return email in {address.strip().lower() for address in first if address}

    @property
    def gemini_model_chain(self) -> list[str]:
        """The Gemini models to try, in order."""
        return [name.strip() for name in self.gemini_models.split(",") if name.strip()]


@lru_cache
def get_settings() -> Settings:
    """The settings, read once and then shared."""
    return Settings()
