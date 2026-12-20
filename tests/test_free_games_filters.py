from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telegram import Chat

from galerazo_bot import free_games as games, telegram_bot as bot
from galerazo_bot.command_handlers.free_games import handle_free_games_menu
from galerazo_bot.commands import handle_command_async
from galerazo_bot.database import Database
from galerazo_bot.roles import UserLevel
from tests.test_free_games import EPIC, NOW, STEAM, context, db, receipts, snapshot


def test_upgrade_preserves_activation_price_and_terms_then_migrates_new_options(db):
    store = games.FreeGamesStore(db)
    store.change("-1", ("1",))
    store.change("-1", ("price", "499"))
    store.add_filter("-1", "-", "DLC")
    previous = store.preferences("-1")
    with db._connect() as conn:
        for column in ("min_positive", "min_reviews", "allow_unknown", "stores"):
            conn.execute(f"ALTER TABLE free_game_settings DROP COLUMN {column}")
    store = games.FreeGamesStore(Database(db.path))
    assert store.preferences("-1") == previous
    assert not previous.needs_reviews and not previous.allow_unknown
    assert previous.stores == {"steam", "epic", "gog"}
    store.change("-1", ("store", "gog", "0"))
    store.change("-1", ("unknown", "1"))
    store.set_review_limits("-1", 71, 121)
    db.migrate_chat_id("-1", "-2")
    assert store.preferences("-2") == replace(
        previous, min_positive=71, min_reviews=121, allow_unknown=True, stores=frozenset({"steam", "epic"}),
    )


@pytest.mark.parametrize(("positive", "total", "allow", "expected"), [
    (70, 100, False, True), (6999, 10000, True, False), (99, 99, True, False),
    (0, 0, True, False), (0, 100, True, False), (None, None, True, True),
    (None, None, False, False), (None, 100, False, False), (100, 100, True, True),
])
def test_exact_review_proportion_and_known_count_always_apply(positive, total, allow, expected):
    prefs = games.Preferences(min_reviews=100, min_positive=70, allow_unknown=allow)
    assert prefs.matches(replace(STEAM, positive_reviews=positive, total_reviews=total)) is expected


def test_zero_reviews_and_unknown_price_are_distinct_from_service_outages():
    unknown = replace(EPIC, price_unavailable=True, reviews_unavailable=True)
    zero = replace(STEAM, total_reviews=0, positive_reviews=0)
    strict = games.Preferences(min_price=499, min_positive=70)
    assert strict.matches(zero) is False
    assert strict.matches(unknown) is None
    assert strict.matches(replace(unknown, price_unavailable=False)) is False
    assert games.Preferences().matches(unknown) is True
    tolerant = replace(strict, allow_unknown=True)
    assert tolerant.matches(unknown) and tolerant.matches(zero)
    assert not tolerant.matches(replace(unknown, price_cents=498))
    assert not tolerant.matches(replace(unknown, positive_reviews=6, total_reviews=10))
    assert not replace(tolerant, stores=frozenset({"steam"})).matches(unknown)
    assert not replace(tolerant, filters=(games.GameFilter(1, "-", "Sky"),)).matches(unknown)


async def test_custom_command_requires_valid_limits_and_keeps_other_group_settings(db):
    store = games.FreeGamesStore(db)
    store.change("-1", ("price", "999"))
    store.add_filter("-1", "-", "demo")
    original = store.preferences("-1")
    show = AsyncMock(return_value=True)

    async def command(args):
        return await handle_command_async(
            f"/juegosgratis {args}", "123", db, chat_id="-1", chat_type="group",
            user_level=UserLevel.ADMIN, send_free_games_menu=show,
        )

    for invalid in ("101% 80", "80% 1000000", "75% -1", "80 200", "70%", "75% 100 extra"):
        assert "/juegosgratis 70% 100" in await command(invalid)
    show.assert_not_awaited()
    assert store.preferences("-1") == original
    for args, positive, reviews in (("87% 345", 87, 345), ("100 % 999999", 100, 999999), ("0% 0", 0, 0)):
        assert await command(args) is None
        assert store.preferences("-1") == replace(original, min_positive=positive, min_reviews=reviews)
    assert show.await_count == 3
    assert store.preferences("-2") == games.Preferences()
    assert store.subscribers() == []


async def test_filter_menu_uses_actual_button_payloads_and_idempotent_selections(db):
    store = games.FreeGamesStore(db)
    message = SimpleNamespace(chat=Chat(-1, "group"), edit_text=AsyncMock())

    async def tap(action="", *, changed=False):
        if action:
            buttons = message.edit_text.await_args.kwargs["reply_markup"].inline_keyboard
            assert f"config:freegames:{action}" in {b.callback_data for row in buttons for b in row}
        payload = ("freegames", *action.split(":")) if action else ("freegames",)
        result = await bot._handle_config_callback(db, message, payload)
        assert bool(result) == changed
        return message.edit_text.await_args.args[0]

    await tap()
    assert "<code>/juegosgratis 70% 100</code>" in await tap("show:filters")
    assert "70%" in await tap("preset:70:100", changed=True)
    assert "100" in await tap("preset:70:100")
    assert "0%" in await tap("preset:0:0", changed=True)
    for key, value in (("positive", "80"), ("reviews", "500"), ("price", "499"), ("unknown", "1")):
        await tap(f"show:{key}")
        await tap(f"{key}:{value}", changed=True)
    await tap("show:stores")
    for key in games.STORES:
        text = await tap(f"store:{key}:0", changed=True)
    assert "⚠️ 0/3" in text and not store.preferences("-1").stores
    assert store.change("-1", ("1",))
    assert store.subscribers() == []
    assert "Epic Games Store" in await tap("store:epic:1", changed=True)
    assert store.subscribers() == ["-1"]
    assert not store.change("-1", ("store", "epic", "1"))
    assert "≥ 80%" in await tap("show:filters")
    assert store.preferences("-1") == games.Preferences(
        enabled_since=NOW.timestamp(), min_positive=80, min_reviews=500, min_price=499,
        allow_unknown=True, stores=frozenset({"epic"}),
    )
    message.edit_text.reset_mock()
    for payload in ("store:other:0", "store:epic:2", "positive:101", "show:fake", "preset:70:5", "unknown:2"):
        assert await bot._handle_config_callback(db, message, ("freegames", *payload.split(":"))) is None
    message.edit_text.assert_not_awaited()


@pytest.mark.parametrize(("chat_id", "kind"), [(-4, "channel"), (5, "private")])
async def test_no_change_from_an_unsupported_chat(db, chat_id, kind):
    message = SimpleNamespace(chat=Chat(chat_id, kind), edit_text=AsyncMock())
    assert await handle_free_games_menu(db, message, ("preset", "70", "100")) is None
    message.edit_text.assert_not_awaited()
    assert games.FreeGamesStore(db).preferences(str(chat_id)) == games.Preferences()


async def test_shared_queries_filter_cheap_old_and_unwanted_games_before_steam(db, monkeypatch):
    store = games.FreeGamesStore(db)
    for chat_id in ("-1", "-2"):
        store.change(chat_id, ("1",))
        store.change(chat_id, ("price", "499"))
        store.set_review_limits(chat_id, 70, 100)
        store.add_filter(chat_id, "-", "banned")
    store.change("-2", ("positive", "90"))
    request = snapshot(
        monkeypatch, STEAM, EPIC, replace(STEAM, key="cheap", price_cents=199),
        replace(STEAM, key="old", start=NOW - timedelta(seconds=1)),
        replace(STEAM, key="no-price", price_cents=None), replace(STEAM, key="banned", title="Banned Game"),
    )
    prices = AsyncMock(side_effect=lambda offers: [
        replace(o, price_cents=1999, price_from_gamerpower=True) if o == EPIC else o for o in offers
    ])
    reviews = AsyncMock(side_effect=lambda offers: [
        replace(o, positive_reviews=94 if o.store == EPIC.store else 80, total_reviews=100) for o in offers
    ])
    monkeypatch.setattr(bot, "enrich_prices", prices)
    monkeypatch.setattr(bot, "enrich_reviews", reviews)
    ctx = context(db)
    await bot._free_games_job(ctx)
    request.assert_awaited_once_with()
    prices.assert_awaited_once()
    reviews.assert_awaited_once()
    assert [o.key for o in reviews.await_args.args[0]] == [EPIC.key, STEAM.key]
    first, second = [call.kwargs["text"] for call in ctx.bot.send_message.await_args_list]
    assert "80% 👍 (100)" in first and "Ships" not in second
    for text in (first, second):
        assert "US$ 19.99" in text and "94% 👍 (100)" in text
        assert text.count('href="https://www.gamerpower.com/"') == 1
        assert EPIC.url in text and "Banned" not in text
    await bot._free_games_job(ctx)
    assert ctx.bot.send_message.await_count == 2
    assert request.await_count == 2 and prices.await_count == reviews.await_count == 1


async def test_temporary_outage_retries_only_strict_groups_and_keeps_the_receipt(db, monkeypatch):
    store = games.FreeGamesStore(db)
    for chat_id in ("-1", "-2"):
        store.change(chat_id, ("1",))
        store.change(chat_id, ("price", "499"))
        store.set_review_limits(chat_id, 0, 100)
    store.change("-2", ("unknown", "1"))
    snapshot(monkeypatch, EPIC)
    priced = replace(EPIC, price_cents=499)
    prices = AsyncMock(side_effect=[[replace(EPIC, price_unavailable=True)], [priced]])
    ratings = AsyncMock(side_effect=[
        [replace(EPIC, price_unavailable=True, reviews_unavailable=True)],
        [replace(priced, positive_reviews=5, total_reviews=100)],
    ])
    monkeypatch.setattr(bot, "enrich_prices", prices)
    monkeypatch.setattr(bot, "enrich_reviews", ratings)
    ctx = context(db)
    await bot._free_games_job(ctx)
    assert receipts(db) == [("-2", EPIC.key, "sent")]
    await bot._free_games_job(ctx)
    assert receipts(db) == [("-1", EPIC.key, "sent"), ("-2", EPIC.key, "sent")]
    assert [call.kwargs["chat_id"] for call in ctx.bot.send_message.await_args_list] == [-2, -1]


async def test_new_limits_during_a_poll_defer_until_the_missing_data_can_be_checked(db, monkeypatch):
    store = games.FreeGamesStore(db)
    store.change("-1", ("1",))
    prices, reviews = AsyncMock(), AsyncMock()
    monkeypatch.setattr(bot, "enrich_prices", prices)
    monkeypatch.setattr(bot, "enrich_reviews", reviews)
    offers = await bot._complete_free_game_offers(store, [EPIC, STEAM])
    prices.assert_not_awaited()
    reviews.assert_not_awaited()
    store.change("-1", ("price", "499"))
    store.set_review_limits("-1", 70, 0)
    assert store.claim("-1", offers) == []
    assert receipts(db) == []
    assert store.lookup_needs([EPIC, STEAM]) == ({EPIC.key}, {EPIC.key, STEAM.key})
