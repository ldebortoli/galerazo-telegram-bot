from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

from galerazo_bot.commands import get_command, handle_command, handle_command_async
from galerazo_bot.database import Database
from galerazo_bot.i18n import t
from galerazo_bot.roles import UserLevel


class PermissionsAndHelpTests(unittest.TestCase):
    def test_free_games_is_personal_in_private_and_requires_group_admin_elsewhere(self) -> None:
        command = get_command("/juegosgratis@galerazo_bot + Epic Games")
        self.assertEqual(command.min_level, UserLevel.ADMIN)
        self.assertEqual(command.private_min_level, UserLevel.COMMON)
        self.assertIsNone(command.configurable_group)
        self.assertIs(get_command("!juegosgratis - DLC"), command)
        self.assertIsNone(get_command("juegosgratis"))
        db = MagicMock()
        menu = AsyncMock(return_value=True)
        for level, chat_type, expected in (
            (UserLevel.COMMON, "group", "permission_denied"),
            (UserLevel.COMMON, "supergroup", "permission_denied"),
            (UserLevel.COMMON, "private", "permission_denied"),  # someone else's chat
            (UserLevel.DEV, "channel", "config.unsupported_chat"),
            (UserLevel.DEV, None, "config.unsupported_chat"),
        ):
            with self.subTest(level=level, chat_type=chat_type):
                result = handle_command(
                    "/juegosgratis + Epic Games", "1", db, chat_id="-1", chat_type=chat_type,
                    user_level=level, language="en", send_free_games_menu=menu,
                )
                self.assertEqual(result, t("en", expected))
                menu.assert_not_awaited()
        self.assertIsNone(handle_command(
            "/juegosgratis", "2", db, chat_id="-1", chat_type="supergroup",
            user_level=UserLevel.ADMIN, language="en", send_free_games_menu=menu,
        ))
        menu.assert_awaited_once_with()
        for level in UserLevel:
            menu.reset_mock()
            self.assertIsNone(handle_command(
                "/juegosgratis", "2", db, chat_id="2", chat_type="private",
                user_level=level, language="en", send_free_games_menu=menu,
            ))
            menu.assert_awaited_once_with()

    def test_common_user_can_use_debug(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            db = Database(Path(directory) / "test.sqlite3")
            db.get_or_create_user("1", "Common")
            calls = 0

            async def send_debug_update() -> bool:
                nonlocal calls
                calls += 1
                return True

            response = asyncio.run(
                handle_command_async(
                    "/debug",
                    "1",
                    db,
                    chat_id="-1",
                    chat_type="group",
                    send_debug_update=send_debug_update,
                )
            )

            self.assertIsNone(response)
            self.assertEqual(calls, 1)

    def test_common_user_cannot_use_dev_command(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            db = Database(Path(directory) / "test.sqlite3")
            db.get_or_create_user("1", "Common")

            response = asyncio.run(handle_command_async("/bloquear 2", "1", db))

            self.assertEqual(response, "No tenés permisos suficientes para usar este comando.")
            self.assertFalse(db.is_user_blocked("2"))


    def test_bot_cannot_be_blacklisted(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            db = Database(Path(directory) / "test.sqlite3")
            db.get_or_create_user("1", "Developer")

            response = asyncio.run(
                handle_command_async(
                    "/bloquear 573379301",
                    "1",
                    db,
                    user_level=UserLevel.DEV,
                    bot_user_id="573379301",
                )
            )

            self.assertEqual(response, "Ni se te ocurra...")
            self.assertFalse(db.is_user_blocked("573379301"))

    def test_bloqueados_alias_uses_names_without_mentions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            db = Database(Path(directory) / "test.sqlite3")
            db.get_or_create_user("1", "Developer")
            db.get_or_create_user("2", "Nombre Visible", "alias")
            db.block_user("2", "1")

            response = asyncio.run(
                handle_command_async("/bloqueados", "1", db, user_level=UserLevel.DEV)
            )

            self.assertIn("Nombre Visible (2)", response)
            self.assertNotIn("@alias", response)

    def test_help_is_grouped_and_filtered_by_level(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            db = Database(Path(directory) / "test.sqlite3")
            db.get_or_create_user("1", "User")

            common_help = asyncio.run(
                handle_command_async("/help", "1", db, chat_id="-1", chat_type="group")
            )
            admin_help = asyncio.run(
                handle_command_async(
                    "/help",
                    "1",
                    db,
                    chat_id="-1",
                    chat_type="group",
                    user_level=UserLevel.ADMIN,
                )
            )
            dev_private_help = asyncio.run(
                handle_command_async(
                    "/help",
                    "1",
                    db,
                    chat_id="1",
                    chat_type="private",
                    user_level=UserLevel.DEV,
                )
            )
            dev_group_help = asyncio.run(
                handle_command_async(
                    "/help",
                    "1",
                    db,
                    chat_id="-1",
                    chat_type="group",
                    user_level=UserLevel.DEV,
                )
            )

            self.assertIn("Comandos generales:", common_help)
            self.assertNotIn("Comandos de desarrollo:", common_help)
            self.assertIn("/debug:", common_help)
            self.assertNotIn("enviame /help por privado", common_help)
            self.assertNotIn("/juegosgratis:", common_help)
            for response in (admin_help, dev_group_help, dev_private_help):
                self.assertIn(f"/juegosgratis: {t('es', 'help.juegosgratis')}", response)
                self.assertLess(response.index(t("es", "help.group.chat_admin")), response.index("/juegosgratis:"))
                self.assertLess(response.index("/juegosgratis:"), response.index(t("es", "help.group.galeraza")))
            self.assertNotIn("enviame /help por privado", admin_help)
            self.assertIn("Comandos de desarrollo:", dev_private_help)
            self.assertIn("/debug:", dev_private_help)
            self.assertIn("/bloquear:", dev_private_help)
            self.assertIn("/salir:", dev_private_help)
            self.assertNotIn("enviame /help por privado", dev_private_help)
            self.assertNotIn("Comandos de desarrollo:", dev_group_help)
            self.assertIn("/debug:", dev_group_help)
            self.assertNotIn("/bloquear:", dev_group_help)
            self.assertNotIn("/salir:", dev_group_help)
            self.assertTrue(
                dev_group_help.endswith(
                    "Para ver los comandos de desarrollo, enviame /help por privado."
                )
            )


    def test_help_lists_aliases_and_disabled_configurable_commands(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            db = Database(Path(directory) / "test.sqlite3")
            db.get_or_create_user("1", "User")
            db.register_chat("-1", "group", "Group")
            self.assertFalse(db.is_command_group_enabled("-1", "ruletarusa"))

            response = asyncio.run(
                handle_command_async(
                    "/help",
                    "1",
                    db,
                    chat_id="-1",
                    chat_type="group",
                )
            )

            for command in (
                "/ayuda:",
                "/agrtrigger:",
                "/eliminartrigger:",
                "/eltrigger:",
                "/coleccionhisopos:",
                "/reglashisopo:",
                "/ruletarusa:",
            ):
                with self.subTest(command=command):
                    self.assertIn(command, response)

            rules = asyncio.run(
                handle_command_async(
                    "/reglashisopo",
                    "1",
                    db,
                    chat_id="-1",
                    chat_type="group",
                )
            )
            self.assertIn("Reglas del Recolector de Hisopos", rules)


if __name__ == "__main__":
    unittest.main()
