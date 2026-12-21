# QuestLog roadmap

What's built, what's planned next, and ideas that are still to be decided.

## Done

| Version | What it added |
|---|---|
| v0.1 | `core` module: upcoming games, free games (Epic + GamerPower), similar games, game search. Keyring setup and `check` command |
| v0.1.1 | Clean free-game titles, direct claim links, "how to claim" steps, warning that key giveaways can run out |
| v0.2 | `library` module: local wishlist with target prices, wishlist deals, "is this a good price?" (Steam + CheapShark) |
| v0.3 | `taste` module: game log, taste profile, recommendations. `backlog` module: "what should I play tonight?" |
| v0.3.1 | Fixes from the first live test: exact titles found even when IGDB's search buries them, bundles/seasons/DLC never logged as the game, at most 2 recommendations per liked game, unrated games ranked lower, a real "party" mood |
| v0.3.2 | Games not on IGDB are saved by name instead of refused. "Playing" counts as much as "liked" in your profile |
| v0.4 | `steam` module: import your Steam library with playtime and your Steam wishlist, link games to IGDB by Steam app id, Steam genres for games IGDB doesn't know. `setup steam` command |

## Planned

Nothing scheduled yet. Pick the next build from "To be decided" below.

## To be decided

### Genre, theme and keyword preferences

Tell QuestLog what you like directly: "I love roguelikes and metroidvanias, I hate horror".

- Extend `log_game` instead of adding a new tool, so the tool count stays the same.
- Scale: love / like / dislike / hate. A loved genre counts like a few loved games that have it,
  so it shapes recommendations right away, even with an empty game log (fixes the cold start).
- "Hate" works as a hard filter: those games are never recommended, not just ranked lower.
- `get_taste_profile` shows stated preferences separately from the ones worked out from your games.
- Matched against IGDB's real genre, theme and keyword names, so "rogue-likes" or "RPGs" are
  understood, and it says so when a word doesn't match anything.

### IsThereAnyDeal as an optional price source

- Prices for every store in your own currency (euros for Belgium), instead of US prices from CheapShark.
- IsThereAnyDeal paused new API keys in December 2026 and expects to reopen in Q1 2027.
- Its terms ask private apps to contact them first. Check that before building it.
- Would be optional: CheapShark + Steam stays the default because it needs no key.

### Exact vs. rough release dates

- IGDB says whether a release date is exact, a quarter or only a year.
- Show "Q3 2027" or "2027" instead of a placeholder date like 30 September or 31 December.
- Right now only 31 December is flagged as a possible placeholder.

### Price filter for recommendations

- "Recommend something under €15": look up prices for the top recommendations and leave out the
  expensive ones.
- Costs extra price lookups per request, so it should only run when you ask for a price limit.

### Weekly digest

- A scheduled task that checks free games and wishlist deals once a week and sends a summary.
- Needs Claude Desktop open with your PC on at that time, since QuestLog runs on your PC.
- Undecided because QuestLog isn't kept running all the time.

### Smaller improvements

- **"Not" in moods:** "something not scary" currently reads as "scary". Understand negation.
- **One game, one entry:** a game added to the wishlist (CheapShark title) and logged later (IGDB
  title) can end up as two entries when the titles differ slightly. Link them by Steam app id.
- **Two recommendation requests at once:** in the first live test, two `recommend_games` calls sent at
  the same time both returned nothing, while one at a time works. Find out why.
- **Ports vs. main entries:** "Minecraft" matches IGDB's 2016 console/Bedrock entry (a port) instead of
  Minecraft: Java Edition, which has much richer data. Prefer the main entry when both exist.
- **Publish to PyPI** as `questlog-mcp` (the name was free in December 2026), so others can install
  it with `uvx questlog-mcp`. Check each data source's terms for public use first.
