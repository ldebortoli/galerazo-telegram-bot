from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telegram import Chat, ChatMember, User

from galerazo_bot import telegram_bot as bot
from galerazo_bot.database import Database
from galerazo_bot.free_games import FreeGamesStore
from galerazo_bot.i18n import t
from galerazo_bot.roles import UserLevel


BOT = User(99, "Bot", True)
GROUP = Chat(-1, "group", title="Group")
SUPERGROUP = Chat(-2, "supergroup", title="Supergroup")


def user(number):
    return User(number, f"Member {number}", False)


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "test.sqlite3")


def context(db):
    settings = SimpleNamespace(telegram_dev_user_ids=frozenset({"5"}))
    state = SimpleNamespace(db=db, bot_user_id=str(BOT.id), settings=settings)
    admins = AsyncMock(return_value=[SimpleNamespace(user=user(4))])
    return SimpleNamespace(application=SimpleNamespace(bot_data={"state": state}),
                           bot=SimpleNamespace(get_chat_administrators=admins))


async def change(db, old, new, actor, chat=GROUP, *, was_member=True, is_member=True):
    event = SimpleNamespace(
        chat=chat, from_user=user(actor) if actor else None,
        old_chat_member=SimpleNamespace(user=BOT, status=old, is_member=was_member),
        new_chat_member=SimpleNamespace(user=BOT, status=new, is_member=is_member),
    )
    await bot._my_chat_member_entrypoint(SimpleNamespace(my_chat_member=event), context(db))


async def test_only_rejoining_transfers_access_to_the_same_configuration_buttons(db):
    ctx = context(db)
    message = SimpleNamespace(chat=GROUP, edit_text=AsyncMock())
    store = FreeGamesStore(db)

    async def tap(actor, value, allowed):
        before = store.preferences("-1")
        query = SimpleNamespace(message=message, data=f"config:freegames:positive:{value}", answer=AsyncMock())
        message.edit_text.reset_mock()
        await bot._config_callback_entrypoint(SimpleNamespace(effective_user=user(actor), callback_query=query), ctx)
        if allowed:
            message.edit_text.assert_awaited_once()
            assert store.preferences("-1").min_positive == value
        else:
            message.edit_text.assert_not_awaited()
            query.answer.assert_awaited_once_with(t("es", "config.permission_popup"))
            assert store.preferences("-1") == before

    await change(db, ChatMember.LEFT, ChatMember.MEMBER, 1)
    await tap(1, 70, True)
    for old, new in (
        (ChatMember.MEMBER, ChatMember.ADMINISTRATOR),
        (ChatMember.ADMINISTRATOR, ChatMember.ADMINISTRATOR),
        (ChatMember.ADMINISTRATOR, ChatMember.MEMBER),
        (ChatMember.MEMBER, ChatMember.RESTRICTED),
        (ChatMember.RESTRICTED, ChatMember.MEMBER),
    ):
        await change(db, old, new, 2)
        assert db.get_chat_added_by_user_id("-1") == "1"
        await tap(2, 90, False)

    await change(db, ChatMember.MEMBER, ChatMember.BANNED, 2)
    await change(db, ChatMember.BANNED, ChatMember.LEFT, 2)
    assert not db.list_active_chats()
    assert db.get_chat_added_by_user_id("-1") == "1"
    await change(db, ChatMember.LEFT, ChatMember.ADMINISTRATOR, 3)
    assert Database(db.path).get_chat_added_by_user_id("-1") == "3"
    assert store.preferences("-1").min_positive == 70
    await tap(1, 80, False)
    await tap(2, 80, False)
    await tap(3, 80, True)
    await tap(4, 90, True)
    await tap(5, 95, True)


async def test_supergroup_migration_preserves_inviter_even_when_destination_already_exists(db):
    await change(db, ChatMember.LEFT, ChatMember.MEMBER, 1)
    db.register_chat("-1", "group", "Renamed", added_by_user_id="2")
    assert db.get_chat_added_by_user_id("-1") == "1"
    db.register_chat("-2", "supergroup", "Destination", added_by_user_id="3")
    assert db.migrate_chat_id("-1", "-2")
    await change(db, ChatMember.MEMBER, ChatMember.ADMINISTRATOR, 2, SUPERGROUP)
    assert db.get_chat_added_by_user_id("-2") == db.get_chat_added_by_user_id("-1") == "1"
    await change(db, ChatMember.ADMINISTRATOR, ChatMember.LEFT, 2, SUPERGROUP)
    await change(db, ChatMember.LEFT, ChatMember.MEMBER, 3, SUPERGROUP)
    assert db.get_chat_added_by_user_id("-1") == "3"


def test_service_messages_support_rejoining_and_ignore_other_members(db):
    def added(actor, member):
        msg = SimpleNamespace(chat=SUPERGROUP, from_user=user(actor), new_chat_members=[member])
        bot._register_chat_from_message(msg, db)
        bot._register_bot_added_event(msg, db, str(BOT.id))

    added(1, BOT)
    added(2, user(3))
    assert db.get_chat_added_by_user_id("-2") == "1"
    bot._register_bot_removed_event(SimpleNamespace(chat=SUPERGROUP, left_chat_member=BOT), db, str(BOT.id))
    added(2, BOT)
    assert db.get_chat_added_by_user_id("-2") == "2"


async def test_incomplete_status_changes_do_not_grant_admin_and_restricted_membership_is_explicit(db):
    await change(db, "unknown", ChatMember.ADMINISTRATOR, 1)
    await change(db, ChatMember.ADMINISTRATOR, ChatMember.MEMBER, 1)
    assert db.get_chat_added_by_user_id("-1") is None
    await change(db, ChatMember.MEMBER, ChatMember.RESTRICTED, 1, is_member=False)
    assert not db.list_active_chats()
    await change(db, ChatMember.RESTRICTED, ChatMember.RESTRICTED, 2, was_member=False)
    assert db.get_chat_added_by_user_id("-1") == "2"
    await change(db, ChatMember.RESTRICTED, ChatMember.LEFT, 1)
    await change(db, ChatMember.LEFT, ChatMember.MEMBER, None)
    assert db.get_chat_added_by_user_id("-1") is None


@pytest.mark.parametrize(("chat_id", "kind"), [(1, "private"), (-3, "channel")])
async def test_inviter_role_only_applies_in_groups(db, chat_id, kind):
    chat = Chat(chat_id, kind)
    await change(db, ChatMember.LEFT, ChatMember.MEMBER, 1, chat)
    assert db.get_chat_added_by_user_id(str(chat_id)) is None
    db.register_chat(str(chat_id), kind, added_by_user_id="1")  # Legacy record.
    assert await bot._resolve_user_level("1", chat, db, context(db).bot, frozenset()) == UserLevel.COMMON
