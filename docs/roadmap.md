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
| v0.5 | Taste tuning: "tried" status (Steam games under 2h don't count for your taste), genre/theme/keyword/mode preferences ("I love roguelikes, I hate horror", hate is a hard filter), rough release dates shown as "Q3 2027" |

## Planned

### Later: price filter for recommendations

Decided to do later (December 2026). See the details under "To be decided" below.

## To be decided

### IsThereAnyDeal as an optional price source

- Prices for every store in your own currency (euros for Belgium), instead of US prices from CheapShark.
- IsThereAnyDeal paused new API keys in December 2026 and expects to reopen in Q1 2027.
- Its terms ask private apps to contact them first. Check that before building it.
- Would be optional: CheapShark + Steam stays the default because it needs no key.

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
