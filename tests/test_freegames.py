from datetime import UTC, datetime

import pytest

from questlog_mcp import freegames
from questlog_mcp.errors import NotFoundError

from .conftest import NOW


def epic_element(title, *, now=None, upcoming=None, pct=0, slug_style="offer", price="$19.99"):
    el = {"title": title, "price": {"totalPrice": {"fmtPrice": {"originalPrice": price}}}, "promotions": {}}
    if slug_style == "offer":
        el["offerMappings"] = [{"pageSlug": title.lower().replace(" ", "-")}]
    elif slug_style == "product":
        el["productSlug"] = title.lower().replace(" ", "-") + "/home"
    if now:
        el["promotions"]["promotionalOffers"] = [{"promotionalOffers": [
            {"startDate": now[0], "endDate": now[1], "discountSetting": {"discountPercentage": pct}}]}]
    if upcoming:
        el["promotions"]["upcomingPromotionalOffers"] = [{"promotionalOffers": [
            {"startDate": upcoming[0], "endDate": upcoming[1], "discountSetting": {"discountPercentage": pct}}]}]
    return el


def epic_payload(*elements):
    return {"data": {"Catalog": {"searchStore": {"elements": list(elements)}}}}


EPIC = epic_payload(
    epic_element("Free Now", now=("2026-12-18T16:00:00.000Z", "2026-12-25T16:00:00.000Z")),
    epic_element("Free Soon", upcoming=("2026-12-25T16:00:00.000Z", "2027-01-01T16:00:00.000Z"), slug_style="product"),
    epic_element("Just On Sale", now=("2026-12-18T16:00:00.000Z", "2026-12-25T16:00:00.000Z"), pct=50),
    epic_element("Expired", now=("2026-12-01T16:00:00.000Z", "2026-12-10T16:00:00.000Z")),
    epic_element("Mystery Game", upcoming=("2026-12-26T16:00:00.000Z", "2026-12-27T16:00:00.000Z"), slug_style=None, price="0"),
)

GAMERPOWER = [
    {"id": 1, "title": "Free Now (Epic Games) Giveaway", "worth": "$19.99", "platforms": "PC, Epic Games Store",
     "end_date": "2026-12-25 16:00:00", "open_giveaway_url": "https://gp/1", "type": "Game", "status": "Active"},
    {"id": 2, "title": "Steam Thing Giveaway", "worth": "N/A", "platforms": "PC, Steam",
     "end_date": "N/A", "open_giveaway_url": "https://gp/2", "type": "Game", "status": "Active"},
    {"id": 3, "title": "Some Skin", "worth": "$5", "platforms": "PC", "end_date": "N/A",
     "open_giveaway_url": "https://gp/3", "type": "Loot", "status": "Active"},
]


def test_parse_epic_now_upcoming_and_skips():
    games = {g.title: g for g in freegames.parse_epic(EPIC, NOW)}
    assert set(games) == {"Free Now", "Free Soon", "Mystery Game"}
    now = games["Free Now"]
    assert now.status == "now" and now.worth == "$19.99"
    assert now.url == "https://store.epicgames.com/en-US/p/free-now"
    assert now.ends_at == datetime(2026, 12, 25, 16, tzinfo=UTC)
    assert games["Free Soon"].status == "upcoming"
    assert games["Free Soon"].url.endswith("/p/free-soon")  # "/home" stripped
    assert games["Mystery Game"].url.endswith("/free-games") and games["Mystery Game"].worth is None


def test_parse_epic_bad_shape():
    with pytest.raises(Exception, match="unexpected response"):
        freegames.parse_epic({"errors": []}, NOW)


def test_parse_gamerpower():
    games = freegames.parse_gamerpower(GAMERPOWER)
    assert [g.title for g in games] == ["Free Now (Epic Games)", "Steam Thing"]
    assert games[0].store == "Epic Games Store" and games[0].ends_at == datetime(2026, 12, 25, 16, tzinfo=UTC)
    assert games[1].store == "Steam" and games[1].worth is None and games[1].ends_at is None


def test_gamerpower_no_giveaways_message():
    assert freegames.parse_gamerpower({"status": 0, "status_message": "No active giveaways"}) == []


def test_merge_dedupes_and_sorts():
    merged = freegames.merge(freegames.parse_epic(EPIC, NOW), freegames.parse_gamerpower(GAMERPOWER))
    titles = [(g.title, g.source) for g in merged]
    assert ("Free Now (Epic Games)", "GamerPower") not in titles
    assert titles[0] == ("Free Now", "Epic")  # ends soonest
    assert [g.status for g in merged] == ["now", "now", "upcoming", "upcoming"]


@pytest.mark.parametrize(("text", "pid"), [("Steam", "steam"), ("Epic Games", "epic-games-store"),
                                            ("itch.io", "itchio"), ("PlayStation", "ps4.ps5"), (None, None)])
def test_platform_ids(text, pid):
    assert freegames.platform_id(text) == pid


def test_unknown_platform():
    with pytest.raises(NotFoundError, match="Unknown platform"):
        freegames.platform_id("dreamcast")
