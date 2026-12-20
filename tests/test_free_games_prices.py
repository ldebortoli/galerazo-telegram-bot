from dataclasses import replace
from datetime import UTC, datetime
from functools import partial

import httpx
import pytest

from galerazo_bot.free_games_feed import Offer
from galerazo_bot.free_games_prices import enrich_prices


GAME = Offer(
    "epic-1", "1000xRESIST", "Epic Games Store", "https://store.epicgames.com/en-US/p/1000xresist-fd0537",
    datetime(2026, 12, 19, 16, tzinfo=UTC), datetime(2026, 12, 20, 16, tzinfo=UTC),
    positive_reviews=6917, total_reviews=7344,
)
KNOWN = replace(GAME, key="epic-2", title="Bunnyhop", price_cents=499)
GOG = replace(GAME, key="gog-1", store="GOG", url="https://www.gog.com/en/#giveaway")
ROW = {
    "type": "Game", "title": "1000xRESIST (Epic Games) Giveaway", "worth": "$19.99",
    "end_date": "2026-12-20 23:59:00", "platforms": "PC, Epic Games Store", "status": "Active",
}


def mock_prices(monkeypatch, response):
    requests = []

    def handle(request):
        requests.append(request)
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(handle)))
    return requests


async def test_no_http_without_missing_epic_prices(monkeypatch):
    requests = mock_prices(monkeypatch, AssertionError("Unexpected request"))
    assert await enrich_prices([]) == []
    assert await enrich_prices([GOG, KNOWN]) == [GOG, KNOWN]
    assert not requests


async def test_one_request_fills_multiple_prices_without_changing_store_information(monkeypatch):
    other = replace(GAME, key="epic-3", title="Epic Game", price_unavailable=True,
                    end=datetime.fromisoformat("2026-12-21T00:15:00+02:00"))
    requests = mock_prices(monkeypatch, httpx.Response(200, json=[
        ROW | {"title": "ＥＰＩＣ   game (Epic Games) Giveaway", "worth": "$9.05"},
        ROW | {"title": "Bunnyhop (Epic Games) Giveaway"},
        ROW | {"open_giveaway_url": "https://example.test/redirect"},
    ]))
    offers = [GOG, GAME, KNOWN, other]
    assert await enrich_prices(offers) == [
        GOG, replace(GAME, price_cents=1999, price_from_gamerpower=True), KNOWN,
        replace(other, price_cents=905, price_unavailable=False, price_from_gamerpower=True),
    ]
    assert offers == [GOG, GAME, KNOWN, other]
    assert [(r.method, str(r.url)) for r in requests] == [
        ("GET", "https://www.gamerpower.com/api/giveaways?platform=epic-games-store&type=game")
    ]


@pytest.mark.parametrize("rows", [
    [], [ROW, ROW], [ROW, ROW, ROW | {"worth": "$1.99"}], [ROW | {"type": "DLC"}],
    [ROW | {"platforms": "Epic Games Store, Android, iOS"}], [ROW | {"status": "Expired"}],
    [ROW | {"title": "1000xRESIST Deluxe (Epic Games) Giveaway"}], [ROW | {"end_date": "N/A"}],
    [ROW | {"end_date": "2026-12-21 00:00:01"}], [ROW | {"worth": "N/A"}],
])
async def test_no_exact_unique_match_means_unknown_price(monkeypatch, rows):
    mock_prices(monkeypatch, httpx.Response(200, json=rows))
    assert await enrich_prices([replace(GAME, price_unavailable=True)]) == [GAME]


async def test_no_active_giveaways_is_a_successful_empty_result(monkeypatch):
    mock_prices(monkeypatch, httpx.Response(201, json={"status": 0, "status_message": "No active giveaways"}))
    assert await enrich_prices([GAME]) == [GAME]


async def test_price_cannot_be_assigned_to_ambiguous_primary_offers(monkeypatch):
    mock_prices(monkeypatch, httpx.Response(200, json=[ROW]))
    same_title = replace(GAME, key="epic-4", title="1000xresist")
    assert await enrich_prices([GAME, same_title]) == [GAME, same_title]


@pytest.mark.parametrize("response", [
    httpx.Response(429), httpx.Response(503), httpx.Response(302, headers={"location": "https://example.test"}),
    httpx.ReadTimeout("timeout"), TimeoutError(), httpx.Response(200, content=b"Bad JSON"),
    httpx.Response(200, content=b" " * (128 * 1024) + b"[]"), httpx.Response(200, json={}),
    httpx.Response(200, json=[None]), httpx.Response(200, json=[ROW | {"end_date": "2026-02-31 12:00:00"}]),
    httpx.Response(200, json=[ROW | {"worth": None}]), httpx.Response(200, json=[ROW | {"worth": "$1.999"}]),
    httpx.Response(200, json=[ROW | {"worth": "€19.99"}]),
])
async def test_unavailable_or_malformed_response_defers_only_missing_epic_prices(monkeypatch, response):
    requests = mock_prices(monkeypatch, response)
    assert await enrich_prices([GAME, KNOWN, GOG]) == [replace(GAME, price_unavailable=True), KNOWN, GOG]
    assert len(requests) == 1
