from __future__ import annotations

import re
from html import escape
from itertools import batched

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Message
from telegram.error import BadRequest, TelegramError

from ..chat_config import CONFIG_PREFIX, _navigation_row, _selected_label, _toggle_row
from ..command_model import Command
from ..database import Database
from ..free_games import (
    MAX_FILTERS, MAX_TERM_LENGTH, POSITIVE_FLOORS, PRICE_FLOORS, REVIEW_FLOORS, STORES,
    FreeGamesStore, Preferences,
)
from ..i18n import t
from ..roles import CommandContext, UserLevel


_PAGES = ("stores", "price", "positive", "reviews", "unknown")
_PREFIX = f"{CONFIG_PREFIX}:freegames"
_EXAMPLE = "/juegosgratis 70% 100"


def _usage(language: str) -> str:
    term = t(language, "free_games.term")
    return (
        f"{t(language, 'free_games.include')}\n\u2066/juegosgratis + {term}\u2069\n"
        f"{t(language, 'free_games.exclude')}\n\u2066/juegosgratis - {term}\u2069"
    )


async def handle(context: CommandContext, db: Database) -> str | None:
    if context.chat_type not in {"private", "group", "supergroup"}:
        return context.t("config.unsupported_chat")
    if context.chat_type == "private" and context.sender_id != context.chat_id:
        return context.t("permission_denied")
    if context.send_free_games_menu is None or context.chat_id is None:
        return context.t("config.not_configured")
    if context.args:
        store = FreeGamesStore(db)
        limits = re.fullmatch(r"([0-9]{1,3})\s*%\s+([0-9]{1,6})", context.args)
        if limits and int(limits[1]) <= 100:
            store.set_review_limits(context.chat_id, int(limits[1]), int(limits[2]))
        elif context.args[0] not in {"+", "-"}:
            return f"⚠️ {_EXAMPLE}\n0–100%  /  0–999999\n\n{_usage(context.language)}"
        elif not store.add_filter(context.chat_id, context.args[0], context.args[1:]):
            filters = store.preferences(context.chat_id).filters
            return (
                f"⚠️ {context.t('free_games.term')} (1–{MAX_TERM_LENGTH})\n{_usage(context.language)}\n"
                f"/juegosgratis ({len(filters)}/{MAX_FILTERS})"
            )
    if not await context.send_free_games_menu():
        return context.t("config.send_failed")
    return None


def _button(text: str, action: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text, callback_data=f"{_PREFIX}:{action}")


def _summary(language: str, prefs: Preferences) -> list[str]:
    stores = ", ".join(name for key, name in STORES.items() if key in prefs.stores)
    unknown = t(language, "config.yes" if prefs.allow_unknown else "config.no")
    return [
        f"{escape(t(language, 'free_games.stores'))} (US)  <b>{stores or '⚠️ 0/3'}</b>",
        f"{escape(t(language, 'free_games.price'))}  <b>US$ {prefs.min_price / 100:.2f}</b>",
        f"{escape(t(language, 'free_games.positive'))} (Steam)  <b>≥ {prefs.min_positive}%</b>",
        f"{escape(t(language, 'free_games.reviews'))} (Steam)  <b>≥ {prefs.min_reviews}</b>",
        f"{escape(t(language, 'free_games.unknown'))}  <b>{escape(unknown)}</b>",
    ]


def _filter_menu(language: str, prefs: Preferences, page: str) -> tuple[str, InlineKeyboardMarkup]:
    lines = [f"<b>{escape(t(language, f'free_games.{page}'))}</b>", ""]
    rows = []
    back = f"{_PREFIX}:show:filters"
    if page == "filters":
        back = _PREFIX
        lines.extend(_summary(language, prefs))
        lines.extend(("", f"\u2066<code>{_EXAMPLE}</code>\u2069"))
        rows.extend([_button(t(language, f"free_games.{key}"), f"show:{key}")] for key in _PAGES)
        rows.append([_button("Steam  ≥ 70% 👍   ≥ 100", "preset:70:100")])
        rows.append([_button("Steam  0%   /   0", "preset:0:0")])
    elif page == "stores":
        for key, name in STORES.items():
            checked = key in prefs.stores
            rows.append([_button(f"{'✅' if checked else '❌'} {name}", f"store:{key}:{int(not checked)}")])
        lines.append(_summary(language, prefs)[0])
    elif page == "unknown":
        lines.append(escape(t(language, "free_games.missing_rule")))
        rows.append(_toggle_row("freegames:unknown", prefs.allow_unknown, language))
    else:
        options, current, unit = {
            "price": (PRICE_FLOORS, prefs.min_price, "US$"),
            "positive": (POSITIVE_FLOORS, prefs.min_positive, "Steam"),
            "reviews": (REVIEW_FLOORS, prefs.min_reviews, "Steam"),
        }[page]

        def label(value: int) -> str:
            if page == "price":
                return f"{value / 100:.2f}"
            return f"{value}%" if page == "positive" else str(value)

        lines.append(f"{escape(t(language, 'free_games.minimum'))}  <b>{unit}  {label(current)}</b>")
        buttons = [_button(_selected_label(label(n), n == current), f"{page}:{n}") for n in options]
        rows.extend(batched(buttons, 2))
    rows.append(_navigation_row(language, back))
    return "\n".join(lines), InlineKeyboardMarkup(rows)


def menu(language: str, prefs: Preferences) -> tuple[str, InlineKeyboardMarkup]:
    enabled = prefs.enabled_since is not None
    rows = [
        _toggle_row("freegames", enabled, language),
        [_button(t(language, "free_games.filters"), "show:filters")],
    ]
    lines = [
        f"<b>{escape(t(language, 'free_games.title'))}</b>  \u2066↻ 1 h\u2069",
        *_summary(language, prefs),
        "",
        escape(_usage(language)),
        "",
        escape(t(language, "free_games.rules")),
    ]
    if prefs.filters:
        lines.extend(("", f"<b>{escape(t(language, 'free_games.remove'))}</b>  ({len(prefs.filters)}/{MAX_FILTERS})"))
        buttons = []
        for number, rule in enumerate(prefs.filters, 1):
            lines.append(f"{number}. \u2066<code>{rule.sign} {escape(rule.term)}</code>\u2069")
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
    if message.chat.type not in {"private", "group", "supergroup"}:
        return None
    settings = db.get_chat_settings(str(message.chat.id))
    store = FreeGamesStore(db)
    page = None
    changed = False
    if len(selection) == 2 and selection[0] == "show" and selection[1] in (*_PAGES, "filters"):
        page = selection[1]
    elif selection in (("preset", "70", "100"), ("preset", "0", "0")):
        changed = store.set_review_limits(settings.chat_id, int(selection[1]), int(selection[2]))
        page = "filters"
    elif selection:
        changed = store.change(settings.chat_id, selection)
        if selection[0] == "store":
            page = "stores"
        elif selection[0] in _PAGES:
            page = "filters"
    if changed is None:
        return None
    prefs = store.preferences(settings.chat_id)
    text, markup = _filter_menu(settings.language, prefs, page) if page else menu(settings.language, prefs)
    try:
        await message.edit_text(text, reply_markup=markup, parse_mode="HTML")
    except BadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise
    return t(settings.language, "config.updated") if changed else None


COMMANDS = {
    "juegosgratis": Command(
        "juegosgratis", "configura los avisos de juegos gratis", handle,
        min_level=UserLevel.ADMIN, private_min_level=UserLevel.COMMON,
    ),
}
