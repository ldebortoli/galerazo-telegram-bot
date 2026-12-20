"""Group preferences and delivery receipts for limited-time PC giveaways."""

from __future__ import annotations

import sqlite3
import unicodedata
from dataclasses import dataclass
from datetime import UTC
from html import escape
from time import time

from .database import Database
from .free_games_feed import Offer
from .i18n import t


MAX_FILTERS = 12
MAX_TERM_LENGTH = 64
PRICE_FLOORS = (0, 499, 999, 1999)
MAX_GAMES_PER_MESSAGE = 5


def initialize_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        """CREATE TABLE IF NOT EXISTS free_game_settings (
            chat_id TEXT PRIMARY KEY, enabled_since REAL, min_price INTEGER NOT NULL DEFAULT 0
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS free_game_filters (
            id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT NOT NULL,
            sign TEXT NOT NULL, term TEXT NOT NULL, normalized TEXT NOT NULL,
            UNIQUE(chat_id, sign, normalized)
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS free_game_deliveries (
            chat_id TEXT NOT NULL, offer_id TEXT NOT NULL, expires REAL NOT NULL,
            status TEXT NOT NULL, PRIMARY KEY(chat_id, offer_id)
        )"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS free_game_expiry ON free_game_deliveries(expires)")


def migrate_chat_data(conn: sqlite3.Connection, old_chat_id: str, new_chat_id: str) -> None:
    # Prefer the original group's preferences, even if the new ID already received updates.
    conn.execute(
        """DELETE FROM free_game_filters WHERE chat_id = ?
           AND EXISTS (SELECT 1 FROM free_game_settings WHERE chat_id = ?)""", (new_chat_id, old_chat_id),
    )
    conn.execute("UPDATE free_game_filters SET chat_id = ? WHERE chat_id = ?", (new_chat_id, old_chat_id))
    conn.execute("UPDATE OR REPLACE free_game_settings SET chat_id = ? WHERE chat_id = ?", (new_chat_id, old_chat_id))
    conn.execute("UPDATE OR IGNORE free_game_deliveries SET chat_id = ? WHERE chat_id = ?", (new_chat_id, old_chat_id))
    conn.execute("DELETE FROM free_game_deliveries WHERE chat_id = ?", (old_chat_id,))


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", " ".join(text.split())).casefold()


@dataclass(frozen=True)
class GameFilter:
    id: int
    sign: str
    term: str


@dataclass(frozen=True)
class Preferences:
    enabled_since: float | None = None
    min_price: int = 0
    filters: tuple[GameFilter, ...] = ()

    def matches(self, offer: Offer) -> bool:
        if (offer.price_cents or 0) < self.min_price:
            return False
        title, store = _normalize(offer.title), _normalize(offer.store)
        include = not any(rule.sign == "+" for rule in self.filters)
        for rule in self.filters:
            term = _normalize(rule.term)
            if term in title or term in store:
                if rule.sign == "-":
                    return False
                include = True
        return include


def _preferences(conn: sqlite3.Connection, chat_id: str) -> Preferences:
    row = conn.execute("SELECT * FROM free_game_settings WHERE chat_id = ?", (chat_id,)).fetchone()
    filters = conn.execute("SELECT id, sign, term FROM free_game_filters WHERE chat_id = ? ORDER BY id", (chat_id,))
    if row is None:
        return Preferences()
    return Preferences(row["enabled_since"], row["min_price"], tuple(GameFilter(*rule) for rule in filters))


class FreeGamesStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    def preferences(self, chat_id: str) -> Preferences:
        with self.db._connect() as conn:
            return _preferences(conn, self.db.resolve_chat_id(chat_id))

    def add_filter(self, chat_id: str, sign: str, term: str) -> bool:
        term = " ".join(term.split())
        if sign not in {"+", "-"} or not 1 <= len(term) <= MAX_TERM_LENGTH or not term.isprintable():
            return False
        chat_id = self.db.resolve_chat_id(chat_id)
        with self.db._connect() as conn:
            conn.execute("INSERT OR IGNORE INTO free_game_settings(chat_id) VALUES (?)", (chat_id,))
            return bool(conn.execute(
                """INSERT OR IGNORE INTO free_game_filters(chat_id, sign, term, normalized)
                   SELECT ?, ?, ?, ? WHERE (SELECT COUNT(*) FROM free_game_filters WHERE chat_id = ?) < ?""",
                (chat_id, sign, term, _normalize(term), chat_id, MAX_FILTERS),
            ).rowcount)

    def change(self, chat_id: str, selection: tuple[str, ...]) -> bool | None:
        """Return None for malformed callbacks, False for an already applied change."""
        chat_id = self.db.resolve_chat_id(chat_id)
        with self.db._connect() as conn:
            conn.execute("INSERT OR IGNORE INTO free_game_settings(chat_id) VALUES (?)", (chat_id,))
            if selection in (("0",), ("1",)):
                enabled = selection[0] == "1"
                return bool(conn.execute(
                    """UPDATE free_game_settings SET enabled_since = ?
                       WHERE chat_id = ? AND (enabled_since IS NULL) = ?""",
                    (time() if enabled else None, chat_id, enabled),
                ).rowcount)
            if len(selection) == 2:
                action, value = selection
                if action == "price" and value in {str(cents) for cents in PRICE_FLOORS}:
                    return bool(conn.execute(
                        "UPDATE free_game_settings SET min_price = ? WHERE chat_id = ? AND min_price != ?",
                        (int(value), chat_id, int(value)),
                    ).rowcount)
                if action == "remove" and value.isascii() and value.isdecimal():
                    return bool(conn.execute("DELETE FROM free_game_filters WHERE chat_id = ? AND id = ?",
                                             (chat_id, value)).rowcount)
        return None

    def subscribers(self) -> list[str]:
        with self.db._connect() as conn:
            conn.execute("DELETE FROM free_game_deliveries WHERE expires < ?", (time() - 7 * 86400,))
            return [row[0] for row in conn.execute(
                """SELECT chat_id FROM free_game_settings JOIN chats USING(chat_id)
                   WHERE enabled_since IS NOT NULL AND status = 'active'
                     AND chat_type IN ('group','supergroup') ORDER BY chat_id"""
            )]

    def claim(self, chat_id: str, offers: list[Offer]) -> list[Offer]:
        """Check current preferences immediately before a send. Never replay a filtered offer."""
        selected = []
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            prefs = _preferences(conn, chat_id)
            if prefs.enabled_since is None or not conn.execute(
                "SELECT 1 FROM chats WHERE chat_id = ? AND status = 'active' AND chat_type IN ('group','supergroup')",
                (chat_id,),
            ).fetchone():
                return []
            now = time()
            for offer in offers:
                if not prefs.enabled_since <= offer.start.timestamp() <= now < offer.end.timestamp():
                    continue
                accepted = prefs.matches(offer)
                inserted = conn.execute(
                    """INSERT OR IGNORE INTO free_game_deliveries(chat_id, offer_id, expires, status)
                       VALUES (?, ?, ?, ?)""",
                    (chat_id, offer.key, offer.end.timestamp(), "sending" if accepted else "filtered"),
                ).rowcount
                if inserted and accepted:
                    selected.append(offer)
                    if len(selected) == MAX_GAMES_PER_MESSAGE:
                        break
        return selected

    def finish(self, chat_id: str, offers: list[Offer], *, rejected: bool = False) -> None:
        chat_id = self.db.resolve_chat_id(chat_id)
        operation = "DELETE FROM free_game_deliveries" if rejected else "UPDATE free_game_deliveries SET status = 'sent'"
        with self.db._connect() as conn:
            conn.executemany(operation + " WHERE chat_id = ? AND offer_id = ? AND status = 'sending'",
                             ((chat_id, offer.key) for offer in offers))


def announcement(language: str, offers: list[Offer]) -> str:
    header = escape(t(language, "free_games.title"))
    until = escape(t(language, "free_games.until"))
    lines = [f"<b>{header}</b>"]
    for offer in offers:
        price = f"  <s>US$ {offer.price_cents / 100:.2f}</s>" if offer.price_cents else ""
        end = offer.end.astimezone(UTC)
        lines.append(
            f'\u2068<a href="{escape(offer.url)}">{escape(offer.title)}</a>\u2069 ({escape(offer.store)}){price}\n'
            f"{until} \u2068{end:%Y-%m-%d %H:%M} UTC\u2069"
        )
    lines.append('<a href="https://www.freesteamgames.now/">FreeSteamGames.now</a> (US)')
    return "\n\n".join(lines)
