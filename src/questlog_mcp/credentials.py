"""Secret storage: OS keyring first, then .env / environment variables.

On Windows the keyring is Windows Credential Manager, which encrypts entries
with your Windows login. Nothing secret is written to the project folder.
"""

import keyring
from keyring.backends import fail
from pydantic import SecretStr

from .config import Settings

SERVICE = "questlog-mcp"

# keyring entry name -> human label
SECRETS: dict[str, str] = {
    "twitch_client_id": "Twitch Client ID",
    "twitch_client_secret": "Twitch Client Secret",
    "steam_api_key": "Steam Web API key",
    "steam_id": "Steam ID",
}
# Which secrets belong to which `questlog-mcp setup <service>`
SERVICES: dict[str, tuple[str, ...]] = {
    "twitch": ("twitch_client_id", "twitch_client_secret"),
    "steam": ("steam_api_key", "steam_id"),
}


def keyring_available() -> bool:
    """True if a real (encrypted, persistent) keyring backend exists."""
    try:
        backend = keyring.get_keyring()
    except Exception:
        return False
    return not isinstance(backend, fail.Keyring) and getattr(backend, "priority", 1) > 0


def keyring_backend_name() -> str:
    try:
        return type(keyring.get_keyring()).__module__.split(".")[-1]
    except Exception:
        return "unknown"


def get_secret(name: str, settings: Settings) -> tuple[str | None, str]:
    """Return (value, source). Source is "keyring", ".env/environment" or "missing"."""
    try:
        value = keyring.get_password(SERVICE, name)
    except Exception:
        value = None
    if value:
        return value.strip(), "keyring"

    raw = getattr(settings, name, None)
    if isinstance(raw, SecretStr):
        raw = raw.get_secret_value()
    if raw and raw.strip():
        return raw.strip(), ".env/environment"
    return None, "missing"


def set_secret(name: str, value: str) -> None:
    keyring.set_password(SERVICE, name, value)


def delete_secret(name: str) -> bool:
    """Remove a secret from the keyring. Returns False if it wasn't there."""
    try:
        keyring.delete_password(SERVICE, name)
    except keyring.errors.PasswordDeleteError:
        return False
    return True


def mask(value: str | None) -> str:
    if not value:
        return "(not set)"
    if len(value) <= 6:
        return "*" * len(value)
    return f"{value[:4]}...{value[-2:]} ({len(value)} chars)"
