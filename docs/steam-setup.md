# Connecting Steam

The optional `steam` module imports your Steam library (with playtime) into your QuestLog game
log, and your Steam wishlist into your QuestLog wishlist. Recommended: it gives the taste profile
real data instead of only the games you type in.

You need two things: a **Steam Web API key** and your **Steam ID**. About 5 minutes, once.

## Part 1: Get a Steam Web API key

1. Go to **https://steamcommunity.com/dev/apikey** and sign in with Steam.
2. **Domain Name:** type anything, for example `localhost`. QuestLog doesn't use it.
3. Agree to the Steam Web API Terms of Use and click **Register**.
4. Copy the **Key** shown on the page. Keep it private, like a password.

Steam only gives API keys to accounts that have spent at least $5 in the Steam store. If the page
says your account is limited, that's the reason.

## Part 2: Make your game details public

Steam applies your privacy settings to every API key, **including your own**. With private game
details, QuestLog sees an empty library.

1. On Steam, open your profile and click **Edit Profile**.
2. Go to **Privacy Settings**.
3. Set **My profile** to **Public**.
4. Set **Game details** to **Public**. This also makes your wishlist visible.
5. Leave **Always keep my total playtime private** unchecked, or every game shows 0 hours and
   would be imported as "backlog".

Public means anyone can see which games you own and how long you played them.

## Part 3: Store them in QuestLog

In the project folder:

```bash
uv run questlog-mcp setup steam
```

1. Paste the **API key** (it stays hidden while you type).
2. Paste your **profile URL**, for example `https://steamcommunity.com/id/yourname` or
   `https://steamcommunity.com/profiles/7656119...`. A custom URL name or the 17-digit Steam ID
   works too.
3. QuestLog checks both with Steam and saves them in your system's credential store, next to
   your Twitch keys. It tells you how many games Steam shows, or what to fix in your privacy
   settings.

Then turn on the module in `.env`:

```ini
QUESTLOG_MODULES=core,library,taste,backlog,steam
```

Run `uv run questlog-mcp check` (the last line should say `[ OK ] Steam: ... games in your
library`), then fully quit and reopen Claude.

## Part 4: Sync

Ask Claude: *"Sync my Steam library and wishlist."* You can also ask for a preview first:
*"Show me what a Steam sync would change, without saving."*

How games enter your game log:

| Your Steam playtime | Status in QuestLog |
|---|---|
| Played in the last 2 weeks | playing |
| Never played | backlog |
| 20 hours or more | liked |
| Less than 2 hours | tried (doesn't count for your taste) |
| Anything else | played |

- **Games you logged yourself keep your status.** Steam only adds their hours. If you said you
  loved Terraria, it stays loved.
- Steam can't tell love from dislike, so it never sets "loved", "disliked" or "dropped". After a
  sync, tell Claude which imported games you loved or didn't like.
- The 20-hour and 2-hour lines can be changed with `QUESTLOG_STEAM_LIKED_HOURS` and
  `QUESTLOG_STEAM_TRIED_HOURS` in `.env`.
- "Tried" is for games you opened briefly, like a free game you quit after 20 minutes. They stay
  in your log, so they're never recommended back to you, but don't shape your taste.
- Games IGDB doesn't know get Steam's genres and co-op/multiplayer categories instead, so they
  count in your taste profile too.
- Syncing again later updates games that came from Steam (a "played" game you've since played
  for 30 hours becomes "liked"). It never touches your own entries.
- Steam wishlist games are added to your QuestLog wishlist. Games you remove on Steam stay on
  your QuestLog wishlist until you remove them there.
- Only your local QuestLog database changes. QuestLog never changes anything on Steam.

## Troubleshooting

| Problem | Fix |
|---|---|
| "Steam returned no games" | Game details are private: see Part 2 |
| All games show 0 hours | Uncheck **Always keep my total playtime private** |
| "Steam refused the API key" | Copy the key again from steamcommunity.com/dev/apikey and rerun `setup steam` |
| "Steam has no profile with the custom URL" | Paste your full profile URL instead |
| `sync_steam` doesn't show up in Claude | Add `steam` to `QUESTLOG_MODULES` in `.env`, then fully quit and reopen Claude |
| Some games have no genres after a sync | Steam's store allows a limited number of lookups at once; each sync fills in up to 40 more |
