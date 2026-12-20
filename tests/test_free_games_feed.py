from __future__ import annotations

from datetime import UTC, datetime
from functools import partial

import httpx
import pytest

from galerazo_bot import free_games_feed as feed


NOW = datetime(2026, 12, 20, tzinfo=UTC)
STEAM = {
    "category": "keep",
    "offerType": "free-to-keep",
    "id": "steam-5711280-keep-2026-12-18",
    "title": "Vampire Party",
    "store": "steam",
    "claimUrl": "https://store.steampowered.com/app/5711280/?cc=US&l=english",
    "start": "2026-12-18T17:07:38.044Z",
    "end": "2026-12-20T16:00:00.000Z",
    "originalPrice": "$1.99",
    "region": "US",
}


def test_only_live_full_games_are_listed_once_in_order_with_clean_store_links():
    epic = dict(STEAM, id="epic-1", store="epic", title="  1000xRESIST\n", originalPrice=None,
                start="2026-12-19T21:00:00-03:00", claimUrl="https://store.epicgames.com/en-US/p/1000xresist-fd0537")
    gog = dict(STEAM, id="gog-2", store="gog", title="Circle Empires", originalPrice="$8.99",
               start="2026-12-18T14:07:38.002Z", claimUrl="https://www.gog.com/en/#giveaway")
    payload = {
        "offers": [epic, STEAM, gog, dict(STEAM, title="second copy")],
        "trials": [dict(STEAM, id="trial")],
    }
    offers = feed._parse_offers(payload, NOW)
    assert [(o.title, o.store, o.price_cents) for o in offers] == [
        ("Circle Empires", "GOG", 899), ("Vampire Party", "Steam", 199), ("1000xRESIST", "Epic Games Store", None),
    ]
    assert [o.url for o in offers] == [
        gog["claimUrl"], "https://store.steampowered.com/app/5711280/", epic["claimUrl"],
    ]
    assert offers[1].key == STEAM["id"]
    assert offers[1].end == datetime(2026, 12, 20, 16, tzinfo=UTC)
    assert offers[2].start == NOW and offers[2].start.tzinfo is UTC


@pytest.mark.parametrize("override", [
    {"category": "trial"}, {"offerType": "dlc"}, {"offerType": "free-before-paid"},
    {"store": "unknown"}, {"store": []}, {"store": "epic"}, {"title": None},
    {"title": "\t"}, {"title": "a" * 201}, {"title": "abc\u202edomain"}, {"title": "\udfff"},
    {"id": ""}, {"id": ["not", "a", "string"]},
    {"start": "2026-12-20T00:00:00.001Z"}, {"end": "2026-12-19T21:00:00-03:00"},
    {"end": "2026-12-21"}, {"end": "2026-12-21T19:00:00"}, {"end": None},
    {"end": "not a date"}, {"end": "9999-12-31T23:00:00-05:00"},
    {"claimUrl": None}, {"claimUrl": "http://store.steampowered.com/app/1/"},
    {"claimUrl": "https://store.steampowered.com@elsewhere.example/app/1/"},
    {"claimUrl": "https://store.steampowered.com.evil.example/app/1/"},
    {"claimUrl": "https://store.steampowered.com/app/1/../../redirect"},
    {"claimUrl": "https://store.steampowered.com/linkfilter/?url=evil"},
    {"claimUrl": 'https://store.steampowered.com/app/1/"><a>'},
])
def test_invalid_or_ineligible_items_do_not_hide_valid_entries(override):
    invalid = dict(STEAM, id="bad", title="bad") | override
    offers = feed._parse_offers({"offers": [None, {}, invalid, STEAM]}, NOW)
    assert [offer.title for offer in offers] == [STEAM["title"]]


@pytest.mark.parametrize("override", [
    {"originalPrice": "$1,99"}, {"originalPrice": "$0.019"}, {"originalPrice": 123},
    {"originalPrice": "€9.99"}, {"region": "CA"},
])
def test_do_not_guess_foreign_or_malformed_prices(override):
    assert feed._parse_offers({"offers": [STEAM | override]}, NOW)[0].price_cents is None


def mock_feed(monkeypatch, handler):
    monkeypatch.setattr(httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(handler)))


async def test_empty_game_list_is_a_successful_single_request(monkeypatch):
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={"offers": [], "trials": [STEAM]})

    mock_feed(monkeypatch, respond)
    assert await feed.fetch_offers() == []
    assert [(r.method, str(r.url)) for r in requests] == [("GET", "https://www.freesteamgames.now/api/offers")]
    assert requests[0].extensions["timeout"]["read"] == 10


@pytest.mark.parametrize("response", [
    httpx.Response(302, headers={"Location": "https://example.com/"}),
    httpx.Response(503), httpx.Response(200, content=b"not json"),
    httpx.Response(200, json=[]), httpx.Response(200, json={"offers": None}),
    httpx.Response(200, content=b" " * feed.MAX_FEED_BYTES + b'{"offers":[]}'),
    httpx.ReadTimeout("timeout"), TimeoutError(),
])
async def test_failed_feeds_raise_instead_of_returning_no_games(monkeypatch, response):
    def respond(_request):
        if isinstance(response, Exception):
            raise response
        return response

    mock_feed(monkeypatch, respond)
    with pytest.raises(feed.FeedError):
        await feed.fetch_offers()
