# QuestLog

**Your gaming assistant for Claude.** QuestLog is an [MCP server](https://modelcontextprotocol.io)
that gives Claude live gaming data and a memory of your own taste. Ask in plain language:

> *"What free games can I claim right now?"*
> *"Any good horror games coming out on PC this year?"*
> *"Is anything on my wishlist on sale?"*
> *"I loved Terraria and Hades, I hated Genshin Impact. Recommend me something co-op."*
> *"I love roguelikes and I hate horror."*
> *"I have 2 hours tonight and want something chill. What should I play from my backlog?"*
> *"Sync my Steam library."*

It runs on your own computer. Your wishlist and game log stay in a local file, and your API keys
stay in your system's secure credential store.

## What it can do

| Ask Claude... | What QuestLog does |
|---|---|
| "What big games are coming out?" / "Upcoming RPGs on Switch?" | Lists upcoming releases, most anticipated first, by genre and platform. Rough dates show as "Q3 2027" instead of a fake exact day |
| "What free games can I claim?" / "Free games on Steam?" | Lists games free to keep on Epic, Steam, GOG, itch.io and more, with claim links and end dates, plus next week's Epic freebie |
| "Games like Hades?" | Finds similar games, with the genres and themes they share |
| "Add Hades to my wishlist, tell me when it's under €10" | Keeps a local wishlist with optional target prices |
| "Is anything on my wishlist on sale?" | Shows the Steam price in your currency, the best deal across 30+ PC stores and the all-time low |
| "Is €19.99 a good price for Hollow Knight?" | Compares today's best price with the all-time low: buy now or wait |
| "I loved Terraria, disliked Dark Souls, I own Outer Wilds" | Logs games and how you felt about them, building your taste profile |
| "I love roguelikes and co-op, I hate horror" | Saves genre preferences. "Hate" keeps those games out of every recommendation |
| "What kind of games do I like?" | Shows the genres, themes and keywords you like and dislike |
| "Recommend me something" / "...a party game" / "...a roguelike on PC" | Recommends games you haven't played, with the reasons for each |
| "I have 2 hours, something chill: what should I play?" | Picks from your backlog by taste, mood and time to finish |
| "Sync my Steam library and wishlist" | Imports your Steam games with playtime into your game log, and your Steam wishlist |

QuestLog only reads and lists: it never buys or claims anything for you, and never changes
anything on Steam.

## What you need

- **[Claude Desktop](https://claude.ai/download)** or **Claude Code**
- **[uv](https://docs.astral.sh/uv/getting-started/installation/)**, which also installs the right
  Python for you (3.13 or newer)
- **Free Twitch developer keys**, for the game database IGDB. You don't install Twitch, you
  only need an account. Free games, the wishlist and prices work without them.
- **Optional: a Steam Web API key**, to import your Steam library and wishlist.

## Setup

About 10 minutes, once.

### 1. Download and install

```bash
git clone <this-repository-url> questlog
cd questlog
uv sync
```

### 2. Get your free IGDB keys

IGDB is the game database behind upcoming games, similar games and recommendations. It uses
Twitch accounts for API access:

1. Make a Twitch account and turn on **two-factor authentication**.
2. At [dev.twitch.tv/console/apps](https://dev.twitch.tv/console/apps), click **Register Your
   Application**. Use any unique name, OAuth Redirect URL `http://localhost`, category
   `Application Integration`, client type `Confidential`.
3. Click **Manage**, copy the **Client ID**, then click **New Secret** and copy the **Client
   Secret**. The secret is shown only once.

Full step-by-step guide, with troubleshooting: **[docs/twitch-setup.md](docs/twitch-setup.md)**.

### 3. Store the keys securely

```bash
uv run questlog-mcp setup
```

Paste the Client ID and Secret when asked. The secret stays hidden while you type. QuestLog tests
them with Twitch and IGDB, and only then saves them in your system's credential store:
Windows Credential Manager, macOS Keychain or Linux Secret Service. Nothing secret is written to
the project folder.

### 4. Choose your settings

Copy the example settings file:

```bash
cp .env.example .env        # Windows PowerShell: Copy-Item .env.example .env
```

Then open `.env` and set at least your country:

```ini
# Your country: Steam prices and currency, target prices, Epic's free-games feed
QUESTLOG_COUNTRY=BE

# Which features Claude gets (see "Modules" below)
QUESTLOG_MODULES=core,library,taste,backlog
```

### 5. Check that everything works

```bash
uv run questlog-mcp check
```

Every line should say `[ OK ]`:

```
[ OK ] IGDB: upcoming: Game A, Game B, Game C
[ OK ] GamerPower: 14 free games listed; direct claim links work
[ OK ] Epic Games Store: free now: Game X; upcoming: Game Y

Library: country BE, currency EUR
[ OK ] CheapShark: Hades best deal $6.24 at Fanatical
[ OK ] Steam: Hades costs 6,12€ in BE
[ OK ] Database: 0 games on your wishlist, 0 in your game log (...questlog.db)

All good.
```

### 6. Connect it to Claude

**Claude Desktop:** open **Settings → Developer → Edit Config** and add QuestLog under
`mcpServers`, using the full path to the folder you cloned:

```json
{
  "mcpServers": {
    "questlog": {
      "command": "uv",
      "args": ["run", "--directory", "/full/path/to/questlog", "questlog-mcp"]
    }
  }
}
```

On Windows, write the path with double backslashes, e.g.
`"C:\\Users\\you\\Documents\\questlog"`. If you already have other servers there, add the
`"questlog": {...}` block next to them, separated by a comma.

Then **fully quit Claude** (on Windows: right-click the tray icon → Quit) and open it again.
Under Settings → Developer, `questlog` should show as running.

**Claude Code:**

```bash
claude mcp add questlog -- uv run --directory /full/path/to/questlog questlog-mcp
```

### 7. Optional, recommended: connect Steam

Import your Steam library with playtime, so your taste profile starts from real data instead of
only the games you type in:

```bash
uv run questlog-mcp setup steam
```

Then add `steam` to `QUESTLOG_MODULES` in `.env` and restart Claude. You need a Steam Web API key
and public game details on your Steam profile: **[docs/steam-setup.md](docs/steam-setup.md)**
explains both, and how playtime becomes "playing", "liked", "played" or "backlog".

### 8. Start using it

Open a new chat and try: *"What free games can I claim right now?"*

For good recommendations, QuestLog needs to know your games. Either sync Steam (*"sync my Steam
library"*), or tell Claude about games you loved, liked and disliked, plus games you own but
haven't played yet. Ten or more games work best. Genres you love or hate help too: *"I love
roguelikes, I hate horror."* After a Steam sync, tell Claude which games you loved or didn't
like: playtime alone can't tell.

## Modules

QuestLog is split into modules so Claude only sees the tools you actually use. Choose them with
`QUESTLOG_MODULES` in `.env`.

| Module | Default | Tools | Needs |
|---|---|---|---|
| `core` | always on | `search_game`, `get_upcoming_games`, `get_free_games`, `find_similar_games` | IGDB keys (free games work without) |
| `library` | on | `manage_wishlist`, `check_wishlist_deals`, `get_price` | nothing |
| `taste` | on | `log_game`, `get_taste_profile`, `recommend_games` | IGDB keys |
| `backlog` | off | `pick_from_backlog` | IGDB keys, the `taste` module |
| `steam` | off, recommended | `sync_steam` | Steam Web API key, public game details ([guide](docs/steam-setup.md)) |

## Settings

All settings go in `.env` in the project folder. Restart Claude after changing them.

| Setting | Default | What it does |
|---|---|---|
| `QUESTLOG_COUNTRY` | `US` | Your two-letter country code. Sets Steam prices and currency, the currency of target prices, and Epic's free-games region |
| `QUESTLOG_MODULES` | `core,library,taste` | Which modules are on |
| `QUESTLOG_DB_PATH` | see below | Where your wishlist and game log are stored |
| `EPIC_COUNTRY` | same as `QUESTLOG_COUNTRY` | Only if you want Epic's feed for another country |
| `HTTP_TIMEOUT` | `20` | Seconds to wait for each data source |
| `QUESTLOG_STEAM_LIKED_HOURS` | `20` | Steam import: games with at least this many hours count as "liked" |
| `QUESTLOG_STEAM_TRIED_HOURS` | `2` | Steam import: games with less than this many hours count as "tried" and don't shape your taste |
| `TWITCH_CLIENT_ID`, `TWITCH_CLIENT_SECRET`, `STEAM_API_KEY`, `STEAM_ID` | not set | Fallback if you can't use the credential store. The credential store wins if both are set |

## Your data and privacy

- **Your wishlist and game log** are a single file on your computer, outside the project folder,
  so they never end up in git and survive reinstalls:

  | System | Default location |
  |---|---|
  | Windows | `%LOCALAPPDATA%\QuestLog\questlog.db` |
  | macOS | `~/Library/Application Support/QuestLog/questlog.db` |
  | Linux | `~/.local/share/questlog/questlog.db` |

  Back it up by copying that file.
- **Your Twitch and Steam keys** live in your system's credential store. Manage them with
  `uv run questlog-mcp setup --show` (masked) and `uv run questlog-mcp setup --reset`
  (add `twitch` or `steam` to reset just one).
  Like any local secret store, it can be read by programs running as your own user account.
- **What leaves your computer:** game titles and IDs, sent to the data sources below to look
  them up (for example your wishlist games when you check prices). The database file itself is
  never uploaded. Like any MCP tool, what QuestLog returns (your wishlist, your profile) is
  shown to Claude in the chat where you ask for it.

## Troubleshooting

| Problem | Fix |
|---|---|
| `questlog` shows an error in Claude's Settings → Developer | Click **Open Logs Folder** and read `mcp-server-questlog.log` |
| "IGDB isn't set up yet" | Run `uv run questlog-mcp setup`, then restart Claude |
| "Steam returned no games" | Your Steam game details are private: see [docs/steam-setup.md](docs/steam-setup.md) |
| "Twitch rejected the Client ID or Client Secret" | Make a new secret in the Twitch console and run `setup` again |
| `spawn uv ENOENT` / Claude can't find uv | Use the full path to uv as `"command"`, e.g. `C:\\Users\\you\\.local\\bin\\uv.exe` (find it with `where uv` or `which uv`) |
| `uv sync` fails on Windows with "file in use" | Quit Claude first: it's running the server |
| Prices are in the wrong currency | Set `QUESTLOG_COUNTRY` in `.env` and restart Claude |
| The wrong game was logged | Ask Claude to remove it, then log the exact title, or add a year: "Doom (2016)" |
| New tools don't show up | Check `QUESTLOG_MODULES` in `.env`, then fully quit and reopen Claude |

## For developers

```bash
uv run pytest                 # 162 offline tests, every data source mocked
uv run questlog-mcp check     # live check of every data source
npx @modelcontextprotocol/inspector uv run --directory . questlog-mcp   # try the tools in a browser
```

- How the tools work, how recommendations are scored and how the project is laid out:
  **[docs/how-it-works.md](docs/how-it-works.md)**
- What's planned next and what's still to be decided: **[docs/roadmap.md](docs/roadmap.md)**

## Data sources

- Game data: [IGDB.com](https://www.igdb.com) (owned by Twitch)
- Free games: [GamerPower](https://www.gamerpower.com) and the Epic Games Store
- Prices: [CheapShark](https://www.cheapshark.com) (deal links go through CheapShark, as it asks)
  and the Steam store
- Your library and wishlist: the [Steam Web API](https://steamcommunity.com/dev)

QuestLog is a personal, non-commercial project. Each data source's own terms apply.
