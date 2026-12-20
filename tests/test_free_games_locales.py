from datetime import UTC, datetime
from html import escape

from galerazo_bot.command_handlers.free_games import _filter_menu, menu
from galerazo_bot.free_games import (
    MAX_FILTERS,
    MAX_GAMES_PER_MESSAGE,
    MAX_TERM_LENGTH,
    GameFilter,
    Preferences,
    announcement,
)
from galerazo_bot.free_games_feed import Offer
from galerazo_bot.i18n import TRANSLATIONS, t
from galerazo_bot.language_catalogs import FREE_GAMES_LOCALES, LANGUAGE_OPTIONS


def test_free_games_inventory_matches_the_language_selector_and_registered_keys():
    expected = {
        "help.juegosgratis",
        "free_games.title",
        "free_games.include",
        "free_games.exclude",
        "free_games.remove",
        "free_games.term",
        "free_games.until",
        "free_games.rules",
        "free_games.price",
        "free_games.stores",
        "free_games.positive",
        "free_games.reviews",
        "free_games.unknown",
        "free_games.filters",
        "free_games.minimum",
        "free_games.missing_rule",
    }
    assert list(FREE_GAMES_LOCALES) == [option["code"] for option in LANGUAGE_OPTIONS]
    for code, messages in FREE_GAMES_LOCALES.items():
        assert messages.keys() == expected, code
        assert messages["free_games.include"] != messages["free_games.exclude"], code
        assert len(messages["help.juegosgratis"].encode("utf-16-le")) // 2 <= 256, code
        for key, text in messages.items():
            assert text.strip() and TRANSLATIONS[code][key] == t(code, key) == text, (code, key)
        # Single labels can be cognates. Full help and filter instructions must be translated.
        if code not in {"es", "es_ES", "en"}:
            for key in ("help.juegosgratis", "free_games.rules", "free_games.missing_rule"):
                assert messages[key] not in {FREE_GAMES_LOCALES[lang][key] for lang in ("es", "es_ES", "en")}, code


def test_localized_menus_with_full_filter_lists_preserve_command_direction_and_fit_telegram():
    filters = tuple(
        GameFilter(i, "+" if i % 2 else "-", f"{i:02d}" + "🎮" * (MAX_TERM_LENGTH - 2))
        for i in range(1, MAX_FILTERS + 1)
    )
    for code, messages in FREE_GAMES_LOCALES.items():
        text, markup = menu(code, Preferences(filters=filters))
        assert "\u2066↻ 1 h\u2069" in text
        for label in ("title", "include", "exclude", "rules", "remove", "price", "stores", "positive", "reviews", "unknown"):
            assert escape(messages[f"free_games.{label}"]) in text, (code, label)
        assert any(
            button.text == messages["free_games.filters"] and button.callback_data == "config:freegames:show:filters"
            for row in markup.inline_keyboard for button in row
        ), code
        for sign in "+-":
            assert f"\u2066/juegosgratis {sign} {escape(messages['free_games.term'])}\u2069" in text, code
        assert all(rule.term in text for rule in filters), code
        assert len(text.encode("utf-16-le")) // 2 <= 4096, code
        for row in markup.inline_keyboard:
            assert all(1 <= len(button.callback_data.encode()) <= 64 for button in row), code


def test_filter_options_keep_their_localized_labels_and_invariant_actions():
    prefs = Preferences(min_positive=71, min_reviews=123, allow_unknown=True)
    pages = ("stores", "price", "positive", "reviews", "unknown")
    for code, messages in FREE_GAMES_LOCALES.items():
        summary, keyboard = _filter_menu(code, prefs, "filters")
        assert escape(messages["free_games.filters"]) in summary, code
        assert "/juegosgratis 70% 100" in summary, code
        assert "71%" in summary and "123" in summary, code
        assert escape(t(code, "config.yes")) in summary, code
        actions = {b.callback_data: b.text for row in keyboard.inline_keyboard for b in row}
        for page in pages:
            label = messages[f"free_games.{page}"]
            assert actions[f"config:freegames:show:{page}"] == label, (code, page)
            assert escape(label) in summary, (code, page)
            text, buttons = _filter_menu(code, prefs, page)
            assert escape(label) in text, (code, page)
            if page == "unknown":
                assert escape(messages["free_games.missing_rule"]) in text, code
            elif page != "stores":
                assert escape(messages["free_games.minimum"]) in text, (code, page)
            for row in buttons.inline_keyboard:
                assert all(1 <= len(b.callback_data.encode()) <= 64 for b in row), (code, page)


def test_localized_announcements_keep_links_and_isolate_mixed_direction_titles_and_deadlines():
    start = datetime(2026, 1, 1, tzinfo=UTC)
    end = datetime(2026, 1, 2, tzinfo=UTC)
    title = "🎮" * 195 + "أ & B"
    url = "https://store.steampowered.com/app/123/"
    offers = [Offer(str(i), title, "Steam", url, start, end, 999) for i in range(MAX_GAMES_PER_MESSAGE)]
    for code, messages in FREE_GAMES_LOCALES.items():
        text = announcement(code, offers)
        assert escape(messages["free_games.title"]) in text, code
        assert text.count(f'\u2068<a href="{url}">{escape(title)}</a>\u2069') == len(offers), code
        deadline = f"{escape(messages['free_games.until'])} \u20682026-01-02 00:00 UTC\u2069"
        assert text.count(deadline) == len(offers), code
        assert len(text.encode("utf-16-le")) // 2 <= 4096, code
