"""Turn data into short, readable text for Claude."""

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from .freegames import FreeGame
from .igdb import GAME_TYPE_LABELS, Filter, release_info

SUMMARY_CHARS = 220


def relative(when: datetime, now: datetime) -> str:
    seconds = (when - now).total_seconds()
    future = seconds >= 0
    s = abs(seconds)
    if s < 3600:
        amount = f"{max(1, round(s / 60))} min"
    elif s < 48 * 3600:
        amount = f"{round(s / 3600)} hours"
    else:
        amount = f"{round(s / 86400)} days"
    return f"in {amount}" if future else f"{amount} ago"


def utc(when: datetime) -> str:
    return when.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


def _date(ts: int | None) -> datetime | None:
    return datetime.fromtimestamp(ts, UTC) if isinstance(ts, int | float) else None


def _names(items: Iterable[dict[str, Any]] | None, key: str = "name", limit: int = 6) -> str:
    names = [i[key] for i in items or [] if i.get(key)]
    return ", ".join(names[:limit])


def _platforms(game: dict[str, Any]) -> str:
    out = []
    for p in game.get("platforms") or []:
        out.append(p.get("abbreviation") or p.get("name") or "")
    return ", ".join(x for x in out if x)


def _year(game: dict[str, Any]) -> str:
    d = _date(game.get("first_release_date"))
    return str(d.year) if d else "TBA"


def _short(text: str | None) -> str:
    if not text:
        return ""
    text = " ".join(text.split())
    return text if len(text) <= SUMMARY_CHARS else text[: SUMMARY_CHARS - 1].rstrip() + "…"


def _release_line(game: dict[str, Any], now: datetime) -> str:
    """Exact dates as 2027-02-04; rough ones as IGDB has them: 'Q3 2027', 'September 2027', '2027'.
    IGDB stores rough dates as a placeholder day (e.g. 31 December), which isn't shown."""
    info = release_info(game)
    if info and info["precision"] == "tbd":
        return "release date TBD"
    if info and info["precision"] == "year":
        return f"releases in {info['text']} (no exact date yet)"
    if info and info["precision"] in ("quarter", "month"):
        return f"releases {info['text']} (no exact date yet)"
    d = _date(game.get("first_release_date"))
    if not d:
        return "release date TBA"
    line = f"releases {d:%Y-%m-%d} ({relative(d, now)})"
    if info is None and d.month == 12 and d.day == 31:
        line += ", may be a year-only placeholder"
    return line


def upcoming(games: list[dict[str, Any]], *, days: int, genre: Filter | None,
             platform: Filter | None, now: datetime) -> str:
    filters = [f"next {days} days"]
    if genre:
        filters.append(f"{genre.field[:-1]}: {genre.name}")
    if platform:
        filters.append(f"platform: {platform.name}")
    head = f"Upcoming games ({', '.join(filters)}), most-followed first:"
    if not games:
        return head + "\nNo upcoming games found. Try more days or a broader genre."
    lines = [head]
    for i, g in enumerate(games, 1):
        lines.append(f"{i}. {g.get('name', '?')} - {_release_line(g, now)}")
        details = []
        if p := _platforms(g):
            details.append(f"Platforms: {p}")
        genres = _names(g.get("genres"))
        themes = _names(g.get("themes"), limit=4)
        if genres or themes:
            details.append("Genres: " + ", ".join(x for x in (genres, themes) if x))
        if g.get("hypes"):
            details.append(f"Follows: {g['hypes']}")
        if details:
            lines.append("   " + " | ".join(details))
        if g.get("url"):
            lines.append(f"   {g['url']}")
    lines.append("Popularity = IGDB follows before release. Data: IGDB.com")
    return "\n".join(lines)


def search_results(games: list[dict[str, Any]], query: str) -> str:
    if not games:
        return f"No games found on IGDB for '{query}'."
    lines = [f"IGDB results for '{query}':"]
    for i, g in enumerate(games, 1):
        kind = GAME_TYPE_LABELS.get(g.get("game_type"), "game")
        label = f"{g.get('name', '?')} ({_year(g)})" + ("" if kind == "game" else f" [{kind}]")
        lines.append(f"{i}. {label}")
        details = []
        if p := _platforms(g):
            details.append(f"Platforms: {p}")
        if genres := _names(g.get("genres")):
            details.append(f"Genres: {genres}")
        if g.get("total_rating"):
            details.append(f"Rating: {round(g['total_rating'])}/100 ({g.get('total_rating_count', 0)} ratings)")
        if details:
            lines.append("   " + " | ".join(details))
        if s := _short(g.get("summary")):
            lines.append(f"   {s}")
        if g.get("url"):
            lines.append(f"   {g['url']}")
    return "\n".join(lines)


def similar(source: dict[str, Any], games: list[dict[str, Any]], from_list: bool) -> str:
    lines = [f"Game: {source.get('name', '?')} ({_year(source)})" + (f" - {source['url']}" if source.get("url") else "")]
    facts = [
        ("Genres", _names(source.get("genres"))),
        ("Themes", _names(source.get("themes"))),
        ("Modes", _names(source.get("game_modes"))),
        ("Perspective", _names(source.get("player_perspectives"))),
        ("Keywords", _names(source.get("keywords"), limit=12)),
    ]
    lines += [f"{label}: {value}" for label, value in facts if value]
    if not games:
        lines.append("IGDB lists no similar games and the game has no genres to match on.")
        return "\n".join(lines)
    lines.append(
        "IGDB's similar games:" if from_list
        else "IGDB has no similar-games list for this one, so these are popular games sharing its genres and themes:"
    )
    for i, g in enumerate(games, 1):
        bits = [x for x in (_names(g.get("genres"), limit=3), _names(g.get("themes"), limit=3)) if x]
        rating = f", rating {round(g['total_rating'])}" if g.get("total_rating") else ""
        lines.append(f"{i}. {g.get('name', '?')} ({_year(g)}){rating}" + (f" - {'; '.join(bits)}" if bits else ""))
    lines.append("Rank these for the user by how well their genres, themes and keywords match the game above.")
    return "\n".join(lines)


def free_games(games: list[FreeGame], *, now: datetime, notes: list[str], include_upcoming: bool) -> str:
    notes = list(notes)
    current = [g for g in games if g.status == "now"]
    upcoming_list = [g for g in games if g.status == "upcoming"] if include_upcoming else []
    lines: list[str] = []

    lines.append(f"Free to keep right now ({len(current)}):" if current else "No free games to claim right now.")
    for g in current:
        worth = f", normally {g.worth}" if g.worth else ""
        lines.append(f"- {g.title} - {g.store}{worth}")
        if g.ends_at:
            lines.append(f"  Free until {utc(g.ends_at)} ({relative(g.ends_at, now)})")
        elif g.ends_text:
            lines.append(f"  Ends: {g.ends_text}")
        else:
            lines.append("  End date not announced")
        if g.url:
            lines.append(f"  Claim: {g.url}")
        if g.how_to:
            lines.append(f"  How: {g.how_to}")

    if any(g.is_key for g in current):
        notes.append("Key giveaways can run out before their end date.")

    if include_upcoming:
        if upcoming_list:
            lines.append(f"Coming soon ({len(upcoming_list)}):")
            for g in upcoming_list:
                window = ""
                if g.starts_at:
                    window = f"free from {utc(g.starts_at)} ({relative(g.starts_at, now)})"
                    if g.ends_at:
                        window += f" to {utc(g.ends_at)}"
                lines.append(f"- {g.title} - {g.store}" + (f", {window}" if window else ""))
                if g.url:
                    lines.append(f"  Page: {g.url}")
        else:
            lines.append("No announced upcoming free games.")

    lines += [f"Note: {n}" for n in notes]
    lines.append("Claim them yourself on the store page. Data: Epic Games Store, GamerPower.com")
    return "\n".join(lines)
