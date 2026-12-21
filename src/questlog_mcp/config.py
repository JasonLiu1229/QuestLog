"""Settings read from environment variables and the project's .env file.

Secrets (the Twitch Client ID and Secret) should live in the OS keyring
(`questlog-mcp setup`); the .env values are only a fallback.
"""

import os
import sys
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# src/questlog_mcp/config.py -> project root
PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Modules that exist in this version. "core" is always on.
AVAILABLE_MODULES: tuple[str, ...] = ("core", "library", "taste", "backlog", "steam")
# Modules on the roadmap, so a config that names them gets a friendly warning.
PLANNED_MODULES: tuple[str, ...] = ()

EURO_COUNTRIES = {
    "AT", "BE", "CY", "DE", "EE", "ES", "FI", "FR", "GR", "HR", "IE", "IT",
    "LT", "LU", "LV", "MT", "NL", "PT", "SI", "SK",
}
OTHER_CURRENCIES = {
    "US": "USD", "GB": "GBP", "CA": "CAD", "AU": "AUD", "NZ": "NZD", "CH": "CHF",
    "SE": "SEK", "NO": "NOK", "DK": "DKK", "PL": "PLN", "CZ": "CZK", "BR": "BRL",
    "JP": "JPY", "KR": "KRW", "MX": "MXN", "IN": "INR", "TR": "USD",
}


def default_data_dir() -> Path:
    """Where QuestLog keeps your wishlist: outside the project, so it's never in git."""
    if sys.platform == "win32" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "QuestLog"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "QuestLog"
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "questlog"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    twitch_client_id: str | None = None
    twitch_client_secret: SecretStr | None = None
    steam_api_key: SecretStr | None = None
    steam_id: str | None = None

    # Steam import: games with at least this many hours count as "liked",
    # games with less than this many count as "tried" (they don't shape your taste).
    questlog_steam_liked_hours: float = Field(default=20.0, gt=0, le=10_000)
    questlog_steam_tried_hours: float = Field(default=2.0, ge=0, le=1_000)

    # Comma-separated list, e.g. "core,library,taste,backlog". Core is always enabled.
    questlog_modules: str = "core,library,taste"

    # Your country: decides Steam prices/currency and Epic's free-games feed.
    questlog_country: str = Field(default="US", pattern=r"^[A-Za-z]{2}$")
    # Optional override for Epic only (older setting).
    epic_country: str | None = Field(default=None, pattern=r"^[A-Za-z]{2}$")

    # Where the wishlist database lives. Default: see default_data_dir().
    questlog_db_path: Path | None = None

    http_timeout: float = Field(default=20.0, gt=0, le=120)

    @field_validator("questlog_country", "epic_country")
    @classmethod
    def _upper(cls, v: str | None) -> str | None:
        return v.upper() if v else v

    @property
    def country(self) -> str:
        return self.questlog_country

    @property
    def epic_feed_country(self) -> str:
        return self.epic_country or self.questlog_country

    @property
    def currency(self) -> str | None:
        """Currency of your country, used for target prices. None if unknown."""
        if self.country in EURO_COUNTRIES:
            return "EUR"
        return OTHER_CURRENCIES.get(self.country)

    @property
    def db_path(self) -> Path:
        return self.questlog_db_path or default_data_dir() / "questlog.db"

    def module_names(self) -> tuple[list[str], list[str]]:
        """Return (enabled, ignored) module names. Core is always first."""
        wanted = [m.strip().lower() for m in self.questlog_modules.split(",") if m.strip()]
        enabled: list[str] = ["core"]
        ignored: list[str] = []
        for name in dict.fromkeys(wanted):
            if name == "core":
                continue
            (enabled if name in AVAILABLE_MODULES else ignored).append(name)
        return enabled, ignored
