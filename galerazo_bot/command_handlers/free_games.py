from __future__ import annotations

from html import escape
from itertools import batched

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Message
from telegram.error import BadRequest, TelegramError

from ..chat_config import CONFIG_PREFIX, _navigation_row, _selected_label, _toggle_row
from ..command_model import Command
from ..database import Database
from ..free_games import MAX_FILTERS, MAX_TERM_LENGTH, PRICE_FLOORS, FreeGamesStore, Preferences
from ..i18n import t
from ..roles import CommandContext, UserLevel


def _usage(language: str) -> str:
    term = t(language, "free_games.term")
    return (
        f"{t(language, 'free_games.include')}\n\u2066/juegosgratis + {term}\u2069\n"
        f"{t(language, 'free_games.exclude')}\n\u2066/juegosgratis - {term}\u2069"
    )


async def handle(context: CommandContext, db: Database) -> str | None:
    if context.send_free_games_menu is None or context.chat_id is None:
        return context.t("config.not_configured")
    if context.args:
        store = FreeGamesStore(db)
        if not store.add_filter(context.chat_id, context.args[0], context.args[1:]):
            filters = store.preferences(context.chat_id).filters
            return (
                f"⚠️ {context.t('free_games.term')} (1–{MAX_TERM_LENGTH})\n{_usage(context.language)}\n"
                f"/juegosgratis ({len(filters)}/{MAX_FILTERS})"
            )
    if not await context.send_free_games_menu():
        return context.t("config.send_failed")
    return None


def menu(language: str, prefs: Preferences) -> tuple[str, InlineKeyboardMarkup]:
    enabled = prefs.enabled_since is not None
    rows = [_toggle_row("freegames", enabled, language)]
    prices = [
        InlineKeyboardButton(
            _selected_label(f"{value / 100:.2f}" if value else "0", prefs.min_price == value),
            callback_data=f"{CONFIG_PREFIX}:freegames:price:{value}",
        )
        for value in PRICE_FLOORS
    ]
    rows.extend(batched(prices, 2))
    lines = [
        f"<b>{escape(t(language, 'free_games.title'))}</b>  \u2066↻ 1 h\u2069",
        "Steam, Epic Games Store, GOG (US)",
        f"{escape(t(language, 'free_games.price'))}  <b>US$ {prefs.min_price / 100:.2f}</b>",
        "",
        escape(_usage(language)),
        "",
        escape(t(language, "free_games.rules")),
    ]
    if prefs.filters:
        lines.extend(("", f"<b>{escape(t(language, 'free_games.remove'))}</b>  ({len(prefs.filters)}/{MAX_FILTERS})"))
        buttons = []
        for number, rule in enumerate(prefs.filters, 1):
            lines.append(f"{number}. <code>\u2066{rule.sign} {escape(rule.term)}\u2069</code>")
            buttons.append(InlineKeyboardButton(
                f"✕ {number}", callback_data=f"{CONFIG_PREFIX}:freegames:remove:{rule.id}",
            ))
        rows.extend(batched(buttons, 4))
    lines.extend(("", escape(t(language, "config.enabled_question"))))
    rows.append(_navigation_row(language, f"{CONFIG_PREFIX}:main"))
    return "\n".join(lines), InlineKeyboardMarkup(rows)


async def send_free_games_menu(db: Database, message: Message) -> bool:
    settings = db.get_chat_settings(str(message.chat.id))
    text, markup = menu(settings.language, FreeGamesStore(db).preferences(settings.chat_id))
    try:
        await message.reply_text(text, reply_markup=markup, parse_mode="HTML", do_quote=True)
    except TelegramError:
        return False
    return True


async def handle_free_games_menu(db: Database, message: Message, selection: tuple[str, ...]) -> str | None:
    if message.chat.type not in {"group", "supergroup"}:
        return None
    settings = db.get_chat_settings(str(message.chat.id))
    store = FreeGamesStore(db)
    changed = store.change(settings.chat_id, selection) if selection else False
    if changed is None:
        return None
    text, markup = menu(settings.language, store.preferences(settings.chat_id))
    try:
        await message.edit_text(text, reply_markup=markup, parse_mode="HTML")
    except BadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise
    return t(settings.language, "config.updated") if changed else None


COMMANDS = {
    "juegosgratis": Command(
        "juegosgratis", "configura los avisos de juegos gratis del grupo", handle,
        min_level=UserLevel.ADMIN, group_only=True,
    ),
}
