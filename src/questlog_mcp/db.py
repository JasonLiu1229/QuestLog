"""Local SQLite store: your wishlist, your game log (loved, played, backlog...) and
cached IGDB details for the games QuestLog has looked at.

The file lives outside the project folder (see config.default_data_dir) so it
survives reinstalls and never ends up in git.
"""

import json
import re
import sqlite3
from dataclasses import dataclass
from typing import Any
from pathlib import Path

from .errors import NotFoundError, QuestLogError

# Each entry upgrades the schema by one version. Never edit an old entry:
# add a new one, so existing databases upgrade cleanly.
MIGRATIONS: list[str] = [
    # 1: games + wishlist
    """
    CREATE TABLE games (
        id            INTEGER PRIMARY KEY,
        title         TEXT NOT NULL,
        title_key     TEXT NOT NULL UNIQUE,
        cheapshark_id TEXT,
        steam_appid   INTEGER,
        igdb_id       INTEGER,
        created_at    TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE TABLE wishlist (
        game_id         INTEGER PRIMARY KEY REFERENCES games(id) ON DELETE CASCADE,
        target_price    REAL CHECK (target_price IS NULL OR target_price >= 0),
        target_currency TEXT,
        note            TEXT,
        added_at        TEXT NOT NULL DEFAULT (datetime('now'))
    );
    """,
    # 2: your game log (taste) + cached IGDB details
    """
    CREATE TABLE game_log (
        game_id      INTEGER PRIMARY KEY REFERENCES games(id) ON DELETE CASCADE,
        status       TEXT NOT NULL CHECK (status IN
                     ('loved', 'liked', 'played', 'disliked', 'dropped', 'playing', 'backlog')),
        note         TEXT,
        hours_played REAL,
        source       TEXT NOT NULL DEFAULT 'manual',
        updated_at   TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE INDEX games_igdb_id ON games(igdb_id);
    CREATE TABLE igdb_meta (
        igdb_id    INTEGER PRIMARY KEY,
        name       TEXT NOT NULL,
        data       TEXT NOT NULL,
        fetched_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    """,
    # 3: Steam store details, for games IGDB doesn't know
    """
    CREATE INDEX games_steam_appid ON games(steam_appid);
    CREATE TABLE steam_meta (
        appid      INTEGER PRIMARY KEY,
        name       TEXT NOT NULL,
        data       TEXT NOT NULL,
        fetched_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    """,
    # 4: "tried" status (SQLite can't change a CHECK, so the table is rebuilt) + stated preferences
    """
    CREATE TABLE game_log_v4 (
        game_id      INTEGER PRIMARY KEY REFERENCES games(id) ON DELETE CASCADE,
        status       TEXT NOT NULL CHECK (status IN
                     ('loved', 'liked', 'played', 'tried', 'disliked', 'dropped', 'playing', 'backlog')),
        note         TEXT,
        hours_played REAL,
        source       TEXT NOT NULL DEFAULT 'manual',
        updated_at   TEXT NOT NULL DEFAULT (datetime('now'))
    );
    INSERT INTO game_log_v4 (game_id, status, note, hours_played, source, updated_at)
        SELECT game_id, status, note, hours_played, source, updated_at FROM game_log;
    DROP TABLE game_log;
    ALTER TABLE game_log_v4 RENAME TO game_log;
    CREATE TABLE preferences (
        field      TEXT NOT NULL CHECK (field IN ('genres', 'themes', 'keywords', 'modes')),
        name       TEXT NOT NULL,
        tag_id     INTEGER,
        level      TEXT NOT NULL CHECK (level IN ('love', 'like', 'dislike', 'hate')),
        said_as    TEXT,
        created_at TEXT NOT NULL DEFAULT (datetime('now')),
        PRIMARY KEY (field, name)
    );
    """,
]

STATUSES = ("loved", "liked", "played", "tried", "disliked", "dropped", "playing", "backlog")
LEVELS = ("love", "like", "dislike", "hate")
META_MAX_AGE_DAYS = 30


def title_key(title: str) -> str:
    return re.sub(r"[^a-z0-9]", "", title.lower().replace("&", "and"))


@dataclass
class WishlistItem:
    game_id: int
    title: str
    cheapshark_id: str | None
    steam_appid: int | None
    target_price: float | None
    target_currency: str | None
    note: str | None
    added_at: str


@dataclass
class LogEntry:
    game_id: int
    title: str
    igdb_id: int | None
    steam_appid: int | None
    status: str
    note: str | None
    hours_played: float | None
    source: str
    updated_at: str


@dataclass
class Preference:
    field: str  # "genres", "themes", "keywords" or "modes"
    name: str  # IGDB's name, e.g. "Horror"
    tag_id: int | None
    level: str  # love, like, dislike, hate
    said_as: str | None  # what the user typed, e.g. "rogue-likes"


class Database:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path) if str(path) != ":memory:" else path
        if isinstance(self.path, Path):
            self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.conn = sqlite3.connect(str(path))
        except sqlite3.Error as exc:
            raise QuestLogError(f"Couldn't open the QuestLog database at {path}: {exc}") from exc
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self._migrate()

    def close(self) -> None:
        self.conn.close()

    @property
    def version(self) -> int:
        return self.conn.execute("PRAGMA user_version").fetchone()[0]

    def _migrate(self) -> None:
        current = self.version
        if current > len(MIGRATIONS):
            raise QuestLogError(
                f"The database at {self.path} is from a newer QuestLog (schema {current}). Update QuestLog."
            )
        for number, script in enumerate(MIGRATIONS[current:], start=current + 1):
            with self.conn:
                self.conn.executescript(f"BEGIN; {script}; PRAGMA user_version = {number}; COMMIT;")

    # ---------- games ----------

    def upsert_game(
        self,
        title: str,
        *,
        cheapshark_id: str | None = None,
        steam_appid: int | None = None,
        igdb_id: int | None = None,
    ) -> int:
        """Find a game by IGDB id, then by title; create it if new. Returns the local id.

        Two different games can share a title (e.g. Doom 1993 and Doom 2016); when the
        IGDB ids differ, the second gets its own row.
        """
        key = title_key(title)
        if not key:
            raise QuestLogError("Game title is empty.")
        with self.conn:
            row = None
            if igdb_id is not None:
                row = self.conn.execute("SELECT id, igdb_id FROM games WHERE igdb_id = ?", (igdb_id,)).fetchone()
            if row is None and steam_appid is not None:
                row = self.conn.execute(
                    "SELECT id, igdb_id FROM games WHERE steam_appid = ?", (steam_appid,)
                ).fetchone()
                if row is not None and igdb_id is not None and row["igdb_id"] not in (None, igdb_id):
                    row = None
            if row is None:
                row = self.conn.execute("SELECT id, igdb_id FROM games WHERE title_key = ?", (key,)).fetchone()
                if row is not None and igdb_id is not None and row["igdb_id"] not in (None, igdb_id):
                    row, key = None, f"{key}#{igdb_id}"
            if row:
                self.conn.execute(
                    "UPDATE games SET cheapshark_id = COALESCE(?, cheapshark_id), "
                    "steam_appid = COALESCE(?, steam_appid), igdb_id = COALESCE(?, igdb_id) WHERE id = ?",
                    (cheapshark_id, steam_appid, igdb_id, row["id"]),
                )
                return int(row["id"])
            cur = self.conn.execute(
                "INSERT INTO games (title, title_key, cheapshark_id, steam_appid, igdb_id) "
                "VALUES (?, ?, ?, ?, ?)",
                (title, key, cheapshark_id, steam_appid, igdb_id),
            )
            return int(cur.lastrowid)

    def lookup_game(self, title: str, *, igdb_id: int | None = None, steam_appid: int | None = None) -> int | None:
        """Find a game the same way upsert_game does, without writing (used for previews)."""
        if igdb_id is not None:
            row = self.conn.execute("SELECT id FROM games WHERE igdb_id = ?", (igdb_id,)).fetchone()
            if row:
                return int(row["id"])
        if steam_appid is not None:
            row = self.conn.execute("SELECT id FROM games WHERE steam_appid = ?", (steam_appid,)).fetchone()
            if row:
                return int(row["id"])
        row = self.conn.execute("SELECT id, igdb_id FROM games WHERE title_key = ?", (title_key(title),)).fetchone()
        if row and (igdb_id is None or row["igdb_id"] in (None, igdb_id)):
            return int(row["id"])
        return None

    def link_game(self, game_id: int, *, igdb_id: int | None = None, steam_appid: int | None = None) -> None:
        """Add missing IGDB / Steam ids to an existing game."""
        with self.conn:
            self.conn.execute(
                "UPDATE games SET igdb_id = COALESCE(igdb_id, ?), steam_appid = COALESCE(steam_appid, ?) WHERE id = ?",
                (igdb_id, steam_appid, game_id),
            )

    # ---------- game log ----------

    def get_log(self, game_id: int) -> LogEntry | None:
        for e in self.log_entries():
            if e.game_id == game_id:
                return e
        return None

    def set_hours(self, game_id: int, hours: float) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE game_log SET hours_played = ?, updated_at = updated_at WHERE game_id = ?",
                (hours, game_id),
            )
    def set_log(self, game_id: int, status: str, *, note: str | None = None,
                hours_played: float | None = None, source: str = "manual") -> str | None:
        """Set a game's status. Returns the previous status, if any."""
        if status not in STATUSES:
            raise QuestLogError(f"Unknown status '{status}'. Use one of: {', '.join(STATUSES)}.")
        with self.conn:
            old = self.conn.execute("SELECT status FROM game_log WHERE game_id = ?", (game_id,)).fetchone()
            self.conn.execute(
                """INSERT INTO game_log (game_id, status, note, hours_played, source)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(game_id) DO UPDATE SET
                       status = excluded.status,
                       note = COALESCE(excluded.note, game_log.note),
                       hours_played = COALESCE(excluded.hours_played, game_log.hours_played),
                       source = excluded.source,
                       updated_at = datetime('now')""",
                (game_id, status, note.strip() if note and note.strip() else None, hours_played, source),
            )
            return old["status"] if old else None

    def remove_log(self, game_id: int) -> bool:
        with self.conn:
            return self.conn.execute("DELETE FROM game_log WHERE game_id = ?", (game_id,)).rowcount > 0

    def log_entries(self, statuses: tuple[str, ...] | None = None) -> list[LogEntry]:
        sql = """SELECT g.id AS game_id, g.title, g.igdb_id, g.steam_appid, l.status, l.note, l.hours_played,
                        l.source, l.updated_at
                 FROM game_log l JOIN games g ON g.id = l.game_id"""
        args: tuple[Any, ...] = ()
        if statuses:
            sql += f" WHERE l.status IN ({','.join('?' * len(statuses))})"
            args = statuses
        sql += " ORDER BY l.updated_at DESC, g.title COLLATE NOCASE"
        return [LogEntry(**dict(r)) for r in self.conn.execute(sql, args).fetchall()]

    def find_in_log(self, name: str) -> LogEntry:
        entries = self.log_entries()
        key = title_key(name)
        for e in entries:
            if title_key(e.title) == key:
                return e
        partial = [e for e in entries if key and key in title_key(e.title)]
        if len(partial) == 1:
            return partial[0]
        if partial:
            raise NotFoundError(f"'{name}' matches several logged games: {', '.join(e.title for e in partial)}.")
        raise NotFoundError(f"'{name}' isn't in your game log.")

    # ---------- cached IGDB details ----------

    def get_meta(self, igdb_ids: list[int], max_age_days: int = META_MAX_AGE_DAYS) -> dict[int, dict[str, Any]]:
        ids = [i for i in dict.fromkeys(igdb_ids) if i is not None]
        out: dict[int, dict[str, Any]] = {}
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            rows = self.conn.execute(
                f"SELECT igdb_id, data FROM igdb_meta WHERE igdb_id IN ({','.join('?' * len(chunk))}) "
                "AND fetched_at >= datetime('now', ?)",
                (*chunk, f"-{max_age_days} days"),
            ).fetchall()
            for r in rows:
                out[int(r["igdb_id"])] = json.loads(r["data"])
        return out

    def save_meta(self, metas: list[dict[str, Any]]) -> None:
        with self.conn:
            self.conn.executemany(
                """INSERT INTO igdb_meta (igdb_id, name, data) VALUES (?, ?, ?)
                   ON CONFLICT(igdb_id) DO UPDATE SET name = excluded.name, data = excluded.data,
                       fetched_at = datetime('now')""",
                [(m["id"], m["name"], json.dumps(m, separators=(",", ":"))) for m in metas],
            )

    def get_steam_meta(self, appids: list[int], max_age_days: int = 90) -> dict[int, dict[str, Any]]:
        ids = [a for a in dict.fromkeys(appids) if a]
        out: dict[int, dict[str, Any]] = {}
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            rows = self.conn.execute(
                f"SELECT appid, data FROM steam_meta WHERE appid IN ({','.join('?' * len(chunk))}) "
                "AND fetched_at >= datetime('now', ?)",
                (*chunk, f"-{max_age_days} days"),
            ).fetchall()
            for r in rows:
                out[int(r["appid"])] = json.loads(r["data"])
        return out

    def save_steam_meta(self, metas: list[dict[str, Any]]) -> None:
        with self.conn:
            self.conn.executemany(
                """INSERT INTO steam_meta (appid, name, data) VALUES (?, ?, ?)
                   ON CONFLICT(appid) DO UPDATE SET name = excluded.name, data = excluded.data,
                       fetched_at = datetime('now')""",
                [(m["steam_appid"], m["name"], json.dumps(m, separators=(",", ":"))) for m in metas],
            )

    # ---------- stated genre / theme / keyword / mode preferences ----------

    def preferences(self) -> list[Preference]:
        rows = self.conn.execute(
            "SELECT field, name, tag_id, level, said_as FROM preferences ORDER BY "
            "CASE level WHEN 'love' THEN 0 WHEN 'like' THEN 1 WHEN 'dislike' THEN 2 ELSE 3 END, name COLLATE NOCASE"
        ).fetchall()
        return [Preference(**dict(r)) for r in rows]

    def set_preference(self, field: str, name: str, level: str, *, tag_id: int | None = None,
                       said_as: str | None = None) -> str | None:
        """Save a preference. Returns the previous level, if any."""
        if level not in LEVELS:
            raise QuestLogError(f"Unknown feeling '{level}'. Use one of: {', '.join(LEVELS)}.")
        with self.conn:
            old = self.conn.execute(
                "SELECT level FROM preferences WHERE field = ? AND name = ?", (field, name)
            ).fetchone()
            self.conn.execute(
                """INSERT INTO preferences (field, name, tag_id, level, said_as) VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(field, name) DO UPDATE SET level = excluded.level,
                       tag_id = COALESCE(excluded.tag_id, preferences.tag_id), said_as = excluded.said_as""",
                (field, name, tag_id, level, said_as),
            )
            return old["level"] if old else None

    def remove_preference(self, field: str, name: str) -> bool:
        with self.conn:
            return self.conn.execute(
                "DELETE FROM preferences WHERE field = ? AND name = ?", (field, name)
            ).rowcount > 0

    def wishlist_appids(self) -> set[int]:
        rows = self.conn.execute(
            "SELECT g.steam_appid FROM wishlist w JOIN games g ON g.id = w.game_id WHERE g.steam_appid IS NOT NULL"
        ).fetchall()
        return {int(r["steam_appid"]) for r in rows}

    def wishlist_keys(self) -> set[str]:
        rows = self.conn.execute(
            "SELECT g.title FROM wishlist w JOIN games g ON g.id = w.game_id"
        ).fetchall()
        return {title_key(r["title"]) for r in rows}

    # ---------- wishlist ----------

    def wishlist(self) -> list[WishlistItem]:
        rows = self.conn.execute(
            """SELECT g.id AS game_id, g.title, g.cheapshark_id, g.steam_appid,
                      w.target_price, w.target_currency, w.note, w.added_at
               FROM wishlist w JOIN games g ON g.id = w.game_id
               ORDER BY g.title COLLATE NOCASE"""
        ).fetchall()
        return [WishlistItem(**dict(r)) for r in rows]

    def add_to_wishlist(
        self, game_id: int, *, target_price: float | None, currency: str | None, note: str | None
    ) -> bool:
        """Add a game. Returns False if it was already there (then target/note are updated if given)."""
        with self.conn:
            exists = self.conn.execute("SELECT 1 FROM wishlist WHERE game_id = ?", (game_id,)).fetchone()
            if exists:
                if target_price is not None or note is not None:
                    self.update_wishlist(game_id, target_price=target_price, currency=currency, note=note)
                return False
            self.conn.execute(
                "INSERT INTO wishlist (game_id, target_price, target_currency, note) VALUES (?, ?, ?, ?)",
                (game_id, target_price, currency if target_price is not None else None, note),
            )
            return True

    def update_wishlist(
        self,
        game_id: int,
        *,
        target_price: float | None = None,
        currency: str | None = None,
        note: str | None = None,
        clear_target: bool = False,
    ) -> None:
        with self.conn:
            if clear_target:
                self.conn.execute(
                    "UPDATE wishlist SET target_price = NULL, target_currency = NULL WHERE game_id = ?",
                    (game_id,),
                )
            elif target_price is not None:
                self.conn.execute(
                    "UPDATE wishlist SET target_price = ?, target_currency = ? WHERE game_id = ?",
                    (target_price, currency, game_id),
                )
            if note is not None:
                self.conn.execute(
                    "UPDATE wishlist SET note = ? WHERE game_id = ?", (note.strip() or None, game_id)
                )

    def remove_from_wishlist(self, game_id: int) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM wishlist WHERE game_id = ?", (game_id,))

    def find_in_wishlist(self, name: str) -> WishlistItem:
        """Exact title first, then a unique partial match."""
        items = self.wishlist()
        if not items:
            raise NotFoundError("Your wishlist is empty.")
        key = title_key(name)
        for item in items:
            if title_key(item.title) == key:
                return item
        partial = [i for i in items if key and key in title_key(i.title)]
        if len(partial) == 1:
            return partial[0]
        titles = ", ".join(i.title for i in (partial or items))
        if partial:
            raise NotFoundError(f"'{name}' matches several wishlist games: {titles}. Be more specific.")
        raise NotFoundError(f"'{name}' isn't on your wishlist. It has: {titles}.")
