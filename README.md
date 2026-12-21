# QuestLog

An MCP server for gamers. Ask Claude about upcoming releases, free games you can claim,
games similar to ones you like, keep a wishlist that tells you when your games are on
sale, and get recommendations from your own taste. A later version adds Steam import.

## What you can ask (v0.3)

| Ask Claude | Tool |
|---|---|
| "What big games are coming out in the next 3 months?" | `get_upcoming_games` |
| "Any upcoming horror games on PC?" / "RPGs coming to Switch?" | `get_upcoming_games(genre, platform)` |
| "What free games can I claim right now?" | `get_free_games` |
| "Free games on Steam?" / "What's Epic giving away next week?" | `get_free_games(platform)` |
| "Games like Hades?" | `find_similar_games` |
| "Which Hades is the new one?" | `search_game` |
| "Add Hades to my wishlist, tell me when it's under €10" | `manage_wishlist` |
| "What's on my wishlist?" / "Remove Hades" / "Change the Hades target to €8" | `manage_wishlist` |
| "Is anything on my wishlist on sale?" | `check_wishlist_deals` |
| "Is €19.99 a good price for Hollow Knight?" / "Should I buy Hades now or wait?" | `get_price` |
| "I loved Hades and Celeste, I disliked Dark Souls" / "I own Outer Wilds but haven't played it" | `log_game` |
| "What kind of games do I like?" / "What's in my backlog?" | `get_taste_profile` |
| "Recommend me something" / "...a co-op game on Switch" / "...a roguelike" | `recommend_games` |
| "I have 2 hours tonight, something chill: what should I play?" | `pick_from_backlog` (optional module) |

Times come back in UTC; Claude converts them to your time zone. QuestLog **lists** free
games with their claim links; you click Claim yourself.

Genres understand IGDB genres (shooter, RPG, platformer, strategy...), themes
(horror, open world, survival, sci-fi...) and keywords (roguelike, metroidvania...).

## Setup

Requires Python 3.13+ (the project pins 3.15) and [uv](https://docs.astral.sh/uv/).

```powershell
cd C:\Users\jason\Documents\Private\GamersMCP
uv sync
```

### 1. Get free IGDB credentials (about 5 minutes, once)

IGDB, the game database, uses Twitch accounts for API access. You don't install Twitch.

**Full step-by-step guide: [docs/twitch-setup.md](docs/twitch-setup.md)**

In short:

1. Make a Twitch account and turn on **two-factor authentication**
   (Settings → Security and Privacy). Twitch requires it for developer apps.
2. Go to https://dev.twitch.tv/console/apps → **Register Your Application**:
   - Name: something unique, e.g. `questlog-jason-mcp`
   - OAuth Redirect URL: `http://localhost`
   - Category: `Application Integration`
   - Client type: `Confidential`
3. Click **Manage**, copy the **Client ID**, click **New Secret** and copy the **Client Secret**
   (it's shown only once).

### 2. Store them securely

```powershell
uv run questlog-mcp setup
```

It asks for both values (the secret is typed hidden), **tests them against Twitch and IGDB**,
and only then saves them to **Windows Credential Manager** under `questlog-mcp`.
Nothing secret is written to the project folder.

```powershell
uv run questlog-mcp setup --show    # what's stored, masked
uv run questlog-mcp setup --reset   # remove from Credential Manager
```

Credential Manager is encrypted with your Windows login. It protects against accidental
leaks (git, backups, sharing the folder). Like any local store, it can be read by
programs running as your own Windows user.

**Alternative:** put `TWITCH_CLIENT_ID` and `TWITCH_CLIENT_SECRET` in `.env`
(copy `.env.example`). The keyring wins if both are set. `.env` is in `.gitignore`.

Free games, the wishlist and prices need no key at all, so they work even before setup.

### 2b. Set your country

Steam prices, the currency of your target prices and Epic's free-games feed follow your
country. Create a file called `.env` in the project folder (or copy `.env.example`):

```
QUESTLOG_COUNTRY=BE
```

`BE` gives Steam prices in euros for Belgium. Restart Claude after changing it.

### 3. Check that everything works

```powershell
uv run questlog-mcp check
```

Expected output, roughly:

```
[ OK ] IGDB: upcoming: Game A, Game B, Game C
[ OK ] GamerPower: 14 free games listed
[ OK ] Epic Games Store: free now: Game X; upcoming: Game Y

Library: country BE, currency EUR
[ OK ] CheapShark: Hades best deal $6.24 at Fanatical
[ OK ] Steam: Hades costs 6,12€ in BE
[ OK ] Wishlist database: 0 games on your wishlist (C:\Users\jason\AppData\Local\QuestLog\questlog.db)

All good.
```

### 4. Connect to Claude Desktop

Add this to `claude_desktop_config.json` (Settings → Developer → Edit Config), next to your
other servers, then **fully quit** Claude (tray icon → Quit) and open it again:

```json
{
  "mcpServers": {
    "questlog": {
      "command": "uv",
      "args": ["run", "--directory", "C:\\Users\\jason\\Documents\\Private\\GamersMCP", "questlog-mcp"]
    }
  }
}
```

For Claude Code:

```powershell
claude mcp add questlog -- uv run --directory C:\Users\jason\Documents\Private\GamersMCP questlog-mcp
```

## Testing

```powershell
uv run pytest                                          # 120 offline tests, all APIs mocked
uv run questlog-mcp check                              # live check of every data source
```

To click through the tools in a browser (MCP Inspector, needs Node.js):

```powershell
npx @modelcontextprotocol/inspector uv run --directory C:\Users\jason\Documents\Private\GamersMCP questlog-mcp
```

In Claude, start a new chat and try the questions from the table above.
If `questlog` shows an error under Settings → Developer, click **Open Logs Folder** and
read `mcp-server-questlog.log`.

## Optional modules

QuestLog is one server with modules you switch on. Only enabled modules' tools are shown
to Claude, so it isn't flooded with tools you don't use.

```
# .env  (default: core,library,taste)
QUESTLOG_MODULES=core,library,taste,backlog
```

| Module | Status | What it adds |
|---|---|---|
| `core` | v0.1, always on | upcoming games, free games, similar games, search |
| `library` | v0.2, on by default | wishlist with target prices, wishlist deals, "is this a good price?" |
| `taste` | v0.3, on by default | your game log (loved, liked, disliked, backlog...), taste profile, recommendations. Needs the Twitch/IGDB keys |
| `backlog` | v0.3, optional | "what should I play tonight?" from games you own but haven't played |
| `steam` | v0.4, **recommended** | imports your Steam library and playtime, so recommendations start from real data |

Naming a module that doesn't exist yet only logs a warning.

## Other settings (.env)

| Variable | Default | Meaning |
|---|---|---|
| `QUESTLOG_MODULES` | `core,library,taste` | enabled modules |
| `QUESTLOG_COUNTRY` | `US` | your country: Steam prices and currency, Epic's feed (e.g. `BE`) |
| `QUESTLOG_DB_PATH` | see below | where your wishlist is stored |
| `EPIC_COUNTRY` | same as `QUESTLOG_COUNTRY` | only to use another country for Epic |
| `HTTP_TIMEOUT` | `20` | seconds per request |

## How it works

```
src/questlog_mcp/
├── cli.py          # `questlog-mcp` (server), `setup`, `check`
├── server.py       # builds the MCP server from enabled modules
├── modules/
│   ├── core.py     # search, upcoming, free games, similar games
│   ├── library.py  # wishlist, wishlist deals, good-price check
│   ├── taste.py    # game log, taste profile, recommendations
│   └── backlog.py  # backlog picker
├── taste.py        # scoring: profile weights, moods, time fit (no network)
├── prices.py       # CheapShark (30+ stores, all-time low) + Steam (your currency)
├── db.py           # wishlist, game log and cached IGDB details in SQLite, with schema upgrades
├── igdb.py         # Twitch token, 4 req/s rate limit, IGDB queries, genre/platform matching
├── freegames.py    # Epic feed + GamerPower, merged and de-duplicated
├── format.py       # compact text for Claude
├── credentials.py  # keyring first, then .env
├── cache.py        # TTL cache with request de-duplication
├── http.py         # shared client, retries, readable errors
└── config.py       # settings
```

- **Upcoming, "most popular"**: sorted by IGDB follows (`hypes`) before release, then topped
  up by release date when few games have follows.
- **Similar games**: IGDB's own similar-games list, plus the game's genres, themes and keywords
  so Claude can rank and explain. If IGDB has no list, it falls back to popular games that
  share the genres and themes.
- **Free games**: Epic's own feed is the source for Epic (it includes next week's game);
  GamerPower adds Steam, GOG, itch.io and others. Titles are cleaned up
  ("Breathedge (Steam) Key Giveaway" becomes "Breathedge" on Steam), GamerPower's links are
  followed to the real claim page (Steam, GOG, Fanatical...), and its short "how to claim"
  text is included. Key giveaways can sell out before their end date.
- **Prices**: Steam gives the price in your own currency. CheapShark adds the cheapest of
  30+ PC stores (Fanatical, GOG, GreenManGaming, Epic...) and the all-time low, both in USD.
  Those USD prices are the stores' US prices; in your country they may differ.
- **"Good price?" verdict**: today's best deal compared with the all-time low.
  Within 5% is "at or near its all-time low", within 25% is "decent", more is "worth waiting".
- **Target prices** are in your currency and are checked against Steam's price. They're only
  checked when you ask; nothing runs in the background.
- **Your wishlist** is a SQLite file on your PC, outside the project folder, so it's never in
  git and survives reinstalls: `%LOCALAPPDATA%\QuestLog\questlog.db` on Windows.
  Back it up by copying that file.
- **Your game log** has one status per game: loved, liked, played (no strong opinion),
  disliked, dropped (quit it), playing, or backlog (own it, haven't played).
- **Taste profile**: each logged game adds a weight to its genres, themes, keywords, game modes
  and perspectives: loved +3, liked +2, playing +1, played +0.5, dropped -1, disliked -3.
  Backlog games count 0, because owning a game isn't liking it. Tags that every game you
  logged shares (like "Single player") aren't shown, since they say nothing about taste.
- **Recommendations**: candidates are IGDB's similar games for what you loved and liked, plus
  top-rated games in your favourite genre and theme. Each is scored on how well its tags match
  your profile, a bonus for being similar to games you loved, a penalty for being similar to
  games you disliked, and a little for its rating. Games you've logged, DLC and unreleased games
  are left out (unless you ask for upcoming ones). Claude gets the reasons for each pick.
- **Backlog picker**: scores your backlog and "playing" games on taste, mood ("chill", "scary",
  "story", "co-op", "short"...) and time: with 2 hours it prefers games you can finish or that
  play well in short sessions (roguelikes, puzzle, arcade), using IGDB's time-to-beat data.
- IGDB details for games are saved in your database for 30 days, so your profile doesn't need
  IGDB every time.
- **Why not IsThereAnyDeal?** It has prices in every currency, but it paused new API keys
  in December 2026 (they expect to reopen in Q1 2027). It can be added later as an option.
- Credentials are read when the first IGDB tool runs. After `setup`, restart Claude.

## Roadmap

What's planned next (v0.4: Steam import) and ideas still to be decided, like stating
"I love roguelikes" directly: see [docs/roadmap.md](docs/roadmap.md).

## Data sources

- Game data: [IGDB.com](https://www.igdb.com) (Twitch)
- Free games: [GamerPower](https://www.gamerpower.com) and the Epic Games Store
- Prices: [CheapShark](https://www.cheapshark.com) (deal links go through CheapShark, as it asks)
  and the Steam store

For personal use. Each source's terms apply.
