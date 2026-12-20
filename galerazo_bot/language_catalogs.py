"""Local catalogs only. Acquisition never runs in the bot process."""
import json
from pathlib import Path

CATALOGS = json.loads(Path(__file__).with_name("language-catalogs.json").read_text(encoding="utf-8"))
LANGUAGE_OPTIONS = CATALOGS["options"]
LANGUAGE_NAMES = CATALOGS["names"]
SOCIAL_LOCALES = json.loads(Path(__file__).with_name("social-locales.json").read_text(encoding="utf-8"))
FREE_GAMES_LOCALES = json.loads(Path(__file__).with_name("free-games-locales.json").read_text(encoding="utf-8"))
