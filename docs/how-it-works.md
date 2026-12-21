# How QuestLog works

The technical details behind the tools. For setup, see the [README](../README.md).

## Project layout

```
src/questlog_mcp/
├── cli.py          # `questlog-mcp` (server), `setup`, `check`
├── server.py       # builds the MCP server from the enabled modules
├── modules/
│   ├── core.py     # search, upcoming games, free games, similar games
│   ├── library.py  # wishlist, wishlist deals, good-price check
│   ├── taste.py    # game log, taste profile, recommendations
│   ├── backlog.py  # backlog picker
│   └── steam.py    # Steam library and wishlist sync
├── steam.py        # Steam Web API: owned games, wishlist, store details, Steam ID lookup
├── taste.py        # scoring: profile weights, moods, time fit (no network)
├── prices.py       # CheapShark (30+ stores, all-time low) + Steam (your currency)
├── db.py           # wishlist, game log and cached IGDB details in SQLite, with schema upgrades
├── igdb.py         # Twitch token, 4 requests/second limit, IGDB queries, genre/platform matching
├── freegames.py    # Epic feed + GamerPower, merged and de-duplicated
├── format.py       # compact text for Claude
├── credentials.py  # OS keyring first, then .env
├── cache.py        # in-memory cache with request de-duplication
├── http.py         # shared HTTP client, retries, readable errors
└── config.py       # settings
```

Each module has a `register(mcp, ctx)` function. Only the modules listed in `QUESTLOG_MODULES`
are registered, so Claude only sees the tools you use.

## Game data (IGDB)

- **Login**: QuestLog exchanges your Twitch Client ID and Secret for an app token (valid about two
  months), keeps it in memory and renews it when it expires. Requests are limited to IGDB's
  4 per second.
- **Upcoming games, "most popular"**: sorted by IGDB follows (`hypes`) before release, then topped
  up by release date when few games have follows.
- **Rough release dates**: IGDB stores "sometime in 2027" as a placeholder day like 31 December.
  QuestLog reads how precise each date is from IGDB's readable date ("Feb 04, 2027", "Sep 2027",
  "Q3 2027", "2027", "TBD") and shows "Q3 2027" or "2027 (no exact date yet)" instead of a fake day.
- **Genres** understand IGDB genres (shooter, RPG, platformer...), themes (horror, open world,
  survival...) and keywords (roguelike, metroidvania...), plus common words like "fps" or "rpg".
- **Similar games**: IGDB's own similar-games list, plus the game's genres, themes and keywords so
  Claude can rank and explain them. Without a list, it falls back to popular games sharing the
  genres and themes.
- **Finding the right game**: exact titles win, even when IGDB's search ranks them low. DLC,
  bundles, seasons and packs are never picked for a plain title. Add a year to choose a version:
  "Doom (2016)".

## Free games

- Epic's own feed is the source for Epic games, including next week's free game.
- GamerPower adds Steam, GOG, itch.io, IndieGala and others.
- Titles are cleaned up ("Breathedge (Steam) Key Giveaway" becomes "Breathedge" on Steam),
  GamerPower's links are followed to the real claim page, and its short "how to claim" steps are
  included.
- Key giveaways can run out before their end date.
- QuestLog never claims anything: it lists games and links, you click Claim.

## Prices

- **Steam** gives the price in your own currency (set by `QUESTLOG_COUNTRY`).
- **CheapShark** adds the cheapest of 30+ PC stores (Fanatical, GOG, GreenManGaming, Epic...) and
  the all-time low. These are US prices in USD; in your country they may differ. Deal links go
  through CheapShark, as its terms ask.
- **"Good price?" verdict**: today's best deal compared with the all-time low. Within 5% is "at or
  near its all-time low", within 25% is "decent", more is "worth waiting".
- **Target prices** are in your currency and checked against Steam's price, only when you ask.
  Nothing runs in the background.
- **Why not IsThereAnyDeal?** It has prices in every currency, but it paused new API keys in
  December 2026 (expected to reopen in Q1 2027). It may be added later as an option.

## Your game log and taste profile

- **Statuses**: loved, liked, played (no strong opinion), tried (only briefly), disliked,
  dropped (quit it), playing, backlog (own it, haven't played it).
- **Weights**: each logged game adds a weight to its genres, themes, keywords, game modes and
  perspectives: loved +3, liked +2, playing +2, played +0.5, dropped −1, disliked −3. Backlog and
  tried games count 0: owning a game, or opening it for half an hour, isn't liking it. Keywords
  count half, since they're noisier.
- **Stated preferences**: "I love roguelikes, I hate horror" adds love +6, like +3, dislike −3,
  hate −6 to that genre, theme, keyword or game mode, as much as two loved or disliked games. The
  words are matched to IGDB's names ("rogue-likes" → roguelike, "RPGs" → Role-playing (RPG),
  "co-op" → Co-operative). With preferences alone, recommendations already work.
- **Hate is a hard filter**: games with a hated tag are never recommended or picked from your
  backlog, and Claude is told how many were left out.
- **What's shown**: tags every logged game shares (like "Single player") are hidden because they
  say nothing about taste, and so are keywords that only one game has.
- **Games IGDB doesn't know** (small indie games) are saved by name. They're in your log and never
  recommended back to you, but they can't shape your profile until their genres are known.
- IGDB details for your games are saved in your database for 30 days.

## Recommendations

1. **Candidates**: IGDB's similar games for everything you loved, liked or are playing, plus
   top-rated games in the genres, themes and keywords you said you love, and in your favourite
   genre and theme.
2. **Left out**: games you've logged, DLC, unreleased games (unless you ask for them), games
   with a genre you hate, and anything outside your genre or platform filter.
3. **Score**: how well the game's tags match your profile (divided by the square root of its tag
   count, so games with many tags don't win just for that), a bonus for being similar to games you
   loved, a penalty for being similar to games you disliked, a little for its rating, a penalty
   for games almost nobody has rated, and your mood.
4. **Variety**: at most 2 picks come from the same liked game's similar-games list.
5. Claude gets the reasons for each pick ("similar to Hades (loved); you like Indie, Action").

## Backlog picker

Scores your backlog and "playing" games on:

- **Taste**: how well each fits your profile.
- **Mood**: chill, scary, story, co-op, party, thinky, competitive, short, long... (plus any IGDB
  genre or theme name).
- **Time**: with a couple of hours it prefers games you can finish (IGDB's time-to-beat data) or
  that play well in short sessions (roguelikes, puzzle, arcade). Very long games are saved for a
  free weekend.
- **Already playing**: games you've started get a bonus, so you finish what you started.

## Steam import

- **Owned games** come from Steam's `GetOwnedGames` with playtime. Steam applies your privacy
  settings even to your own API key, so game details must be public.
- **Linking**: each Steam game is linked to IGDB through IGDB's own links to Steam store pages
  (`external_games`), so it gets the same genres, themes and similar-games lists as everything
  else. Games IGDB doesn't know get Steam's store genres and categories, translated to IGDB's
  names (Simulation → Simulator, Online Co-op → Co-operative, ...). Up to 40 of those are fetched
  per sync, most-played first.
- **Status from playtime**: played in the last 2 weeks → playing; never played → backlog;
  20h or more (`QUESTLOG_STEAM_LIKED_HOURS`) → liked; under 2h (`QUESTLOG_STEAM_TRIED_HOURS`) →
  tried; otherwise → played. Never loved, disliked or dropped: hours can't tell. Tried and backlog
  games don't need Steam's genres, since they don't count for your taste.
- **Your entries win**: games you logged yourself keep their status; only hours are added. Games
  that came from Steam are updated on the next sync. Games saved by name only are linked when the
  Steam name matches.
- **Wishlist**: Steam wishlist games are added to the QuestLog wishlist (titles from IGDB, or from
  Steam's store), linked by Steam app id so Steam prices work right away. Removals on Steam aren't
  copied.
- **Preview**: `sync_steam(preview=True)` shows what would change and saves nothing.

## Where things are stored

| What | Where |
|---|---|
| Twitch and Steam keys, Steam ID | OS keyring: Windows Credential Manager, macOS Keychain or Linux Secret Service |
| Settings | `.env` in the project folder (in `.gitignore`) |
| Wishlist, game log, cached IGDB and Steam details | SQLite file outside the project (see `QUESTLOG_DB_PATH` in the README) |
| Prices, search results | in memory only, cleared when Claude restarts |

The database upgrades itself when a new version adds tables; your data is kept.
