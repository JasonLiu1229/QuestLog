# QuestLog

An MCP server for gamers. Ask Claude about upcoming releases, free games you can claim,
and games similar to ones you like. Later versions add your wishlist, sale alerts,
a taste profile and Steam import.

## What you can ask (v0.1)

| Ask Claude | Tool |
|---|---|
| "What big games are coming out in the next 3 months?" | `get_upcoming_games` |
| "Any upcoming horror games on PC?" / "RPGs coming to Switch?" | `get_upcoming_games(genre, platform)` |
| "What free games can I claim right now?" | `get_free_games` |
| "Free games on Steam?" / "What's Epic giving away next week?" | `get_free_games(platform)` |
| "Games like Hades?" | `find_similar_games` |
| "Which Hades is the new one?" | `search_game` |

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

Free games (Epic, GamerPower) need no key at all, so `get_free_games` works even before setup.

### 3. Check that everything works

```powershell
uv run questlog-mcp check
```

Expected output, roughly:

```
[ OK ] IGDB: upcoming: Game A, Game B, Game C
[ OK ] GamerPower: 14 free games listed
[ OK ] Epic Games Store: free now: Game X; upcoming: Game Y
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
uv run pytest                                          # 73 offline tests, all APIs mocked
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
# .env
QUESTLOG_MODULES=core
```

| Module | Status | What it adds |
|---|---|---|
| `core` | v0.1, always on | upcoming games, free games, similar games, search |
| `library` | v0.2 | wishlist with target prices, wishlist deals, "is this a good price?" |
| `backlog` | v0.3 | ratings, taste profile, recommendations, "what should I play tonight?" |
| `steam` | v0.4, **recommended** | imports your Steam library and playtime, so recommendations start from real data |

Naming a module that doesn't exist yet only logs a warning.

## Other settings (.env)

| Variable | Default | Meaning |
|---|---|---|
| `QUESTLOG_MODULES` | `core` | enabled modules |
| `EPIC_COUNTRY` | `US` | country for Epic's free-games feed (e.g. `NL`) |
| `HTTP_TIMEOUT` | `20` | seconds per request |

## How it works

```
src/questlog_mcp/
├── cli.py          # `questlog-mcp` (server), `setup`, `check`
├── server.py       # builds the MCP server from enabled modules
├── modules/core.py # the v0.1 tools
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
- Credentials are read when the first IGDB tool runs. After `setup`, restart Claude.

## Data sources

- Game data: [IGDB.com](https://www.igdb.com) (Twitch)
- Free games: [GamerPower](https://www.gamerpower.com) and the Epic Games Store

For personal use. Each source's terms apply.
