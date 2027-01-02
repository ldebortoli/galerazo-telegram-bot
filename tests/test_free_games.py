from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telegram import Chat
from telegram.error import BadRequest, Forbidden, RetryAfter, TimedOut

from galerazo_bot import free_games as games, telegram_bot as bot
from galerazo_bot.command_handlers.free_games import menu, send_free_games_menu
from galerazo_bot.commands import handle_command_async
from galerazo_bot.database import Database
from galerazo_bot.free_games_feed import FeedError, Offer
from galerazo_bot.i18n import t
from galerazo_bot.roles import UserLevel
from galerazo_bot.telegram_retry import NO_TIMEOUT_RETRY


NOW = datetime(2026, 12, 19, 14, tzinfo=UTC)
STEAM = Offer("steam-1", "Ships & <Trains>", "Steam", "https://store.steampowered.com/app/1/",
              NOW, NOW + timedelta(days=1), 499)
EPIC = Offer("epic-1", "Sky", "Epic Games Store", "https://store.epicgames.com/en-US/p/sky",
             NOW, NOW + timedelta(hours=12))


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(games, "time", NOW.timestamp)
    database = Database(tmp_path / "bot.sqlite3")
    for chat_id, kind in (("-1", "group"), ("-2", "supergroup"), ("-3", "supergroup"),
                          ("-4", "channel"), ("5", "private")):
        database.register_chat(chat_id, kind)
    return database


def context(db):
    return SimpleNamespace(application=SimpleNamespace(bot_data={"db": db}),
                           bot=SimpleNamespace(send_message=AsyncMock()))


def snapshot(monkeypatch, *offers):
    request = AsyncMock(return_value=list(offers))
    monkeypatch.setattr(bot, "fetch_offers", request)
    return request


def receipts(db):
    with db._connect() as conn:
        return [tuple(row) for row in conn.execute(
            "SELECT chat_id, offer_id, status FROM free_game_deliveries ORDER BY chat_id, offer_id"
        )]


async def test_activation_only_in_the_selected_group_and_no_http_without_subscribers(db, monkeypatch):
    store = games.FreeGamesStore(db)
    ctx = context(db)
    request = snapshot(monkeypatch, STEAM)
    assert store.preferences("-1") == games.Preferences()
    for chat_id in ("-3", "-4", "5"):
        store.change(chat_id, ("1",))
    db.mark_chat_inactive("-3", "left")
    db.block_user("5", "100")
    await bot._free_games_job(ctx)
    request.assert_not_awaited()
    assert not store.change("-1", ("0",))
    assert not store.change("-1", ("price", "0"))
    assert store.change("-1", ("1",))
    assert store.subscribers() == ["-1"]
    assert not store.change("-1", ("1",))
    assert store.preferences("-2").enabled_since is None
    assert store.change("-1", ("0",))
    assert store.subscribers() == []
    ctx.bot.send_message.assert_not_awaited()


async def test_personal_filters_lookups_and_receipts_are_independent_of_groups_and_other_users(db, monkeypatch):
    db.register_chat("6", "private")
    db.set_chat_language("5", "en")
    store = games.FreeGamesStore(db)
    store.change("-1", ("1",))
    store.change("-1", ("store", "epic", "0"))
    for user in ("5", "6"):
        store.change(user, ("1",))
    store.set_review_limits("5", 70, 100)
    store.change("5", ("price", "999"))
    store.add_filter("5", "+", "Epic")
    store.add_filter("6", "-", "Sky")
    request = snapshot(monkeypatch, STEAM, EPIC, replace(EPIC, key="prior", start=NOW - timedelta(seconds=1)))
    priced = replace(EPIC, price_cents=1999)
    prices = AsyncMock(side_effect=lambda offers: [priced if o == EPIC else o for o in offers])
    reviews = AsyncMock(return_value=[replace(priced, total_reviews=100, positive_reviews=70)])
    monkeypatch.setattr(bot, "enrich_prices", prices)
    monkeypatch.setattr(bot, "enrich_reviews", reviews)
    ctx = context(db)
    await bot._free_games_job(ctx)
    request.assert_awaited_once_with()
    prices.assert_awaited_once()
    reviews.assert_awaited_once_with([priced])
    messages = {c.kwargs["chat_id"]: c.kwargs["text"] for c in ctx.bot.send_message.await_args_list}
    assert messages.keys() == {-1, 5, 6}
    assert messages[-1] == messages[6] == games.announcement("es", [STEAM])
    assert messages[5] == games.announcement("en", reviews.return_value)
    assert ("5", EPIC.key, "sent") in receipts(db)
    assert ("6", EPIC.key, "filtered") in receipts(db)
    assert all(key != "prior" for _, key, _ in receipts(db))
    restarted = context(Database(db.path))
    await bot._free_games_job(restarted)
    restarted.bot.send_message.assert_not_awaited()
    prices.assert_awaited_once()
    reviews.assert_awaited_once()


@pytest.mark.parametrize("reason", ["disabled", "blocked", "inactive"])
async def test_private_subscription_is_rechecked_if_access_changes_during_poll(db, monkeypatch, reason):
    store = games.FreeGamesStore(db)
    store.change("5", ("1",))
    store.set_review_limits("5", 70, 100)
    assert store.subscribers() == ["5"]
    assert store.lookup_needs([STEAM]) == (set(), {STEAM.key})

    async def revoke():
        if reason == "disabled":
            store.change("5", ("0",))
        elif reason == "blocked":
            db.block_user("5", "100")
        else:
            db.mark_chat_inactive("5", "blocked bot")
        return [STEAM]

    monkeypatch.setattr(bot, "fetch_offers", revoke)
    reviews = AsyncMock()
    monkeypatch.setattr(bot, "enrich_reviews", reviews)
    ctx = context(db)
    await bot._free_games_job(ctx)
    assert not store.subscribers()
    reviews.assert_not_awaited()
    ctx.bot.send_message.assert_not_awaited()
    assert receipts(db) == []
    assert not store.claim("5", [replace(STEAM, total_reviews=100, positive_reviews=90)])


async def test_command_and_menu_filters_survive_restart_remove_only_the_selected_rule(db):
    store = games.FreeGamesStore(db)
    message = SimpleNamespace(chat=Chat(-1, "group"), reply_text=AsyncMock(), edit_text=AsyncMock())

    async def command(args="", sender=None):
        return await handle_command_async(
            f"/juegosgratis {args}", "100", db, chat_id="-1", chat_type="group",
            user_level=UserLevel.ADMIN, send_free_games_menu=sender,
        )

    def show():
        return send_free_games_menu(db, message)

    assert await command("+ Steam") == t("es", "config.not_configured")
    assert await command(sender=show) is None
    assert message.reply_text.await_args.kwargs["reply_markup"].inline_keyboard[0][1].text == "[ No ]"
    assert await command("+  Epic    Games", show) is None
    assert await command("-<Space & Moon>", show) is None
    text = message.reply_text.await_args.args[0]
    assert "Epic Games" in text and "&lt;Space &amp; Moon&gt;" in text
    assert message.reply_text.await_args.kwargs["parse_mode"] == "HTML"
    rules = games.FreeGamesStore(Database(db.path)).preferences("-1").filters
    assert [(r.sign, r.term) for r in rules] == [("+", "Epic Games"), ("-", "<Space & Moon>")]
    assert not store.subscribers()
    for args in ("+ epic GAMES", "?", "-", "+ " + "a" * 65, "+ a\u202eb"):
        assert "/juegosgratis" in await command(args, show)
    assert store.preferences("-1").filters == rules
    assert not store.change("-2", ("remove", str(rules[0].id)))
    callback = bot._handle_config_callback
    update = t("es", "config.updated")
    assert await callback(db, message, ("freegames", "1")) == update
    assert await callback(db, message, ("freegames", "price", "999")) == update
    assert store.preferences("-1").min_price == 999
    assert await callback(db, message, ("freegames", "remove", str(rules[0].id))) == update
    assert store.preferences("-1").filters == rules[1:]
    assert await callback(db, message, ("freegames", "remove", str(rules[0].id))) is None
    assert store.preferences("-1").filters == rules[1:]
    for invalid in (("foo",), ("price", "123"), ("remove", "1.0"), ("remove", "1", "2")):
        assert await callback(db, message, ("freegames", *invalid)) is None
    message.edit_text.side_effect = BadRequest("Message is not modified")
    assert await callback(db, message, ("freegames", "1")) is None
    message.edit_text.side_effect = BadRequest("Other failure")
    with pytest.raises(BadRequest, match="Other failure"):
        await callback(db, message, ("freegames",))
    message.reply_text.side_effect = Forbidden("blocked")
    assert await command(sender=show) == t("es", "config.send_failed")


def test_unicode_substring_filters_are_literal_alternatives_exclusions_win(db):
    store = games.FreeGamesStore(db)
    assert store.add_filter("-1", "+", "ＳＴＥＡＭ")
    assert not store.add_filter("-1", "+", "steam")
    assert store.preferences("-1").matches(STEAM)
    assert not store.preferences("-1").matches(EPIC)
    assert store.add_filter("-1", "+", "sKy")
    assert store.add_filter("-1", "-", ".*")
    assert store.preferences("-1").matches(EPIC)
    assert store.add_filter("-1", "-", "epIC games")
    assert not store.preferences("-1").matches(EPIC)
    assert store.add_filter("-1", "-", "& <tra")
    assert not store.preferences("-1").matches(STEAM)
    assert store.preferences("-2").matches(STEAM)
    assert games.Preferences(min_price=499).matches(STEAM)
    assert not games.Preferences(min_price=999).matches(STEAM)
    assert not games.Preferences(min_price=499).matches(EPIC)


async def test_one_query_distinct_digests_no_old_expired_or_filtered_replays(db, monkeypatch):
    store = games.FreeGamesStore(db)
    for chat in ("-1", "-2"):
        store.change(chat, ("1",))
    db.set_chat_language("-2", "en")
    db.set_chat_announcements_enabled("-1", False)
    store.add_filter("-2", "+", "Epic Games")
    old = replace(STEAM, key="old", title="Before", start=NOW - timedelta(seconds=1))
    request = snapshot(monkeypatch, old, STEAM, EPIC, STEAM, replace(STEAM, key="expired", end=NOW),
                       replace(EPIC, key="future", start=NOW + timedelta(minutes=5)))
    ctx = context(db)
    await bot._free_games_job(ctx)
    request.assert_awaited_once_with()
    first, second = [call.kwargs for call in ctx.bot.send_message.await_args_list]
    assert first["chat_id"] == -1 and first["rate_limit_args"] == NO_TIMEOUT_RETRY
    assert first["parse_mode"] == "HTML" and first["link_preview_options"].is_disabled
    assert first["text"].count("Ships &amp; &lt;Trains&gt;") == 1
    assert f'href="{STEAM.url}"' in first["text"] and "Sky" in first["text"]
    assert t("es", "free_games.title") in first["text"] and "US$ 4.99" in first["text"]
    assert "2026-12-20 14:00 UTC" in first["text"] and "Before" not in first["text"]
    assert second["chat_id"] == -2 and "Sky" in second["text"]
    assert t("en", "free_games.title") in second["text"] and "Ships" not in second["text"]
    assert receipts(db) == [("-1", "epic-1", "sent"), ("-1", "steam-1", "sent"),
                            ("-2", "epic-1", "sent"), ("-2", "steam-1", "filtered")]
    store.change("-2", ("remove", str(store.preferences("-2").filters[0].id)))
    after_restart = context(Database(db.path))
    await bot._free_games_job(after_restart)
    after_restart.bot.send_message.assert_not_awaited()
    monkeypatch.setattr(games, "time", (NOW + timedelta(days=10)).timestamp)
    assert store.subscribers() == ["-1", "-2"]
    assert receipts(db) == []


async def test_offline_feed_and_known_failures_retry_only_undelivered_groups(db, monkeypatch):
    ctx = context(db)
    store = games.FreeGamesStore(db)
    for chat in ("-1", "-2", "-3"):
        store.change(chat, ("1",))
    request = snapshot(monkeypatch, STEAM)
    request.side_effect = FeedError("Invalid response")
    await bot._free_games_job(ctx)
    ctx.bot.send_message.assert_not_awaited()
    assert receipts(db) == []
    request.side_effect = None
    ctx.bot.send_message.side_effect = [BadRequest("Slow mode"), Forbidden("kicked"), None, RetryAfter(5), None]
    for _ in range(3):
        await bot._free_games_job(ctx)
    assert [call.kwargs["chat_id"] for call in ctx.bot.send_message.await_args_list] == [-1, -2, -3, -1, -1]
    assert receipts(db) == [("-1", "steam-1", "sent"), ("-3", "steam-1", "sent")]
    assert store.subscribers() == ["-1", "-3"]


async def test_uncertain_delivery_is_not_repeated_even_after_restart(db, monkeypatch):
    ctx = context(db)
    games.FreeGamesStore(db).change("-1", ("1",))
    snapshot(monkeypatch, STEAM)
    ctx.bot.send_message.side_effect = TimedOut()
    await bot._free_games_job(ctx)
    assert receipts(db) == [("-1", "steam-1", "sending")]
    restarted = context(Database(db.path))
    await bot._free_games_job(restarted)
    restarted.bot.send_message.assert_not_awaited()


async def test_disable_during_fetch_and_reenable_without_retroactive_sends(db, monkeypatch):
    ctx = context(db)
    store = games.FreeGamesStore(db)
    store.change("-1", ("1",))
    store.change("-2", ("1",))

    async def disable_during_fetch():
        store.change("-1", ("0",))
        db.mark_chat_inactive("-2", "left")
        return [STEAM]

    monkeypatch.setattr(bot, "fetch_offers", disable_during_fetch)
    await bot._free_games_job(ctx)
    ctx.bot.send_message.assert_not_awaited()
    monkeypatch.setattr(games, "time", (NOW + timedelta(hours=1)).timestamp)
    store.change("-1", ("1",))
    snapshot(monkeypatch, STEAM)
    await bot._free_games_job(ctx)
    ctx.bot.send_message.assert_not_awaited()


async def test_migration_preserves_original_preferences_receipts_and_new_id_during_send(db, monkeypatch):
    store = games.FreeGamesStore(db)
    store.change("-1", ("1",))
    store.change("-1", ("price", "499"))
    store.add_filter("-1", "+", "Steam")
    store.add_filter("-2", "-", "Steam")
    original = store.preferences("-1")
    assert store.claim("-1", [EPIC, STEAM]) == [STEAM]
    assert store.claim("-1", [STEAM]) == []
    db.migrate_chat_id("-1", "-2")
    store.finish("-1", [STEAM])
    assert store.preferences("-2") == original
    assert receipts(db) == [("-2", "epic-1", "filtered"), ("-2", "steam-1", "sent")]
    assert store.claim("-2", [EPIC, STEAM]) == []
    snapshot(monkeypatch, replace(STEAM, key="new"))
    ctx = context(db)

    async def migrate(**kwargs):
        assert kwargs["chat_id"] == -2
        db.migrate_chat_id("-2", "-3")
        raise Forbidden("removed")

    ctx.bot.send_message.side_effect = migrate
    await bot._free_games_job(ctx)
    assert store.subscribers() == ["-3"]
    assert store.claim("-3", [replace(STEAM, key="new")])


async def test_batches_check_the_latest_filters_and_use_project_topic(db, monkeypatch):
    chat_id = "-1004440313456"
    db.register_chat(chat_id, "supergroup")
    store = games.FreeGamesStore(db)
    store.change(chat_id, ("1",))
    ctx = context(db)
    snapshot(monkeypatch, *[replace(STEAM, key=str(i), title=str(i)) for i in range(7)])

    async def exclude_during_send(**kwargs):
        assert kwargs["message_thread_id"] == 1349
        store.add_filter(chat_id, "-", "6")

    ctx.bot.send_message.side_effect = exclude_during_send
    await bot._free_games_job(ctx)
    first, second = [call.kwargs["text"] for call in ctx.bot.send_message.await_args_list]
    assert first.count(STEAM.url) == 5 and second.count(STEAM.url) == 1
    assert ">5</a>" in second and ">6</a>" not in second
    assert receipts(db)[-1] == (chat_id, "6", "filtered")


def test_filter_limit_and_old_buttons_do_not_remove_a_new_filter(db):
    store = games.FreeGamesStore(db)
    for index in range(games.MAX_FILTERS):
        assert store.add_filter("-1", "+", f"{index:02}" + "🎮" * 62)
    assert not store.add_filter("-1", "+", "another")
    prefs = store.preferences("-1")
    _, markup = menu("es", prefs)
    assert markup.inline_keyboard[-1][0].callback_data == "config:main"
    last = tuple(markup.inline_keyboard[-2][-1].callback_data.split(":")[2:])
    assert last == ("remove", str(prefs.filters[-1].id))
    assert store.change("-1", last)
    assert store.add_filter("-1", "-", "new term")
    assert not store.change("-1", last)
    assert store.preferences("-1").filters[-1].term == "new term"
