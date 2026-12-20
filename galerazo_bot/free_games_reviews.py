"""Resolve public game titles and fetch aggregate Steam reviews once per poll."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import replace
from itertools import batched, islice

import httpx

from .free_games_feed import Offer


_SEARCH = "https://store.steampowered.com/api/storesearch/"
_REVIEWS = "https://api.steampowered.com/IUserReviewsService/GetAppReviews/v1/"
_MAX_PER_ENDPOINT = 12
_CONCURRENCY = 3
_MAX_RESPONSE_BYTES = 128 * 1024


async def _read(client: httpx.AsyncClient, url: str, params: dict[str, str]) -> dict:
    data = bytearray()
    async with asyncio.timeout(8), client.stream("GET", url, params=params) as response:
        response.raise_for_status()
        async for chunk in response.aiter_bytes():
            if len(data) + len(chunk) > _MAX_RESPONSE_BYTES:
                raise ValueError("Steam response too large")
            data.extend(chunk)
    payload = json.loads(data)
    if not isinstance(payload, dict):
        raise ValueError("Invalid Steam response")
    return payload


async def _search(client: httpx.AsyncClient, title: str) -> int | None:
    data = await _read(client, _SEARCH, {"term": title, "l": "english", "cc": "US"})
    items = data.get("items")
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise ValueError("Invalid Steam search results")
    matches = [item.get("id") for item in items if item.get("type") == "app" and item.get("name") == title]
    if len(matches) != 1:
        return None
    app_id = matches[0]
    if type(app_id) is not int or not 0 < app_id < 2**32:
        raise ValueError("Invalid Steam app ID")
    return app_id


async def _summary(client: httpx.AsyncClient, app_id: int) -> tuple[int, int]:
    # Steamworks IUserReviewsService. Zero page size defaults to 20, so request just one.
    query = {
        "appid": app_id, "languages": ["all"], "day_range": 0,
        "review_type": 0, "purchase_type": 1, "num_per_page": 1,
    }
    data = await _read(client, _REVIEWS, {"input_json": json.dumps(query, separators=(",", ":"))})
    try:
        summary = data["response"]["query_summary"]
        positive, total = summary["total_positive"], summary["total_reviews"]
    except (KeyError, TypeError) as exc:
        raise ValueError("Missing Steam review totals") from exc
    if type(positive) is not int or type(total) is not int or not 0 <= positive <= total < 2**32:
        raise ValueError("Invalid Steam review totals")
    return positive, total


async def _batch[K, V](keys: Iterable[K], lookup: Callable[[K], Awaitable[V]]) -> dict[K, V]:
    """Missing keys represent temporary failures. A successful search can return None."""
    results = {}
    limited = False

    async def fetch(key: K) -> None:
        nonlocal limited
        try:
            results[key] = await lookup(key)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 429:
                limited = True
        except (httpx.RequestError, TimeoutError, ValueError, RecursionError):
            pass

    for group in batched(islice(dict.fromkeys(keys), _MAX_PER_ENDPOINT), _CONCURRENCY):
        await asyncio.gather(*(fetch(key) for key in group))
        if limited:
            break
    return results


def _reference(offer: Offer) -> int | str | None:
    if offer.store in {"Epic Games Store", "GOG"}:
        return offer.title
    match = re.match(r"https://store\.steampowered\.com/app/([1-9][0-9]{0,9})(?:/|$)", offer.url)
    if offer.store == "Steam" and match and int(match[1]) < 2**32:
        return int(match[1])
    return None


async def enrich_reviews(offers: list[Offer]) -> list[Offer]:
    references = [_reference(offer) for offer in offers]
    async with httpx.AsyncClient(timeout=5, headers={"Accept-Encoding": "identity"}) as client:
        titles = (ref for ref in references if isinstance(ref, str))
        matches = await _batch(titles, lambda title: _search(client, title))
        ids = [matches.get(ref) if isinstance(ref, str) else ref for ref in references]
        summaries = await _batch((app_id for app_id in ids if app_id is not None), lambda key: _summary(client, key))

    enriched = []
    for offer, ref, app_id in zip(offers, references, ids, strict=True):
        positive, total = summaries.get(app_id, (None, None))
        unavailable = (isinstance(ref, str) and ref not in matches) or (app_id is not None and app_id not in summaries)
        enriched.append(replace(offer, positive_reviews=positive, total_reviews=total, reviews_unavailable=unavailable))
    return enriched
