"""Settings read from environment variables and the project's .env file.

Secrets (the Twitch Client ID and Secret) should live in the OS keyring
(`questlog-mcp setup`); the .env values are only a fallback.
"""

from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# src/questlog_mcp/config.py -> project root
PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Modules that exist in this version. "core" is always on.
AVAILABLE_MODULES: tuple[str, ...] = ("core",)
# Modules on the roadmap, so a config that names them gets a friendly warning.
PLANNED_MODULES: tuple[str, ...] = ("library", "backlog", "steam")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    twitch_client_id: str | None = None
    twitch_client_secret: SecretStr | None = None

    # Comma-separated list, e.g. "core,library,steam". Core is always enabled.
    questlog_modules: str = "core"

    # Two-letter country code used for the Epic free-games feed.
    epic_country: str = Field(default="US", pattern=r"^[A-Za-z]{2}$")

    http_timeout: float = Field(default=20.0, gt=0, le=120)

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
