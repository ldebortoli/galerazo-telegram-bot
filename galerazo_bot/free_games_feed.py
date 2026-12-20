"""One public FreeSteamGames.now snapshot shared by all subscribed groups."""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx


FEED_URL = "https://www.freesteamgames.now/api/offers"
MAX_FEED_BYTES = 512 * 1024
# Only allow actual store pages. GOG sometimes requires claiming from its homepage banner.
_STORES = {
    "steam": ("Steam", r"https://store\.steampowered\.com/app/[0-9]+(?:/[a-zA-Z0-9_-]+)?/?"),
    "epic": ("Epic Games Store", r"https://store\.epicgames\.com/(?:en-US/)?p/[a-zA-Z0-9_-]+/?"),
    "gog": ("GOG", r"https://www\.gog\.com/(?:en/)?(?:#giveaway|game/[a-zA-Z0-9_-]+/?)"),
}


@dataclass(frozen=True)
class Offer:
    key: str
    title: str
    store: str
    url: str
    start: datetime
    end: datetime
    price_cents: int | None = None
    positive_reviews: int | None = None
    total_reviews: int | None = None
    reviews_unavailable: bool = False
    price_from_gamerpower: bool = False
    price_unavailable: bool = False


class FeedError(Exception):
    """An unavailable or invalid feed must not be treated as a successful empty check."""


def _timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("Missing time zone")
    return parsed.astimezone(UTC)


def _offer(item: object, now: datetime) -> Offer | None:
    if not isinstance(item, dict) or item.get("category") != "keep" or item.get("offerType") != "free-to-keep":
        return None
    try:
        store, pattern = _STORES[item["store"]]
        key = item["id"]
        title = " ".join(item["title"].split())
        # Remove tracking, forced country and language parameters before sharing a link.
        url = item["claimUrl"].partition("?")[0]
        start = _timestamp(item["start"])
        end = _timestamp(item["end"])
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,200}", key) or not start <= now < end:
            return None
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return None
    if not title or len(title) > 200 or not title.isprintable() or not re.fullmatch(pattern, url):
        return None

    price_cents = None
    price = item.get("originalPrice")
    if item.get("region") == "US" and isinstance(price, str):
        match = re.fullmatch(r"\$([0-9]{1,5})\.([0-9]{2})", price)
        if match:
            price_cents = int(match[1]) * 100 + int(match[2])
    return Offer(key, title, store, url, start, end, price_cents)


def _parse_offers(payload: object, now: datetime) -> list[Offer]:
    if not isinstance(payload, dict) or not isinstance(payload.get("offers"), list):
        raise FeedError("Missing offers list")
    offers = {}
    for item in payload["offers"]:
        offer = _offer(item, now)
        if offer is not None:
            offers.setdefault(offer.key, offer)
    return sorted(offers.values(), key=lambda offer: offer.start)


async def fetch_offers() -> list[Offer]:
    data = bytearray()
    try:
        async with asyncio.timeout(20), httpx.AsyncClient(timeout=10) as client:
            async with client.stream("GET", FEED_URL, headers={"Accept-Encoding": "identity"}) as response:
                response.raise_for_status()
                async for chunk in response.aiter_bytes():
                    if len(data) + len(chunk) > MAX_FEED_BYTES:
                        raise FeedError("Feed size limit exceeded")
                    data.extend(chunk)
        return _parse_offers(json.loads(data), datetime.now(UTC))
    except (httpx.HTTPError, TimeoutError, ValueError, RecursionError) as exc:
        raise FeedError("Could not read FreeSteamGames.now") from exc
