from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime
from functools import partial

import httpx
import pytest

from galerazo_bot import free_games_reviews as reviews
from galerazo_bot.free_games_feed import Offer


GAME = Offer(
    "epic-1", "1000xRESIST", "Epic Games Store", "https://store.epicgames.com/en-US/p/1000xresist-fd0537",
    datetime(2026, 12, 19, tzinfo=UTC), datetime(2026, 12, 20, tzinfo=UTC),
)
GOG = replace(GAME, key="gog-2", title="Circle Empires", store="GOG", url="https://www.gog.com/en/#giveaway")


def steam(app_id):
    return replace(GAME, key=f"steam-{app_id}", store="Steam", url=f"https://store.steampowered.com/app/{app_id}/")


def mock_steam(monkeypatch, handler):
    monkeypatch.setattr(httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(handler)))


def summary(positive, total):
    totals = {"total_positive": positive, "total_reviews": total}
    return httpx.Response(200, json={"response": {"query_summary": totals}})


def request_app_id(request):
    assert request.url.host == "api.steampowered.com"
    assert request.url.path == "/IUserReviewsService/GetAppReviews/v1/"
    assert list(request.url.params) == ["input_json"]
    query = json.loads(request.url.params["input_json"])
    app_id = query.pop("appid")
    assert query == {"languages": ["all"], "review_type": 0, "purchase_type": 1, "day_range": 0, "num_per_page": 1}
    return app_id


async def test_exact_title_search_and_steam_links_share_summaries_without_changing_offers(monkeypatch):
    titles = []
    app_ids = []

    def respond(request):
        assert request.method == "GET"
        if request.url.host == "store.steampowered.com":
            assert request.url.path == "/api/storesearch/"
            title = request.url.params["term"]
            titles.append(title)
            assert dict(request.url.params) == {"term": title, "l": "english", "cc": "US"}
            return httpx.Response(200, json={"items": [
                {"type": "app", "name": title + " Soundtrack", "id": 7},
                {"type": "bundle", "name": title, "id": 8},
                {"type": "app", "name": title, "id": {"1000xRESIST": 1675830, "Circle Empires": 834740}[title]},
            ]})
        app_id = request_app_id(request)
        app_ids.append(app_id)
        return summary(*{1675830: (6917, 7344), 834740: (3766, 4213), 5001890: (0, 0)}[app_id])

    mock_steam(monkeypatch, respond)
    steam_copy = steam(1675830)
    offers = [GAME, GOG, steam_copy, replace(GAME, key="epic-3"), steam(5001890),
              replace(steam_copy, url=steam_copy.url + "1000xRESIST/")]
    enriched = await reviews.enrich_reviews(offers)
    assert sorted(titles) == ["1000xRESIST", "Circle Empires"]
    assert sorted(app_ids) == [834740, 1675830, 5001890]
    counts = [(6917, 7344), (3766, 4213), (6917, 7344), (6917, 7344), (0, 0), (6917, 7344)]
    assert enriched == [
        replace(offer, positive_reviews=positive, total_reviews=total)
        for offer, (positive, total) in zip(offers, counts, strict=True)
    ]
    assert all(offer.positive_reviews is None for offer in offers)


async def test_bunnyhop_skips_higher_ranked_different_games_and_keeps_confirmed_zero(monkeypatch):
    bunnyhop = replace(GAME, title="Bunnyhop", url="https://store.epicgames.com/en-US/p/bunnyhop-a179fb")

    def respond(request):
        if request.url.host == "store.steampowered.com":
            assert request.url.params["term"] == "Bunnyhop"
            return httpx.Response(200, json={"items": [
                {"type": "app", "name": "Bunny Hop", "id": 1410070},
                {"type": "app", "name": "BUNNY-HOP", "id": 1619810},
                {"type": "app", "name": "Bunnyhop", "id": 5001890},
                {"type": "app", "name": "Bunny Hop League", "id": 429780},
            ]})
        assert request_app_id(request) == 5001890
        return summary(0, 0)

    mock_steam(monkeypatch, respond)
    assert await reviews.enrich_reviews([replace(bunnyhop, reviews_unavailable=True)]) == [
        replace(bunnyhop, positive_reviews=0, total_reviews=0, reviews_unavailable=False),
    ]


@pytest.mark.parametrize("items", [
    [], [{"name": "1000xRESIST 2", "type": "app", "id": 123}],
    [{"name": GAME.title, "type": "app", "id": i} for i in [1, 2]],
    [{"name": GAME.title, "type": "package", "id": 123}],
])
async def test_missing_or_ambiguous_results_do_not_guess_an_app_or_retry(monkeypatch, items):
    def respond(request):
        assert request.url.params["term"] == GAME.title
        return httpx.Response(200, json={"items": items})

    mock_steam(monkeypatch, respond)
    offers = [GAME, steam(0), steam(2**32), steam("bad"), replace(steam(1), url="https://evil.example/app/1/")]
    assert await reviews.enrich_reviews(offers) == offers


@pytest.mark.parametrize("bad", [
    httpx.Response(503), httpx.Response(302, headers={"Location": "https://example.com"}),
    httpx.Response(200, content=b"broken"), httpx.Response(200, json=[]),
    httpx.Response(200, content=b" " * reviews._MAX_RESPONSE_BYTES + b'{"items":[]}'),
    httpx.Response(200, json={"items": [None]}),
    httpx.Response(200, json={"items": [{"name": GAME.title, "type": "app", "id": False}]}),
    httpx.Response(200, json={"items": [{"name": GAME.title, "type": "app", "id": 2**32}]}),
    httpx.ConnectError("unreachable"), TimeoutError(),
])
async def test_invalid_search_results_do_not_block_other_games(monkeypatch, bad):
    def respond(request):
        if request.url.host == "store.steampowered.com":
            if isinstance(bad, Exception):
                raise bad
            return bad
        assert request_app_id(request) == 1
        return summary(0, 2)

    mock_steam(monkeypatch, respond)
    assert await reviews.enrich_reviews([GAME, steam(1)]) == [
        replace(GAME, reviews_unavailable=True), replace(steam(1), positive_reviews=0, total_reviews=2),
    ]


@pytest.mark.parametrize("bad", [
    httpx.Response(200, json={"response": {}}), httpx.Response(200, json={"response": None}),
    summary(-1, 2), summary(2, 1), summary(0, 2**32), summary(True, 1), summary(1, "2"),
])
async def test_invalid_totals_are_unavailable_instead_of_zero(monkeypatch, bad):
    mock_steam(monkeypatch, lambda request: bad)
    assert await reviews.enrich_reviews([steam(1)]) == [replace(steam(1), reviews_unavailable=True)]


async def test_api_throttling_stops_following_batches_and_preserves_successes(monkeypatch):
    calls = []

    def respond(request):
        app_id = request_app_id(request)
        calls.append(app_id)
        return summary(1, 2) if app_id == 2 else httpx.Response(429)

    mock_steam(monkeypatch, respond)
    result = await reviews.enrich_reviews([steam(i) for i in range(1, 8)])
    assert sorted(calls) == [1, 2, 3]
    assert result[1] == replace(steam(2), positive_reviews=1, total_reviews=2)
    assert all(o.reviews_unavailable for o in result if o.key != "steam-2")


async def test_caps_independent_search_and_review_traffic_per_poll(monkeypatch):
    active = peak = 0
    searches, summaries = [], []

    async def respond(request):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0)
        active -= 1
        if request.url.host == "store.steampowered.com":
            title = request.url.params["term"]
            searches.append(title)
            return httpx.Response(200, json={"items": [{"type": "app", "name": title, "id": int(title)}]})
        summaries.append(request_app_id(request))
        return summary(1, 1)

    mock_steam(monkeypatch, respond)
    offers = [steam(44)] + [replace(GAME, title=str(i)) for i in range(1, 15)]
    result = await reviews.enrich_reviews(offers)
    assert peak == 3
    assert len(searches) == len(summaries) == 12
    assert [o.reviews_unavailable for o in result] == [False] * 12 + [True] * 3
