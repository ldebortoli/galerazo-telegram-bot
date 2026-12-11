from __future__ import annotations

import sqlite3

from telegram import Message

from ..chat_config import build_social_menu
from ..command_model import Command
from ..database import Database
from ..i18n import t
from ..roles import CommandContext, UserLevel
from ..social_links import SOCIAL_NETWORKS


async def handle(context: CommandContext, _db: Database) -> str | None:
    if context.chat_type not in {"private", "group", "supergroup"}:
        return context.t("config.unsupported_chat")
    if context.chat_type in {"group", "supergroup"} and context.user_level < UserLevel.ADMIN:
        return context.t("permission_denied")

    if context.send_config_menu is None:
        return context.t("config.not_configured")

    if not await context.send_config_menu():
        return context.t("config.send_failed")

    return None


async def handle_social_menu(db: Database, message: Message, selection: tuple[str, ...]) -> str | None:
    chat_id = str(message.chat.id)
    settings = db.get_chat_settings(chat_id)
    if selection:
        if selection[-1] not in {"0", "1"}:
            return None
        enabled = selection[-1] == "1"
        if len(selection) == 1:
            if settings.social_downloads_enabled == enabled:
                return None
            db.set_social_downloads_enabled(chat_id, enabled)
        elif len(selection) == 2 and settings.social_downloads_enabled:
            network = selection[0]
            selected = settings.selected_social_networks
            if network == "all":
                networks = None if enabled else selected
            elif network in SOCIAL_NETWORKS:
                if (network in selected) == enabled:
                    return None
                networks = selected | {network} if enabled else selected - {network}
            else:
                return None
            if networks == settings.social_download_networks:
                return None
            db.set_social_download_networks(chat_id, networks)
        else:
            return None
        settings = db.get_chat_settings(chat_id)

    await message.edit_text(t(settings.language, "social.prompt"), reply_markup=build_social_menu(settings))
    return t(settings.language, "config.updated") if selection else None


def migrate_chat_data(conn: sqlite3.Connection, old_chat_id: str, new_chat_id: str) -> None:
    conn.execute(
        """
        INSERT INTO chat_settings (chat_id, language, announcements_enabled, social_downloads_enabled, social_download_networks,
                                   created_at, updated_at)
        SELECT ?, language, announcements_enabled, social_downloads_enabled, social_download_networks, created_at, CURRENT_TIMESTAMP
        FROM chat_settings
        WHERE chat_id = ?
        ON CONFLICT(chat_id) DO UPDATE SET
            language = excluded.language,
            announcements_enabled = excluded.announcements_enabled,
            social_downloads_enabled = excluded.social_downloads_enabled,
            social_download_networks = excluded.social_download_networks,
            updated_at = CURRENT_TIMESTAMP
        """,
        (new_chat_id, old_chat_id),
    )
    conn.execute("DELETE FROM chat_settings WHERE chat_id = ?", (old_chat_id,))
    settings = conn.execute(
        "SELECT command_group, enabled FROM chat_command_settings WHERE chat_id = ?",
        (old_chat_id,),
    ).fetchall()
    for setting in settings:
        conn.execute(
            """
            INSERT INTO chat_command_settings (chat_id, command_group, enabled, updated_at)
            VALUES (?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(chat_id, command_group) DO UPDATE SET
                enabled = excluded.enabled,
                updated_at = CURRENT_TIMESTAMP
            """,
            (new_chat_id, setting["command_group"], setting["enabled"]),
        )
    conn.execute("DELETE FROM chat_command_settings WHERE chat_id = ?", (old_chat_id,))


COMMANDS = {
    "config": Command("config", "muestra la configuracion del chat", handle),
}
