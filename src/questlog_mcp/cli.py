"""Command line:

    questlog-mcp                 run the MCP server (what Claude starts)
    questlog-mcp setup           store your Twitch/IGDB credentials in the OS keyring
    questlog-mcp setup --show    show which credentials are stored (masked)
    questlog-mcp setup --reset   remove them from the keyring
    questlog-mcp check           test every data source live
"""

import argparse
import asyncio
import getpass
import logging
import sys

from . import __version__
from .cache import TTLCache
from .config import Settings
from .context import AppContext
from .credentials import (
    SECRETS,
    delete_secret,
    get_secret,
    keyring_available,
    keyring_backend_name,
    mask,
    set_secret,
)
from .http import make_client
from .igdb import IGDBClient

TWITCH_CONSOLE = "https://dev.twitch.tv/console/apps"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="questlog-mcp", description="QuestLog MCP server for gamers")
    parser.add_argument("--version", action="version", version=f"questlog-mcp {__version__}")
    sub = parser.add_subparsers(dest="command")
    setup = sub.add_parser("setup", help="store credentials in the OS keyring")
    group = setup.add_mutually_exclusive_group()
    group.add_argument("--show", action="store_true", help="show stored credentials (masked)")
    group.add_argument("--reset", action="store_true", help="remove stored credentials")
    sub.add_parser("check", help="test every data source live")
    args = parser.parse_args(argv)

    if args.command == "setup":
        sys.exit(run_setup(show=args.show, reset=args.reset))
    if args.command == "check":
        sys.exit(asyncio.run(run_check()))
    run_server()


def run_server() -> None:
    # stdout belongs to the MCP protocol: log to stderr only.
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")
    from .server import build_server

    build_server().run()


# ---------- setup ----------

def run_setup(*, show: bool = False, reset: bool = False) -> int:
    settings = Settings()

    if show:
        for name, label in SECRETS.items():
            value, source = get_secret(name, settings)
            print(f"{label}: {mask(value)}  [{source}]")
        return 0

    if reset:
        for name, label in SECRETS.items():
            removed = delete_secret(name)
            print(f"{label}: {'removed from keyring' if removed else 'was not in keyring'}")
        print("Values in .env (if any) are untouched.")
        return 0

    if not keyring_available():
        print("No secure credential store was found on this system.")
        print("Put TWITCH_CLIENT_ID and TWITCH_CLIENT_SECRET in the .env file instead (see .env.example).")
        return 1

    print("QuestLog setup: IGDB credentials (free, via a Twitch developer app)\n")
    print(f"  1. Sign in at {TWITCH_CONSOLE} (your Twitch account needs two-factor authentication).")
    print("  2. Register Your Application: any name, OAuth Redirect URL http://localhost,")
    print("     category 'Application Integration', client type 'Confidential'.")
    print("  3. Open the app, copy the Client ID, click 'New Secret' and copy the secret.\n")

    current_id, _ = get_secret("twitch_client_id", settings)
    prompt = f"Twitch Client ID [{mask(current_id)}, Enter to keep]: " if current_id else "Twitch Client ID: "
    client_id = input(prompt).strip() or (current_id or "")
    secret = getpass.getpass("Twitch Client Secret (input hidden): ").strip()
    if not client_id or not secret:
        print("Both values are needed. Nothing was saved.")
        return 1

    print("Checking them with Twitch and IGDB...")
    try:
        name = asyncio.run(_validate(client_id, secret, settings))
    except Exception as exc:
        print(f"That didn't work: {exc}\nNothing was saved.")
        return 1

    set_secret("twitch_client_id", client_id)
    set_secret("twitch_client_secret", secret)
    print(f"Works (IGDB answered with '{name}').")
    print(f"Saved to the OS keyring ({keyring_backend_name()}), service name 'questlog-mcp'.")
    if settings.twitch_client_id or settings.twitch_client_secret:
        print("Note: .env also has Twitch values. The keyring wins; you can delete them from .env.")
    print("Restart Claude so the server picks up the new credentials.")
    return 0


async def _validate(client_id: str, secret: str, settings: Settings) -> str:
    async with make_client(settings.http_timeout) as http:
        igdb = IGDBClient(http, client_id, secret, TTLCache())
        games = await igdb.query("games", "fields name; where total_rating_count > 1000; limit 1;")
        return games[0]["name"] if games else "no games?"


# ---------- check ----------

async def run_check() -> int:
    settings = Settings()
    ctx = AppContext(settings, TTLCache())
    failures = 0

    async def step(label: str, coro) -> None:  # type: ignore[no-untyped-def]
        nonlocal failures
        try:
            detail = await coro
        except Exception as exc:
            failures += 1
            message = str(exc)
            print(f"[FAIL] {message if message.startswith(label) else f'{label}: {message}'}")
        else:
            print(f"[ OK ] {label}: {detail}")

    print(f"QuestLog {__version__} check\n")
    enabled, ignored = settings.module_names()
    print(f"Modules: {', '.join(enabled)}" + (f" (ignored: {', '.join(ignored)})" if ignored else ""))
    cid, cid_src = get_secret("twitch_client_id", settings)
    sec, sec_src = get_secret("twitch_client_secret", settings)
    print(f"Twitch Client ID: {mask(cid)} [{cid_src}]   Secret: {mask(sec)} [{sec_src}]\n")

    try:
        if cid and sec:
            igdb = ctx.igdb()

            async def igdb_check() -> str:
                await igdb.get_token()
                games = await igdb.upcoming(now=ctx.clock(), days=60, limit=3)
                return "upcoming: " + (", ".join(g["name"] for g in games) or "none found")

            await step("IGDB", igdb_check())
        else:
            print("[SKIP] IGDB: no credentials yet. Run `uv run questlog-mcp setup`.")

        from . import freegames

        async def gp() -> str:
            games = await freegames.fetch_gamerpower(ctx.http, None)
            detail = f"{len(games)} free games listed"
            if games and "gamerpower.com/open/" in games[0].url:
                direct = await freegames.resolve_claim_url(ctx.http, games[0].url)
                detail += "; direct claim links " + (
                    "work" if direct != games[0].url else "unavailable, GamerPower links are used"
                )
            return detail

        async def epic() -> str:
            games = await freegames.fetch_epic(ctx.http, settings.epic_feed_country, ctx.clock())
            now = [g.title for g in games if g.status == "now"]
            soon = [g.title for g in games if g.status == "upcoming"]
            return f"free now: {', '.join(now) or 'none'}; upcoming: {', '.join(soon) or 'none'}"

        await step("GamerPower", gp())
        await step("Epic Games Store", epic())

        if "library" in enabled:
            from .prices import money

            async def cheapshark() -> str:
                match = await ctx.prices().find("Hades")
                if not match:
                    return "reachable, but no result for 'Hades'"
                game = (await ctx.prices().games([str(match["gameID"])])).get(str(match["gameID"]))
                best = game.best if game else None
                return f"Hades best deal {money(best.price, 'USD')} at {best.store}" if best else "Hades: no deals"

            async def steam() -> str:
                price = (await ctx.prices().steam_prices([1145360])).get(1145360)
                if not price:
                    return f"reachable, but no Hades price for {settings.country}"
                return f"Hades costs {price.final_text} in {settings.country}"

            async def database() -> str:
                db = ctx.db()
                return (f"{len(db.wishlist())} games on your wishlist, {len(db.log_entries())} in your "
                        f"game log ({settings.db_path})")

            print(f"\nLibrary: country {settings.country}, currency {settings.currency or 'unknown'}")
            await step("CheapShark", cheapshark())
            await step("Steam", steam())
            await step("Database", database())
    finally:
        await ctx.aclose()

    print("\nAll good." if not failures else f"\n{failures} check(s) failed.")
    return 1 if failures else 0
