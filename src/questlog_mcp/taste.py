"""Taste profile and scoring. Pure functions: no network, no database.

How it works, in short:
- Every game you log has a weight: loved +3, liked +2, playing +2, played +0.5,
  dropped -1, disliked -3. Backlog and tried games count 0: owning a game, or opening it
  for half an hour, isn't liking it.
- Preferences you state directly ("I love roguelikes, I hate horror") add +6 / +3 / -3 / -6
  to that tag, like two loved or disliked games would. "Hate" also excludes those games.
- Each game's genres, themes, keywords, game modes and perspectives add that weight to the
  tag. The result is your profile: tags you like have positive scores, tags you dislike negative.
- A candidate game scores the sum of its tags' profile scores, divided by the square root of
  its tag count so games with 40 keywords don't win just for having many tags.
"""

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any

STATUS_WEIGHTS: dict[str, float] = {
    "loved": 3.0,
    "liked": 2.0,
    "playing": 2.0,  # still playing it: as strong a signal as "liked"
    "played": 0.5,
    "backlog": 0.0,
    "tried": 0.0,  # opened it briefly: says nothing either way
    "dropped": -1.0,
    "disliked": -3.0,
}
POSITIVE = ("loved", "liked", "playing")
OWNED = ("loved", "liked", "played", "tried", "dropped", "playing", "backlog")
PREF_WEIGHTS: dict[str, float] = {"love": 6.0, "like": 3.0, "dislike": -3.0, "hate": -6.0}

FIELD_FACTORS: dict[str, float] = {
    "genres": 1.0,
    "themes": 1.0,
    "keywords": 0.5,
    "modes": 0.5,
    "perspectives": 0.5,
}
FIELD_LABELS = {
    "genres": "genre", "themes": "theme", "keywords": "keyword",
    "modes": "mode", "perspectives": "perspective",
}
# Keywords are noisy; only show ones shared by at least this many of your games.
MIN_GAMES_FOR_KEYWORD = 2

Tag = tuple[str, str]  # (field, name)


def tags_of(meta: dict[str, Any] | None) -> list[Tag]:
    if not meta:
        return []
    out: list[Tag] = []
    for fld in FIELD_FACTORS:
        for name in meta.get(fld) or []:
            out.append((fld, name))
    return out


@dataclass
class Profile:
    scores: dict[Tag, float] = field(default_factory=dict)
    games_per_tag: Counter[Tag] = field(default_factory=Counter)
    status_counts: Counter[str] = field(default_factory=Counter)
    games_with_details: int = 0
    stated: dict[Tag, str] = field(default_factory=dict)  # tag -> level the user stated

    @property
    def hated(self) -> set[Tag]:
        return {t for t, level in self.stated.items() if level == "hate"}

    @property
    def positive_games(self) -> int:
        return sum(self.status_counts[s] for s in POSITIVE)

    def informative(self, tag: Tag) -> bool:
        """Worth showing as a like/dislike? Noisy one-off keywords and tags that every
        logged game has (e.g. 'Single player') say nothing about taste. Stated ones always count."""
        if tag in self.stated:
            return True
        if tag[0] == "keywords" and self.games_per_tag[tag] < MIN_GAMES_FOR_KEYWORD:
            return False
        return not (self.games_with_details >= 3 and self.games_per_tag[tag] >= self.games_with_details)

    def top(self, *, positive: bool = True, limit: int = 8, fields: tuple[str, ...] | None = None) -> list[Tag]:
        def shown(tag: Tag) -> bool:
            if fields and tag[0] not in fields:
                return False
            score = self.scores[tag]
            return self.informative(tag) and (score > 0 if positive else score < 0)

        order = list(FIELD_FACTORS)
        ranked = sorted(
            (t for t in self.scores if shown(t)),
            key=lambda t: (-abs(self.scores[t]), order.index(t[0]), t[1].lower()),
        )
        return ranked[:limit]


def build_profile(
    entries: list[tuple[str, dict[str, Any] | None]],
    preferences: list[tuple[str, str, str]] | None = None,
) -> Profile:
    """entries: (status, IGDB meta or None) for every logged game.
    preferences: (field, name, level) the user stated directly."""
    p = Profile()
    for fld, name, level in preferences or []:
        tag = (fld, name)
        p.stated[tag] = level
        p.scores[tag] = p.scores.get(tag, 0.0) + PREF_WEIGHTS[level]
    for status, meta in entries:
        p.status_counts[status] += 1
        weight = STATUS_WEIGHTS.get(status, 0.0)
        if not meta or weight == 0:
            continue
        p.games_with_details += 1
        for tag in set(tags_of(meta)):
            p.scores[tag] = p.scores.get(tag, 0.0) + weight * FIELD_FACTORS[tag[0]]
            p.games_per_tag[tag] += 1
    return p


@dataclass
class TasteMatch:
    score: float
    likes: list[str]  # tag names the user likes, best first
    dislikes: list[str]  # tag names the user dislikes


def match(meta: dict[str, Any], profile: Profile) -> TasteMatch:
    tags = set(tags_of(meta))
    if not tags:
        return TasteMatch(0.0, [], [])
    contributions = {t: profile.scores.get(t, 0.0) for t in tags}
    total = sum(contributions.values()) / math.sqrt(len(tags))

    order = list(FIELD_FACTORS)
    ranked = sorted(contributions.items(), key=lambda kv: (-abs(kv[1]), order.index(kv[0][0]), kv[0][1].lower()))
    likes = [t[1] for t, v in ranked if v >= 1 and profile.informative(t)]
    dislikes = [t[1] for t, v in ranked if v <= -1 and profile.informative(t)]
    return TasteMatch(total, likes[:4], dislikes[:3])


def hated_tags(meta: dict[str, Any], profile: Profile) -> list[str]:
    """Names of tags in this game that the user said they hate."""
    return sorted(n for f, n in set(tags_of(meta)) & profile.hated)


def quality(meta: dict[str, Any]) -> float:
    """-1.5 .. +1.5 from IGDB's rating, trusted more with more ratings."""
    rating = meta.get("rating")
    if not rating:
        return 0.0
    confidence = min(1.0, (meta.get("rating_count") or 0) / 50)
    return max(-1.5, min(1.5, (rating - 75) / 10)) * confidence


# ---------- moods ----------

@dataclass
class Mood:
    want: set[Tag] = field(default_factory=set)
    avoid: set[Tag] = field(default_factory=set)
    length: str | None = None  # "short" or "long"
    understood: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not (self.want or self.avoid or self.length)


_CHILL = {
    "want": {("genres", "Puzzle"), ("genres", "Simulator"), ("themes", "Comedy"), ("themes", "Sandbox"),
             ("genres", "Adventure"), ("themes", "Kids")},
    "avoid": {("themes", "Horror"), ("themes", "Survival"), ("themes", "Warfare")},
}
_INTENSE = {"want": {("genres", "Shooter"), ("genres", "Fighting"), ("genres", "Hack and slash/Beat 'em up"),
                     ("themes", "Action"), ("genres", "Platform")}}
_STORY = {"want": {("genres", "Adventure"), ("genres", "Role-playing (RPG)"), ("genres", "Visual Novel"),
                   ("themes", "Drama"), ("themes", "Mystery")}}
_SCARY = {"want": {("themes", "Horror"), ("themes", "Survival"), ("themes", "Thriller")}}
_THINKY = {"want": {("genres", "Puzzle"), ("genres", "Strategy"), ("genres", "Turn-based strategy (TBS)"),
                    ("genres", "Real Time Strategy (RTS)"), ("genres", "Tactical")}}
# Plain "Multiplayer" is left out of co-op and party moods: almost every shooter has it,
# so it would make every shooter look like a party game.
_COOP = {"want": {("modes", "Co-operative"), ("modes", "Split screen")}}
_PARTY = {"want": {("themes", "Party"), ("themes", "Comedy"), ("modes", "Split screen"),
                   ("modes", "Co-operative"), ("genres", "Puzzle")}}
_COMPETITIVE = {"want": {("modes", "Multiplayer"), ("modes", "Battle Royale"), ("genres", "Fighting"),
                         ("genres", "MOBA"), ("genres", "Sport")}}
_SOLO = {"want": {("modes", "Single player")}}
_FUNNY = {"want": {("themes", "Comedy"), ("themes", "Party")}}
_EXPLORE = {"want": {("themes", "Open world"), ("themes", "Sandbox"), ("genres", "Adventure")}}

MOODS: dict[str, dict[str, Any]] = {
    "chill": _CHILL, "relaxing": _CHILL, "relaxed": _CHILL, "cozy": _CHILL, "cosy": _CHILL,
    "calm": _CHILL, "easy": _CHILL, "wholesome": _CHILL,
    "action": _INTENSE, "intense": _INTENSE, "adrenaline": _INTENSE, "fast": _INTENSE, "exciting": _INTENSE,
    "story": _STORY, "narrative": _STORY, "emotional": _STORY,
    "scary": _SCARY, "spooky": _SCARY, "horror": _SCARY, "creepy": _SCARY,
    "thinky": _THINKY, "brainy": _THINKY, "strategic": _THINKY, "strategy": _THINKY, "puzzle": _THINKY,
    "coop": _COOP, "co-op": _COOP, "cooperative": _COOP, "friends": _COOP, "together": _COOP,
    "multiplayer": _COMPETITIVE, "competitive": _COMPETITIVE, "pvp": _COMPETITIVE,
    "solo": _SOLO, "singleplayer": _SOLO, "alone": _SOLO,
    "funny": _FUNNY, "silly": _FUNNY,
    "party": _PARTY, "partygame": _PARTY, "partygames": _PARTY, "couch": _PARTY, "chaotic": _PARTY,
    "explore": _EXPLORE, "exploring": _EXPLORE, "exploration": _EXPLORE, "openworld": _EXPLORE,
}
LENGTH_WORDS = {"short": "short", "quick": "short", "small": "short", "long": "long", "epic": "long", "big": "long"}
STOP_WORDS = {"something", "a", "an", "the", "game", "games", "i", "want", "to", "play", "and", "or",
              "with", "some", "of", "for", "tonight", "today", "me", "like", "kind", "kinda", "bit", "very",
              "not", "too", "just", "maybe", "feel", "feeling", "mood", "in", "the", "that", "is"}


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def parse_mood(text: str | None, genre_names: list[str], theme_names: list[str]) -> Mood:
    """'something chill and short' -> want chill tags, length short.

    Unknown words are matched against IGDB genre/theme names ('roguelike' won't match a
    genre, 'horror' and 'puzzle' will).
    """
    mood = Mood()
    if not text:
        return mood
    joined = text.lower().replace("co-op", "coop").replace("open world", "openworld").replace("single player", "singleplayer")
    names = {_norm(n): ("genres", n) for n in genre_names} | {_norm(n): ("themes", n) for n in theme_names}
    for word in re.findall(r"[a-z0-9\-]+", joined):
        key = word.strip("-")
        if not key or key in STOP_WORDS:
            continue
        if key in LENGTH_WORDS:
            mood.length = LENGTH_WORDS[key]
            mood.understood.append(key)
        elif key in MOODS:
            mood.want |= MOODS[key].get("want", set())
            mood.avoid |= MOODS[key].get("avoid", set())
            mood.understood.append(key)
        elif _norm(key) in names:
            mood.want.add(names[_norm(key)])
            mood.understood.append(key)
        else:
            mood.unknown.append(key)
    return mood


def mood_score(meta: dict[str, Any], mood: Mood) -> tuple[float, list[str]]:
    if mood.empty or not meta:
        return 0.0, []
    tags = set(tags_of(meta))
    hit_tags = tags & mood.want
    hits = sorted(n for f, n in hit_tags)
    bad = sorted(n for f, n in tags & mood.avoid)
    # A matching genre or theme says more about a game's feel than a game mode does.
    weight = sum(1.0 if f == "modes" else 1.5 for f, _ in hit_tags)
    score = min(4.0, weight) - 2.0 * len(bad)
    reasons = []
    if hits:
        reasons.append("fits your mood (" + ", ".join(hits[:3]) + ")")
    if bad:
        reasons.append("maybe not the mood (" + ", ".join(bad[:2]) + ")")
    hours = (meta.get("ttb") or {}).get("normally")
    if mood.length == "short" and hours:
        if hours <= 10:
            score += 2
            reasons.append(f"short (~{hours:g}h)")
        elif hours >= 30:
            score -= 1.5
    if mood.length == "long" and hours and hours >= 30:
        score += 1.5
        reasons.append(f"a long one (~{hours:g}h)")
    return score, reasons


# ---------- backlog: does it fit the time you have? ----------

SESSION_GENRES = {"Arcade", "Puzzle", "Fighting", "Racing", "Sport", "Card & Board Game", "Pinball"}
SESSION_KEYWORDS = {"roguelike", "roguelite", "rogue-lite", "rogue-like", "procedural generation"}
SESSION_MODES = {"Battle Royale"}


def session_friendly(meta: dict[str, Any]) -> bool:
    return bool(
        SESSION_GENRES & set(meta.get("genres") or [])
        or SESSION_MODES & set(meta.get("modes") or [])
        or SESSION_KEYWORDS & {k.lower() for k in meta.get("keywords") or []}
    )


def time_fit(meta: dict[str, Any] | None, hours_available: float | None) -> tuple[float, str | None]:
    if not meta or hours_available is None:
        return 0.0, None
    hours = (meta.get("ttb") or {}).get("normally")
    if hours and hours <= hours_available * 1.25:
        return 3.0, f"you can finish it in about {hours:g}h"
    if hours_available <= 3:
        if session_friendly(meta):
            return 2.0, "plays well in short sessions"
        if hours and hours > 40:
            return -1.5, f"a long game (~{hours:g}h), better for a free weekend"
    return 0.0, None


def group_by_status(titles: list[tuple[str, str]]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = defaultdict(list)
    for status, title in titles:
        out[status].append(title)
    return out
