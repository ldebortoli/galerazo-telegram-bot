"""Fill missing Epic list prices from one shared GamerPower game snapshot."""

from __future__ import annotations

import asyncio
import json
import re
from collections import Counter
from dataclasses import replace
from datetime import UTC, date, datetime

import httpx

from .free_games import _normalize
from .free_games_feed import Offer


_URL = "https://www.gamerpower.com/api/giveaways?platform=epic-games-store&type=game"
_MAX_BYTES = 128 * 1024
type PriceKey = tuple[str, date]


def _index(rows: object) -> dict[PriceKey, str | None]:
    if not isinstance(rows, list):
        raise ValueError("Invalid GamerPower list")
    prices = {}
    for row in rows:
        if not isinstance(row, dict) or not all(
            isinstance(row.get(field), str) for field in ("type", "status", "platforms", "title", "end_date", "worth")
        ):
            raise ValueError("Invalid GamerPower row")
        if row["type"] != "Game" or row["status"] != "Active" or row["platforms"] != "PC, Epic Games Store":
            continue
        if row["end_date"] == "N/A":
            continue
        # GamerPower rounds the deadline to the end of the day. Keep the original store time.
        day = datetime.strptime(row["end_date"], "%Y-%m-%d %H:%M:%S").date()
        key = (_normalize(row["title"].removesuffix(" (Epic Games) Giveaway")), day)
        prices[key] = None if key in prices else row["worth"]
    return prices


async def _fetch() -> dict[PriceKey, str | None]:
    data = bytearray()
    async with asyncio.timeout(8), httpx.AsyncClient(timeout=5, headers={"Accept-Encoding": "identity"}) as client:
        async with client.stream("GET", _URL) as response:
            response.raise_for_status()
            if response.status_code == 201:  # GamerPower's documented "no active giveaways".
                return {}
            async for chunk in response.aiter_bytes():
                if len(data) + len(chunk) > _MAX_BYTES:
                    raise ValueError("GamerPower response too large")
                data.extend(chunk)
    return _index(json.loads(data))


def _key(offer: Offer) -> PriceKey:
    return _normalize(offer.title), offer.end.astimezone(UTC).date()


def _needs_price(offer: Offer) -> bool:
    return offer.store == "Epic Games Store" and offer.price_cents is None


def _with_price(offer: Offer, worth: str | None) -> Offer:
    if worth is None or worth == "N/A":
        return replace(offer, price_unavailable=False)
    match = re.fullmatch(r"\$([0-9]{1,5})\.([0-9]{2})", worth)
    if not match:
        return replace(offer, price_unavailable=True)
    cents = int(match[1]) * 100 + int(match[2])
    return replace(offer, price_cents=cents, price_from_gamerpower=True, price_unavailable=False)


async def enrich_prices(offers: list[Offer]) -> list[Offer]:
    """Only exact, unique matches can supply a price. Never replace an existing price."""
    if not any(map(_needs_price, offers)):
        return offers
    try:
        prices = await _fetch()
    except (httpx.HTTPError, TimeoutError, ValueError, RecursionError):
        return [replace(o, price_unavailable=True) if _needs_price(o) else o for o in offers]
    targets = Counter(_key(o) for o in offers if o.store == "Epic Games Store")
    result = []
    for offer in offers:
        if _needs_price(offer):
            key = _key(offer)
            offer = _with_price(offer, prices.get(key) if targets[key] == 1 else None)
        result.append(offer)
    return result
