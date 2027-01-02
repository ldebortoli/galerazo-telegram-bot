from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import sys
import traceback
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path

from telegram import (
    Bot,
    BotCommand,
    BotCommandScopeAllChatAdministrators,
    BotCommandScopeAllGroupChats,
    BotCommandScopeAllPrivateChats,
    BotCommandScopeChat,
    BotCommandScopeChatAdministrators,
    BotCommandScopeDefault,
    Chat,
    ChatMember,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    LinkPreviewOptions,
    MenuButtonWebApp,
    Message,
    Update,
    User,
    WebAppInfo,
)
from telegram.error import BadRequest, Conflict, Forbidden, NetworkError, TelegramError, TimedOut
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackContext,
    ContextTypes,
)

from .chat_config import (
    CONFIG_PREFIX,
    build_announcements_menu,
    build_command_group_menu,
    build_command_groups_menu,
    build_hisopo_menu,
    build_language_menu,
    build_main_menu,
    command_group_label,
    is_valid_command_group,
    language_menu_text,
    parse_language_action,
    parse_config_callback,
)
from .chat_migration import chat_migration_ids

from .announcements import (
    AnnouncementBroadcastResult,
    announcement_fits,
    format_announcement,
    maximum_formatted_announcement_length,
)
from .commands import (
    COMMANDS,
    SYMBOL_COMMAND_PREFIXES,
    get_command,
    handle_command_async,
    is_command_invocation,
)
from .config import Settings, load_settings
from .database import Database, HisopoMessageCleanup, HisopoSchedule, HisopoSpawn, Trigger
from .command_handlers.config import handle_social_menu
from .command_handlers.free_games import handle_free_games_menu, send_free_games_menu
from .free_games import FreeGamesStore, announcement as free_games_announcement
from .free_games_feed import FeedError, Offer, fetch_offers
from .free_games_prices import enrich_prices
from .free_games_reviews import enrich_reviews
from .command_handlers.galerazas import (
    ARGENTINA_TIMEZONE as _ARGENTINA_TIMEZONE,
    galeraza_game_date as _galeraza_game_date,
    is_galeraza_candidate as _is_galeraza_candidate,
    maybe_award_daily_galeraza as _maybe_award_daily_galeraza,
    send_galerazas as _send_galerazas,
    telegram_message_datetime as _telegram_message_datetime,
)
from .command_handlers.hisopos import send_hisopos as _send_hisopos
from .handler_registration import register_handlers
from .giant_participants import GiantParticipantCounter, GiantParticipantCountError
from .final_boss import FinalBossStore
from .final_boss_telegram import (
    boss_keyboard, handle_boss_callback, parse_boss_callback,
    queue_boss_refresh, schedule_boss_recovery,
)
from .hisopos import (
    BLACK_HOLE_HISOPO,
    BOMB_HISOPO,
    COMMON_HISOPO,
    EXPIRED_HISOPO,
    FAKE_HISOPO,
    FINAL_BOSS_HISOPO,
    FRENETIC_HISOPO,
    GIANT_HISOPO,
    HISOPO_CALLBACK_PREFIX,
    HISOPO_BOMB_CALLBACK_PREFIX,
    HISOPO_BOMB_SLOT_COUNT,
    HISOPO_CAPTURE_CALLBACK,
    HISOPO_RACE_CALLBACK,
    HISOPO_RACE_MIN_PRESS_INTERVAL,
    HISOPO_RACE_REQUIRED_PRESSES,
    HISOPO_TYPE_ROLL_MAX,
    hisopo_kind_for_spawn,
    is_fleeting_window_expired,
    radioactive_points_at,
    random_next_day_datetime,
    render_hisopo_collection,
    select_bomb_slots,
    select_hisopo_spawn,
    should_spawn_hisopo,
)
from .i18n import DEFAULT_LANGUAGE, t
from .instance_lock import SingleInstance
from .integration_status import save_logging_status
from .logging_utils import configure_logging, exception_summary, redact_secrets
from .mini_app import MiniAppService, direct_mini_app_url, start_mini_app, validate_mini_app_runtime
from .pagination import (
    BUTTON_PREFIX,
    bold_first_line_entities as _bold_first_line_entities,
    build_keyboard,
    parse_callback_data,
    render_page,
    render_prebuilt_pages,
)
from .roles import BackupResult, RussianRouletteHitResult, TriggerPayload, UserLevel
from .runtime import ensure_python_version
from .release_broadcast import release_broadcast_notes
from .telegram_payments import (
    answer_pre_checkout_query,
    process_refunded_payment,
    process_successful_payment,
    send_donation_menu as _send_donation_menu,
)
from .telegram_retry import NO_TIMEOUT_RETRY, build_retrying_ext_bot
from .update_processor import PerChatUpdateProcessor
from .social_telegram import SocialDownloads
from .social_heavy_upload import HeavySocialUpload
from .versioning import CURRENT_VERSION


logger = logging.getLogger(__name__)
TELEGRAM_DOCUMENT_UPLOAD_LIMIT_BYTES = 50 * 1024 * 1024
TELEGRAM_MESSAGE_LIMIT_CHARS = 4096
TELEGRAM_DOCUMENT_TIMEOUT_SECONDS = 30
TELEGRAM_REQUEST_TIMEOUT_SECONDS = 30
STALE_CALLBACK_QUERY_ERROR_MARKERS = (
    "query is too old",
    "response timeout expired",
    "query id is invalid",
)
PAGINATED_METADATA_TTL = timedelta(days=14)
RESTART_CONFIRMATION_TTL = timedelta(minutes=5)
HISOPO_MESSAGE_RETENTION = timedelta(hours=24)
HISOPO_MESSAGE_DELETE_WINDOW = timedelta(hours=48)
HISOPO_MESSAGE_CLEANUP_RETRY_DELAY = timedelta(minutes=10)
HISOPO_MESSAGE_CLEANUP_MAX_ATTEMPTS = 3
HISOPO_MESSAGE_DELETE_BATCH_SIZE = 100
RESTART_CALLBACK_PREFIX = "restart"
SHUTDOWN_CALLBACK_PREFIX = "shutdown"
UPDATE_DRAIN_TIMEOUT_SECONDS = 60
POLLING_CONFLICT_NOTICE_INTERVAL = timedelta(minutes=15)
DISABLED_LINK_PREVIEW_OPTIONS = LinkPreviewOptions(is_disabled=True)
POLLING_OPTIONS = {
    "allowed_updates": Update.ALL_TYPES,
    "drop_pending_updates": False,
}
PANEL_MANAGED_ENV = "GALERAZO_PANEL_MANAGED"
PANEL_PID_PATH = Path(__file__).resolve().parent.parent / "data" / "bot.pid"
PANEL_RESTART_PATH = PANEL_PID_PATH.with_suffix(".restart")


@dataclass(frozen=True)
class BotState:
    db: Database
    settings: Settings
    bot_user_id: str
    bot_username: str = ""
    social_downloads: SocialDownloads = field(default_factory=SocialDownloads)


class HisopoSpawnError(RuntimeError):
    """A Hisopo appearance could not be sent and must be reported visibly."""


def main() -> None:
    ensure_python_version()
    configure_logging()

    settings = load_settings()
    if not settings.telegram_bot_token:
        raise RuntimeError("Falta TELEGRAM_BOT_TOKEN en el archivo .env")

    instance = SingleInstance(f"telegram-bot-token:{settings.telegram_bot_token}")
    if not instance.acquire():
        raise RuntimeError(
            "Ya hay otra instancia local de este bot en ejecucion. "
            "Apagala desde el panel que la inicio antes de volver a encenderla."
        )

    try:
        _record_panel_managed_pid()
        db = Database(settings.database_path)
        application = _build_application(settings.telegram_bot_token, db)
        application.bot_data["settings"] = settings
        application.bot_data["db"] = db

        _register_handlers(application)
        application.add_error_handler(_handle_error)

        logger.info("Galerazo Bot escuchando mensajes de Telegram.")
        application.run_polling(**POLLING_OPTIONS)
        if application.bot_data.get("restart_requested") is True:
            logger.info("Reiniciando Galerazo Bot por confirmacion de desarrollo.")
            _mark_panel_restart_pending()
            os.execv(sys.executable, [sys.executable, *sys.argv])
    finally:
        instance.release()


def _record_panel_managed_pid() -> None:
    if os.environ.get(PANEL_MANAGED_ENV) != "1":
        return
    PANEL_PID_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = PANEL_PID_PATH.with_suffix(".tmp")
    temporary_path.write_text(str(os.getpid()), encoding="ascii")
    temporary_path.replace(PANEL_PID_PATH)
    PANEL_RESTART_PATH.unlink(missing_ok=True)


def _mark_panel_restart_pending() -> None:
    if os.environ.get(PANEL_MANAGED_ENV) == "1":
        PANEL_RESTART_PATH.touch()


def _build_application(token: str, db: Database) -> Application:
    return (
        ApplicationBuilder()
        .bot(build_retrying_ext_bot(token, TELEGRAM_REQUEST_TIMEOUT_SECONDS))
        .post_init(_post_init)
        .post_shutdown(_post_shutdown)
        .concurrent_updates(PerChatUpdateProcessor(db.resolve_chat_id))
        .build()
    )


def _register_handlers(application: Application) -> None:
    register_handlers(
        application,
        command_names=COMMANDS,
        command_prefixes=tuple(prefix for prefix in SYMBOL_COMMAND_PREFIXES if prefix != "/"),
        chat_migration_callback=_chat_migration_entrypoint,
        preprocess_message=_preprocess_message,
        command_callback=_command_entrypoint,
        pagination_callback=_callback_query_entrypoint,
        config_callback=_config_callback_entrypoint,
        hisopo_callback=_hisopo_callback_entrypoint,
        power_callback=_restart_callback_entrypoint,
        chat_member_callback=_my_chat_member_entrypoint,
        pre_checkout_callback=_pre_checkout_query_entrypoint,
        successful_payment_callback=_successful_payment_entrypoint,
        refunded_payment_callback=_refunded_payment_entrypoint,
        pagination_pattern=f"^{BUTTON_PREFIX}:",
        config_pattern=f"^{CONFIG_PREFIX}:",
        hisopo_pattern=f"^{HISOPO_CALLBACK_PREFIX}:",
        power_pattern=f"^({RESTART_CALLBACK_PREFIX}|{SHUTDOWN_CALLBACK_PREFIX}):",
    )


async def _pre_checkout_query_entrypoint(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    query = update.pre_checkout_query
    if query is None:
        return
    state = _state(context)
    await answer_pre_checkout_query(
        query=query,
        db=state.db,
        bot_token=state.settings.telegram_bot_token,
    )


async def _successful_payment_entrypoint(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    message = update.effective_message
    if message is None:
        return
    state = _state(context)
    await process_successful_payment(
        message=message,
        db=state.db,
        bot_token=state.settings.telegram_bot_token,
        log_payment=(
            lambda text: _send_log_event(
                context.bot,
                state.settings.telegram_log_chat_id,
                text,
            )
        )
        if state.settings.telegram_log_chat_id
        else None,
    )


async def _refunded_payment_entrypoint(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    message = update.effective_message
    if message is None:
        return
    await process_refunded_payment(message=message, db=_state(context).db)


async def _post_init(application: Application) -> None:
    settings = application.bot_data["settings"]
    db = application.bot_data["db"]
    bot_user = await application.bot.get_me()
    application.bot_data["state"] = BotState(
        db=db,
        settings=settings,
        bot_user_id=str(bot_user.id),
        bot_username=getattr(bot_user, "username", None) or "",
        social_downloads=SocialDownloads(HeavySocialUpload(settings) if settings.social_heavy_uploads else None),
    )

    await _sync_botfather_commands(application.bot)
    await _configure_mini_app(application)
    await _announce_current_release(db, application.bot, settings)
    await _cleanup_old_paginated_messages(db, application.bot)
    _restore_hisopo_jobs(application)
    _schedule_club_rewards(application)
    application.job_queue.run_repeating(_free_games_job, interval=3600, first=60, name="free-games")
    await _send_log_event(application.bot, settings.telegram_log_chat_id, "Galerazo Bot iniciado.")


def _schedule_club_rewards(application: Application) -> None:
    application.bot_data["db"].reconcile_club_rewards()
    application.job_queue.run_repeating(_club_rewards_job, interval=60, first=60, name="club-rewards")


async def _club_rewards_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    context.application.bot_data["db"].reconcile_club_rewards()


async def _complete_free_game_offers(store: FreeGamesStore, offers: list[Offer]) -> list[Offer]:
    prices, reviews = store.lookup_needs(offers)
    if prices:
        # Check uniqueness against the entire snapshot, including already priced games.
        offers = await enrich_prices(offers)
        _, reviews = store.lookup_needs(offers)
    # Keep unrequested data pending if a threshold changes mid-poll.
    by_key = {
        game.key: replace(
            game,
            price_unavailable=game.price_unavailable or (
                not prices and game.store == "Epic Games Store" and game.price_cents is None
            ),
            reviews_unavailable=game.key not in reviews,
        )
        for game in offers
    }
    if reviews:
        needed = (game for key, game in by_key.items() if key in reviews)
        updated = await enrich_reviews(sorted(needed, key=lambda game: game.end))
        by_key.update((game.key, game) for game in updated)
    return list(by_key.values())


async def _free_games_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    db = context.application.bot_data["db"]
    store = FreeGamesStore(db)
    subscribers = store.subscribers()
    if not subscribers:
        return
    try:
        offers = await _complete_free_game_offers(store, await fetch_offers())
    except FeedError as exc:
        logger.warning("No pude consultar los juegos gratis: %s", exc)
        return
    for chat_id in subscribers:
        while games := store.claim(chat_id, offers):
            try:
                await context.bot.send_message(
                    chat_id=int(chat_id), **_log_topic(chat_id),
                    text=free_games_announcement(_chat_language(db, chat_id), games),
                    parse_mode="HTML", link_preview_options=DISABLED_LINK_PREVIEW_OPTIONS,
                    rate_limit_args=NO_TIMEOUT_RETRY,
                )
            except TelegramError as exc:
                # A lost response may mean the message was delivered. Keep the claim in that case.
                if not isinstance(exc, NetworkError) or isinstance(exc, BadRequest):
                    store.finish(chat_id, games, rejected=True)
                if _is_bot_removed_error(exc) and db.resolve_chat_id(chat_id) == chat_id:
                    db.mark_chat_inactive(chat_id, "free_games_send_failed")
                logger.warning("Envío de juegos gratis sin confirmar en %s: %s", chat_id, type(exc).__name__)
                break
            store.finish(chat_id, games)


async def _post_shutdown(application: Application) -> None:
    try:
        counter = application.bot_data.get("giant_participant_counter")
        if isinstance(counter, GiantParticipantCounter):
            await counter.close()
    finally:
        service = application.bot_data.get("mini_app_service")
        if isinstance(service, MiniAppService):
            await service.stop()


async def _configure_mini_app(application: Application) -> bool:
    state = application.bot_data["state"]
    public_url = state.settings.telegram_mini_app_url
    if not public_url:
        logger.info("Mini App de Hisopos desactivada: falta TELEGRAM_MINI_APP_URL.")
        return False
    try:
        validate_mini_app_runtime(
            public_url=public_url,
            proxy_secret=state.settings.mini_app_proxy_secret,
            host=state.settings.mini_app_bind_host,
            bot_username=state.bot_username,
        )
        identity = await application.bot.get_me()
        if identity.username != state.bot_username:
            raise ValueError("La identidad de Telegram no coincide con el runtime.")
    except (ValueError, TelegramError):
        logger.error("Mini App desactivada: verificar URL HTTPS, secreto, loopback e identidad del bot.")
        return False
    service = await start_mini_app(
        db=state.db,
        bot_token=state.settings.telegram_bot_token,
        bot=application.bot,
        public_url=public_url,
        proxy_secret=state.settings.mini_app_proxy_secret,
        host=state.settings.mini_app_bind_host,
        port=state.settings.mini_app_port,
    )
    application.bot_data["mini_app_service"] = service
    try:
        await application.bot.set_chat_menu_button(
            menu_button=MenuButtonWebApp(
                text=t(DEFAULT_LANGUAGE, "miniapp.menu"),
                web_app=WebAppInfo(public_url),
            )
        )
    except TelegramError as exc:
        logger.warning("No pude configurar el botón de la Mini App: %s", exc)
    logger.info(
        "Mini App de Hisopos escuchando en %s:%s.",
        state.settings.mini_app_bind_host,
        state.settings.mini_app_port,
    )
    return True


def _available_mini_app_url(settings: Settings, bot_username: str) -> str | None:
    if not settings.telegram_mini_app_url:
        return None
    try:
        validate_mini_app_runtime(
            public_url=settings.telegram_mini_app_url,
            proxy_secret=settings.mini_app_proxy_secret,
            host=settings.mini_app_bind_host,
            bot_username=bot_username,
        )
    except ValueError:
        return None
    return settings.telegram_mini_app_url


async def _announce_current_release(db: Database, bot: Bot, settings: Settings) -> bool:
    announced_version = db.get_announced_release_version()
    if announced_version == CURRENT_VERSION:
        return False

    try:
        release_notes = release_broadcast_notes(
            CURRENT_VERSION,
            announced_version,
            TELEGRAM_MESSAGE_LIMIT_CHARS,
        )
    except (OSError, ValueError) as exc:
        error_text = (
            f"No pude preparar el broadcast de novedades de la version "
            f"{CURRENT_VERSION}: {exc}. La version queda pendiente."
        )
        logger.error(error_text)
        await _send_log_event(bot, settings.telegram_log_chat_id, error_text)
        return False

    if release_notes is None:
        db.set_announced_release_version(CURRENT_VERSION)
        logger.info(
            "Broadcast de novedades de la version %s omitido por decision explicita.",
            CURRENT_VERSION,
        )
        return False

    result = await _broadcast_announcement(
        db=db,
        bot=bot,
        text=release_notes,
        announcements_chat_id=settings.telegram_announcements_chat_id,
    )
    if result.too_long:
        message_length = maximum_formatted_announcement_length(release_notes)
        error_text = (
            f"No pude anunciar las novedades de la version {CURRENT_VERSION}: "
            f"el mensaje final tiene {message_length} caracteres y supera el limite "
            f"de Telegram de {TELEGRAM_MESSAGE_LIMIT_CHARS}. La version queda pendiente."
        )
        logger.error(error_text)
        await _send_log_event(bot, settings.telegram_log_chat_id, error_text)
        return False
    if not result.announcement_channel_sent:
        error_text = (
            f"No pude completar el anuncio de novedades de la version {CURRENT_VERSION}: "
            "el canal de anuncios no confirmo el envio. La version queda pendiente."
        )
        logger.error(error_text)
        await _send_log_event(bot, settings.telegram_log_chat_id, error_text)
        return False

    db.set_announced_release_version(CURRENT_VERSION)
    await _send_log_event(
        bot,
        settings.telegram_log_chat_id,
        t(
            DEFAULT_LANGUAGE,
            "announcement.sent",
            sent=result.sent_count,
            skipped=result.skipped_count,
            inactive=result.inactive_count,
            failed=result.failed_count,
            channel="si" if result.announcement_channel_sent else "no",
        ),
    )
    logger.info("Novedades de la version %s enviadas.", CURRENT_VERSION)
    return True


def _suggested_bot_commands(
    language: str,
    max_level: UserLevel,
    include_group_commands: bool,
) -> tuple[BotCommand, ...]:
    commands = []
    for command in COMMANDS.values():
        if command.required_level(private=not include_group_commands) > max_level or command.hidden:
            continue
        if command.name == "config" and include_group_commands and max_level < UserLevel.ADMIN:
            continue
        if command.configurable_group is not None and not include_group_commands and command.name != "coleccionhisopos":
            continue
        commands.append(BotCommand(command.name, t(language, f"help.{command.command_key}")))
    return tuple(commands)


async def _sync_chat_language_menu(state: BotState, bot: Bot, chat: Chat) -> None:
    selected_language = _chat_language(state.db, chat.id)
    grouped = chat.type != "private"
    try:
        await bot.set_my_commands(
            _suggested_bot_commands(selected_language, UserLevel.COMMON, grouped),
            scope=BotCommandScopeChat(chat.id),
        )
        if grouped:
            await bot.set_my_commands(
                _suggested_bot_commands(selected_language, UserLevel.ADMIN, True),
                scope=BotCommandScopeChatAdministrators(chat.id),
            )
        else:
            public_url = _available_mini_app_url(state.settings, state.bot_username)
            if public_url:
                await bot.set_chat_menu_button(
                    chat_id=chat.id,
                    menu_button=MenuButtonWebApp(
                        text=t(selected_language, "miniapp.menu"),
                        web_app=WebAppInfo(public_url),
                    ),
                )
    except TelegramError as exc:
        logger.warning("No pude actualizar los menús localizados del chat %s: %s", chat.id, exc)


async def _sync_botfather_commands(bot: Bot) -> None:
    try:
        for language_code in (None, "en"):
            language = language_code or DEFAULT_LANGUAGE
            await bot.set_my_commands(
                _suggested_bot_commands(language, UserLevel.COMMON, include_group_commands=False),
                scope=BotCommandScopeAllPrivateChats(),
                language_code=language_code,
            )
            await bot.set_my_commands(
                _suggested_bot_commands(language, UserLevel.COMMON, include_group_commands=True),
                scope=BotCommandScopeAllGroupChats(),
                language_code=language_code,
            )
            await bot.set_my_commands(
                _suggested_bot_commands(language, UserLevel.ADMIN, include_group_commands=True),
                scope=BotCommandScopeAllChatAdministrators(),
                language_code=language_code,
            )
            await bot.delete_my_commands(
                scope=BotCommandScopeDefault(),
                language_code=language_code,
            )
    except TelegramError as exc:
        logger.warning("No pude sincronizar los comandos sugeridos de BotFather: %s", exc)








def _state(context: CallbackContext) -> BotState:
    return context.application.bot_data["state"]


async def _preprocess_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    state = _state(context)
    message = update.effective_message
    if message is None:
        return

    if chat_migration_ids(message) is not None:
        return

    _register_chat_from_message(message, state.db)
    _register_bot_added_event(message, state.db, state.bot_user_id)
    _register_bot_removed_event(message, state.db, state.bot_user_id)

    user = update.effective_user
    chat = update.effective_chat
    if user is None or chat is None:
        return

    state.db.get_or_create_user(str(user.id), _display_name(user), user.username, is_bot=getattr(user, 'is_bot', None))
    if state.db.is_user_blocked(str(user.id)):
        return
    if _is_user_restricted_in_message_chat(state.db, message, str(user.id)):
        return

    if _is_galeraza_candidate(update, message, user):
        try:
            await _maybe_award_daily_galeraza(
                db=state.db,
                message=message,
                user_id=str(user.id),
            )
        except TimedOut as exc:
            timeout_log = (
                f"{exception_summary(exc)}\n\n"
                "Error manejado al anunciar La Galeraza:\n"
                "El punto se conservo.\n"
                "Se realizaron 3 intentos totales: el original y 2 reintentos.\n"
                "Telegram no confirmo ninguna respuesta; uno o mas avisos pudieron haberse "
                "enviado igualmente y pueden estar duplicados.\n"
                f"update_id={getattr(update, 'update_id', None)} "
                f"chat_id={message.chat.id} message_id={message.message_id}"
            )
            logger.error(timeout_log, exc_info=True)
            await _send_log_event(
                context.bot,
                state.settings.telegram_log_chat_id,
                timeout_log,
            )
        await _maybe_spawn_hisopo_for_message(
            application=context.application,
            message=message,
            update=update,
        )

    text = message.text or message.caption
    if not text or is_command_invocation(text):
        return

    await _maybe_send_triggered_messages(
        db=state.db,
        bot=context.bot,
        message=message,
    )
    state.db.save_incoming_message(sender_id=str(user.id), text=text, chat_id=str(chat.id))
    if getattr(update, "message", None) is message and not user.is_bot:
        await state.social_downloads.consider(context.application, state.db, message)


async def _maybe_spawn_hisopo_for_message(
    application: Application,
    message: Message,
    update: Update | None = None,
) -> HisopoSpawn | None:
    state = application.bot_data["state"]
    chat_id = str(message.chat.id)
    if message.chat.type not in {"group", "supergroup"}:
        return None
    if not state.db.is_command_group_enabled(chat_id, "hisopos"):
        return None
    intensity_percent = state.db.get_hisopo_intensity_percent(chat_id)
    if not should_spawn_hisopo(intensity_percent, secrets.randbelow(100) + 1):
        return None
    try:
        return await _spawn_hisopo(application, chat_id, source="message")
    except HisopoSpawnError as exc:
        await application.process_error(update=update, error=exc)
        return None


async def _spawn_hisopo(
    application: Application,
    chat_id: str,
    source: str,
    now: datetime | None = None,
) -> HisopoSpawn | None:
    state = application.bot_data["state"]
    spawned_at = now or datetime.now(timezone.utc)
    if spawned_at.tzinfo is None:
        spawned_at = spawned_at.replace(tzinfo=timezone.utc)
    else:
        spawned_at = spawned_at.astimezone(timezone.utc)
    selection = select_hisopo_spawn(
        secrets.randbelow(HISOPO_TYPE_ROLL_MAX) + 1,
        randbelow=secrets.randbelow,
    )
    actual_kind = selection.actual
    appearance_kind = selection.appearance
    required_types = {actual_kind.key, appearance_kind.key}
    missing_types = sorted(
        hisopo_type
        for hisopo_type in required_types
        if not _hisopo_file_id(state.settings, hisopo_type)
    )
    if actual_kind.key == BOMB_HISOPO.key:
        bomb_state_ids = {
            "bomb_defused": state.settings.telegram_hisopo_bomb_defused_file_id,
            "bomb_exploded": state.settings.telegram_hisopo_bomb_exploded_file_id,
        }
        missing_types.extend(
            key for key, file_id in bomb_state_ids.items() if not file_id
        )
    if actual_kind.key == FINAL_BOSS_HISOPO.key:
        missing_types.extend(
            f"final_boss_{suffix}"
            for suffix in ("phase_1", "phase_2", "phase_3", "phase_4", "defeated", "victorious")
            if not getattr(state.settings, f"telegram_hisopo_final_boss_{suffix}_file_id")
        )
    if missing_types:
        logger.info(
            "El Hisopo %s aun no tiene todos sus file_id (%s); "
            "uso el Hisopo comun en el chat %s.",
            actual_kind.key,
            ", ".join(missing_types),
            chat_id,
        )
        actual_kind = COMMON_HISOPO
        appearance_kind = COMMON_HISOPO
    file_id = _hisopo_file_id(state.settings, appearance_kind.key)
    if not file_id:
        raise HisopoSpawnError(
            "No pude lanzar un Hisopo: falta configurar el file_id comun "
            f"(chat_id={chat_id}, source={source}, hisopo_type={actual_kind.key})."
        )

    required_helpers = 1
    if actual_kind.key in {GIANT_HISOPO.key, FINAL_BOSS_HISOPO.key}:
        counter = application.bot_data.get("giant_participant_counter")
        if counter is None:
            counter = GiantParticipantCounter(state.settings, state.bot_user_id)
            application.bot_data["giant_participant_counter"] = counter
        try:
            required_helpers = await counter.count(chat_id)
        except GiantParticipantCountError as exc:
            raise HisopoSpawnError(
                f"No pude confirmar la meta del Hisopo gigante (chat_id={chat_id}, "
                f"source={source}): {exc}"
            ) from None

    language = _chat_language(state.db, chat_id)
    type_label = t(language, f"hisopos.type.{appearance_kind.key}")
    if appearance_kind.key == FINAL_BOSS_HISOPO.key:
        keyboard = boss_keyboard(language, 1, required=required_helpers)
    elif appearance_kind.key == BOMB_HISOPO.key:
        keyboard = _build_bomb_keyboard(0)
    elif appearance_kind.key in {FRENETIC_HISOPO.key, BLACK_HOLE_HISOPO.key}:
        keyboard = _build_hisopo_race_keyboard(language)
    else:
        button_key = (
            "hisopos.giant_help_button"
            if appearance_kind.key == GIANT_HISOPO.key
            else "hisopos.capture_button"
        )
        keyboard = InlineKeyboardMarkup(
            [[
                InlineKeyboardButton(
                    t(
                        language,
                        button_key,
                        current=0,
                        required=required_helpers,
                    ),
                    callback_data=HISOPO_CAPTURE_CALLBACK,
                )
            ]]
        )
    try:
        await _cleanup_old_hisopo_messages(application, chat_id, spawned_at)
    except Exception as exc:
        logger.warning(
            "No pude completar la limpieza previa de Hisopos en el chat %s; "
            "envio igualmente la nueva aparicion: %s",
            chat_id,
            exc,
        )
    try:
        if appearance_kind.key == FINAL_BOSS_HISOPO.key:
            caption_key = "boss.phase1_caption"  # gitleaks:allow -- Translation identifier.
        elif appearance_kind.key == GIANT_HISOPO.key:
            caption_key = "hisopos.appeared_giant"
        elif appearance_kind.key == BOMB_HISOPO.key:
            caption_key = "hisopos.appeared_bomb"
        elif appearance_kind.key in {FRENETIC_HISOPO.key, BLACK_HOLE_HISOPO.key}:
            caption_key = "hisopos.appeared_race"
        elif appearance_kind.hides_points:
            caption_key = "hisopos.appeared_mystery"
        else:
            caption_key = "hisopos.appeared"
        photo_options = dict(
            chat_id=_parse_chat_id(chat_id),
            caption=t(
                language,
                caption_key,
                type_label=type_label,
                points=appearance_kind.points,
                current=0,
                required=required_helpers,
                target=HISOPO_RACE_REQUIRED_PRESSES,
                minutes=60,
            ),
            reply_markup=keyboard,
        )
        message = await application.bot.send_photo(photo=file_id, **photo_options)
        if appearance_kind.key == FINAL_BOSS_HISOPO.key:
            application.bot_data.setdefault("boss_rendered_media", {})[(chat_id, str(message.message_id))] = (1, "active")
    except TelegramError as exc:
        raise HisopoSpawnError(
            "No pude enviar la aparicion de un Hisopo "
            f"(chat_id={chat_id}, source={source}, "
            f"hisopo_type={actual_kind.key}, appearance_type={appearance_kind.key}): {exc}"
        ) from exc

    bomb_success_slot = None
    bomb_explosion_slot = None
    if actual_kind.key == BOMB_HISOPO.key:
        bomb_success_slot, bomb_explosion_slot = select_bomb_slots(secrets.randbelow)
    spawn = state.db.save_hisopo_spawn(
        chat_id=chat_id,
        message_id=str(message.message_id),
        hisopo_type=actual_kind.key,
        appearance_type=appearance_kind.key,
        points=actual_kind.points,
        source=source,
        spawned_at=spawned_at.isoformat(),
        expires_at=(spawned_at + max(actual_kind.expiration, appearance_kind.expiration)).isoformat(),
        required_helpers=required_helpers,
        bomb_success_slot=bomb_success_slot,
        bomb_explosion_slot=bomb_explosion_slot,
    )
    if spawn.hisopo_type == FINAL_BOSS_HISOPO.key:
        FinalBossStore(state.db).create(chat_id, spawn.message_id, spawned_at, secrets.randbelow(20))
        schedule_boss_recovery(application)
    _schedule_hisopo_expiration(application, spawn)
    return spawn


async def _cleanup_old_hisopo_messages(
    application: Application,
    chat_id: str,
    now: datetime,
) -> None:
    state = application.bot_data["state"]
    pending = state.db.list_pending_hisopo_message_cleanups(chat_id)
    deletable: list[HisopoMessageCleanup] = []
    expired: list[HisopoMessageCleanup] = []

    for cleanup in pending:
        spawned_at = datetime.fromisoformat(cleanup.spawned_at)
        if spawned_at.tzinfo is None:
            spawned_at = spawned_at.replace(tzinfo=timezone.utc)
        else:
            spawned_at = spawned_at.astimezone(timezone.utc)
        age = now - spawned_at
        if age < HISOPO_MESSAGE_RETENTION:
            continue
        if age >= HISOPO_MESSAGE_DELETE_WINDOW:
            expired.append(cleanup)
            continue
        if cleanup.last_attempt_at is not None:
            last_attempt_at = datetime.fromisoformat(cleanup.last_attempt_at)
            if last_attempt_at.tzinfo is None:
                last_attempt_at = last_attempt_at.replace(tzinfo=timezone.utc)
            else:
                last_attempt_at = last_attempt_at.astimezone(timezone.utc)
            if now - last_attempt_at < HISOPO_MESSAGE_CLEANUP_RETRY_DELAY:
                continue
        deletable.append(cleanup)

    if expired:
        expired_ids = [cleanup.message_id for cleanup in expired]
        error = "Telegram no permite borrar mensajes enviados hace 48 horas o mas."
        state.db.mark_hisopo_messages_cleanup_expired(chat_id, expired_ids, now, error)
        logger.info(
            "Descarte de la cola interna %s mensaje(s) viejo(s) de Hisopos del chat %s "
            "porque superaron el limite de 48 horas de Telegram y quedaran visibles: "
            "message_ids=%s",
            len(expired_ids),
            chat_id,
            ",".join(expired_ids),
        )

    for start in range(0, len(deletable), HISOPO_MESSAGE_DELETE_BATCH_SIZE):
        batch = deletable[start : start + HISOPO_MESSAGE_DELETE_BATCH_SIZE]
        message_ids = [cleanup.message_id for cleanup in batch]
        try:
            deleted = await application.bot.delete_messages(
                chat_id=_parse_chat_id(chat_id),
                message_ids=[int(message_id) for message_id in message_ids],
                read_timeout=5,
                write_timeout=5,
                connect_timeout=5,
                pool_timeout=5,
            )
            if not deleted:
                raise TelegramError("Telegram no confirmo la eliminacion del lote.")
        except TelegramError as exc:
            state.db.record_hisopo_message_cleanup_failure(
                chat_id,
                message_ids,
                now,
                str(exc),
                HISOPO_MESSAGE_CLEANUP_MAX_ATTEMPTS,
            )
            logger.warning(
                "No pude borrar %s mensaje(s) viejo(s) de Hisopos del chat %s; "
                "la nueva aparicion se enviara igualmente: message_ids=%s error=%s",
                len(message_ids),
                chat_id,
                ",".join(message_ids),
                exc,
            )
            continue

        state.db.mark_hisopo_messages_deleted(chat_id, message_ids, now)
        logger.info(
            "Borre %s mensaje(s) de Hisopos con mas de 24 horas del chat %s: "
            "message_ids=%s",
            len(message_ids),
            chat_id,
            ",".join(message_ids),
        )


def _hisopo_file_id(settings: Settings, hisopo_type: str) -> str | None:
    if hisopo_type == FINAL_BOSS_HISOPO.key:
        return settings.telegram_hisopo_final_boss_phase_1_file_id
    return {
        "common": settings.telegram_hisopo_common_file_id,
        "silver": settings.telegram_hisopo_silver_file_id,
        "gold": settings.telegram_hisopo_gold_file_id,
        "diamond": settings.telegram_hisopo_diamond_file_id,
        "fleeting": settings.telegram_hisopo_fleeting_file_id,
        "mystery": settings.telegram_hisopo_mystery_file_id,
        "putrid": settings.telegram_hisopo_putrid_file_id,
        "used": settings.telegram_hisopo_used_file_id,
        "radioactive": settings.telegram_hisopo_radioactive_file_id,
        "bomb": settings.telegram_hisopo_bomb_file_id,
        "frenetic": settings.telegram_hisopo_frenetic_file_id,
        "black_hole": settings.telegram_hisopo_black_hole_file_id,
        "expired": settings.telegram_hisopo_expired_file_id,
        "fake": settings.telegram_hisopo_fake_file_id,
        "twin": settings.telegram_hisopo_twin_file_id,
        "giant": settings.telegram_hisopo_giant_file_id,
        "miracle": settings.telegram_hisopo_miracle_file_id,
    }.get(hisopo_type)


def _restore_hisopo_jobs(application: Application) -> None:
    state = application.bot_data["state"]
    state.db.reset_processing_hisopo_schedules()
    restore_boss_recovery = bool(FinalBossStore(state.db).get_pending_results())
    for spawn in state.db.list_active_hisopo_spawns():
        if spawn.hisopo_type == FINAL_BOSS_HISOPO.key:
            restore_boss_recovery = True
            FinalBossStore(state.db).create(spawn.chat_id, spawn.message_id, datetime.now(timezone.utc), secrets.randbelow(20))
            queue_boss_refresh(application, spawn.chat_id, spawn.message_id, immediate=True)
        _schedule_hisopo_expiration(application, spawn)
    for schedule in state.db.list_pending_hisopo_schedules():
        _schedule_hisopo_appearance(application, schedule)
    if restore_boss_recovery:
        schedule_boss_recovery(application)


def _schedule_hisopo_expiration(application: Application, spawn: HisopoSpawn) -> None:
    application.job_queue.run_once(
        _expire_hisopo_job,
        when=_seconds_until(spawn.expires_at),
        data={"chat_id": spawn.chat_id, "message_id": spawn.message_id},
        name=f"hisopo-expire:{spawn.chat_id}:{spawn.message_id}",
    )


def _schedule_hisopo_appearance(application: Application, schedule: HisopoSchedule) -> None:
    application.job_queue.run_once(
        _scheduled_hisopo_job,
        when=_seconds_until(schedule.scheduled_for),
        data={"schedule_id": schedule.schedule_id},
        name=f"hisopo-scheduled:{schedule.schedule_id}",
    )


def _seconds_until(timestamp: str) -> float:
    target = datetime.fromisoformat(timestamp)
    if target.tzinfo is None:
        target = target.replace(tzinfo=timezone.utc)
    return max((target - datetime.now(timezone.utc)).total_seconds(), 0.0)


async def _expire_hisopo_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    state = _state(context)
    data = context.job.data
    chat_id = state.db.resolve_chat_id(str(data["chat_id"]))
    message_id = str(data["message_id"])
    spawn = state.db.get_hisopo_spawn(chat_id, message_id)
    if spawn is not None and spawn.hisopo_type == FINAL_BOSS_HISOPO.key:
        result = FinalBossStore(state.db).expire(chat_id, message_id, datetime.now(timezone.utc))
        if result.status == "lost":
            queue_boss_refresh(context.application, chat_id, message_id, immediate=True)
        return
    state.db.mark_hisopo_expired_waiting(
        chat_id,
        message_id,
        datetime.now(timezone.utc),
    )


async def _scheduled_hisopo_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    state = _state(context)
    schedule = state.db.claim_hisopo_schedule(int(context.job.data["schedule_id"]))
    if schedule is None:
        return
    chat_id = state.db.resolve_chat_id(schedule.chat_id)
    if not state.db.is_command_group_enabled(chat_id, "hisopos"):
        state.db.complete_hisopo_schedule(schedule.schedule_id, "cancelled")
        return
    try:
        spawn = await _spawn_hisopo(context.application, chat_id, source="scheduled")
    except Exception:
        state.db.complete_hisopo_schedule(schedule.schedule_id, "failed")
        raise
    state.db.complete_hisopo_schedule(
        schedule.schedule_id,
        "sent" if spawn is not None else "failed",
    )


async def _hisopo_callback_entrypoint(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    state = _state(context)
    callback_query = update.callback_query
    user = update.effective_user
    message = callback_query.message if callback_query is not None else None
    if callback_query is None or user is None or message is None:
        return

    language = _chat_language(state.db, message.chat.id)
    state.db.get_or_create_user(str(user.id), _display_name(user), user.username, is_bot=getattr(user, 'is_bot', None))
    if state.db.is_user_blocked(str(user.id)) or _is_user_restricted_in_callback_chat(
        state.db,
        callback_query,
        str(user.id),
    ):
        await callback_query.answer()
        return
    callback_data = callback_query.data or ""
    if callback_data == f"{HISOPO_BOMB_CALLBACK_PREFIX}:used":
        await callback_query.answer()
        return
    bomb_slot = _parse_bomb_slot(callback_data)
    boss_action = parse_boss_callback(callback_data)
    if (
        callback_data not in {HISOPO_CAPTURE_CALLBACK, HISOPO_RACE_CALLBACK}
        and bomb_slot is None
        and boss_action is None
    ):
        await callback_query.answer(t(language, "hisopos.unavailable_alert"), show_alert=True)
        return

    now = datetime.now(timezone.utc)
    spawn = state.db.get_hisopo_spawn(str(message.chat.id), str(message.message_id))
    if spawn is not None and spawn.hisopo_type == FINAL_BOSS_HISOPO.key:
        await handle_boss_callback(context.application, callback_query, str(user.id), spawn, language, now,
                                   _schedule_hisopo_expiration, _schedule_hisopo_appearance)
        return
    if boss_action is not None:
        await callback_query.answer(t(language, "hisopos.unavailable_alert"), show_alert=True)
        return
    if spawn is not None and (
        spawn.status == "expired_waiting"
        or now >= datetime.fromisoformat(spawn.expires_at)
    ):
        expiration = state.db.claim_expired_hisopo(
            chat_id=spawn.chat_id,
            message_id=spawn.message_id,
            user_id=str(user.id),
            now=now,
        )
        if expiration.status == "expired" and expiration.spawn is not None:
            await _edit_expired_hisopo(
                context.bot,
                state.settings,
                expiration.spawn,
                language,
                expiration.collected_expired,
            )
            await callback_query.answer(
                t(
                    language,
                    "hisopos.expired_popup_collected"
                    if expiration.collected_expired
                    else "hisopos.expired_popup_mystery",
                    type_label=t(
                        language,
                        f"hisopos.type.{expiration.spawn.hisopo_type}",
                    ),
                ),
                show_alert=True,
            )
            return
        if expiration.status != "active":
            await callback_query.answer(
                t(language, "hisopos.unavailable_alert"),
                show_alert=True,
            )
            return
    if bomb_slot is not None:
        if spawn is None or spawn.hisopo_type != BOMB_HISOPO.key:
            await callback_query.answer()
            return
        await _handle_bomb_hisopo_slot(
            context=context,
            callback_query=callback_query,
            user=user,
            spawn=spawn,
            slot=bomb_slot,
            language=language,
            now=now,
        )
        return
    next_scheduled_for = ()
    points_at_capture = None
    expired_mystery_fleeting = False
    if spawn is not None:
        if spawn.hisopo_type == BOMB_HISOPO.key:
            await _handle_bomb_hisopo_reveal(
                context=context,
                callback_query=callback_query,
                user=user,
                spawn=spawn,
                language=language,
                now=now,
            )
            return
        if spawn.hisopo_type == GIANT_HISOPO.key:
            await _handle_giant_hisopo_callback(
                context=context,
                callback_query=callback_query,
                user=user,
                spawn=spawn,
                language=language,
                now=now,
            )
            return
        if spawn.hisopo_type in {FRENETIC_HISOPO.key, BLACK_HOLE_HISOPO.key}:
            await _handle_hisopo_race_callback(
                context=context,
                callback_query=callback_query,
                user=user,
                spawn=spawn,
                language=language,
                now=now,
            )
            return
        expired_mystery_fleeting = (
            spawn.hisopo_type == "fleeting"
            and spawn.appearance_type == "mystery"
            and is_fleeting_window_expired(
                datetime.fromisoformat(spawn.spawned_at),
                now,
            )
        )
        kind = hisopo_kind_for_spawn(spawn.hisopo_type, spawn.points)
        if not expired_mystery_fleeting:
            next_scheduled_for = tuple(
                random_next_day_datetime(now) for _ in range(kind.next_day_spawns)
            )
        if spawn.hisopo_type == "radioactive":
            points_at_capture = radioactive_points_at(
                datetime.fromisoformat(spawn.spawned_at),
                now,
            )
        elif expired_mystery_fleeting:
            points_at_capture = 0
    result = state.db.capture_hisopo(
        chat_id=str(message.chat.id),
        message_id=str(message.message_id),
        user_id=str(user.id),
        now=now,
        next_scheduled_for=next_scheduled_for,
        points_at_capture=points_at_capture,
    )
    if result.status == "captured" and result.spawn is not None:
        type_label = t(language, f"hisopos.type.{result.spawn.hisopo_type}")
        if expired_mystery_fleeting:
            caption_key = "hisopos.expired_fleeting_caption"
            popup_key = "hisopos.expired_fleeting_popup"
        elif result.spawn.hisopo_type == FAKE_HISOPO.key:
            caption_key = "hisopos.captured_caption_fake"
            popup_key = "hisopos.captured_popup_zero"
        elif result.spawn.points < 0:
            caption_key = "hisopos.captured_caption_negative"
            popup_key = "hisopos.captured_popup_negative"
        elif result.spawn.points == 0:
            caption_key = "hisopos.captured_caption_zero"
            popup_key = "hisopos.captured_popup_zero"
        else:
            caption_key = "hisopos.captured_caption"
            popup_key = "hisopos.captured_popup"
        await _edit_hisopo_result(
            context.bot,
            state.settings,
            result.spawn,
            t(
                language,
                caption_key,
                user=_display_name(user),
                type_label=type_label,
                points=abs(result.spawn.points),
            ),
        )
        for schedule in result.schedules:
            _schedule_hisopo_appearance(context.application, schedule)
        await callback_query.answer(
            t(language, popup_key, points=abs(result.spawn.points))
        )
        captured_kind = hisopo_kind_for_spawn(
            result.spawn.hisopo_type,
            result.spawn.points,
        )
        for _ in range(captured_kind.immediate_spawns):
            await _spawn_hisopo(
                context.application,
                result.spawn.chat_id,
                source="twin",
            )
        return
    if result.status == "taken":
        await callback_query.answer(t(language, "hisopos.taken_alert"), show_alert=True)
        return
    if result.status == "rotten":
        if result.spawn is not None:
            await _edit_rotten_hisopo(context.bot, state.db, result.spawn)
        await callback_query.answer(t(language, "hisopos.rotten_alert"), show_alert=True)
        return
    await callback_query.answer(t(language, "hisopos.unavailable_alert"), show_alert=True)


def _parse_bomb_slot(callback_data: str) -> int | None:
    prefix = f"{HISOPO_BOMB_CALLBACK_PREFIX}:"
    if not callback_data.startswith(prefix):
        return None
    raw_slot = callback_data[len(prefix) :]
    if not raw_slot.isdigit():
        return None
    slot = int(raw_slot)
    return slot if 0 <= slot < HISOPO_BOMB_SLOT_COUNT else None


def _build_bomb_keyboard(revealed_mask: int) -> InlineKeyboardMarkup:
    buttons = []
    for slot in range(HISOPO_BOMB_SLOT_COUNT):
        revealed = bool(revealed_mask & (1 << slot))
        buttons.append(
            InlineKeyboardButton(
                "➖" if revealed else "❓",
                callback_data=(
                    f"{HISOPO_BOMB_CALLBACK_PREFIX}:used"
                    if revealed
                    else f"{HISOPO_BOMB_CALLBACK_PREFIX}:{slot}"
                ),
            )
        )
    return InlineKeyboardMarkup(
        [buttons[index : index + 4] for index in range(0, HISOPO_BOMB_SLOT_COUNT, 4)]
    )


def _build_hisopo_race_keyboard(language: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[
            InlineKeyboardButton(
                t(
                    language,
                    "hisopos.race_button",
                ),
                callback_data=HISOPO_RACE_CALLBACK,
            )
        ]]
    )


async def _handle_hisopo_race_callback(
    context: ContextTypes.DEFAULT_TYPE,
    callback_query,
    user: User,
    spawn: HisopoSpawn,
    language: str,
    now: datetime,
) -> None:
    state = _state(context)
    result = state.db.press_hisopo_race(
        chat_id=spawn.chat_id,
        message_id=spawn.message_id,
        user_id=str(user.id),
        callback_query_id=callback_query.id,
        now=now,
        next_scheduled_for=random_next_day_datetime(now),
        required_presses=HISOPO_RACE_REQUIRED_PRESSES,
        min_press_interval=HISOPO_RACE_MIN_PRESS_INTERVAL,
    )
    if result.status == "pressed" and result.spawn is not None:
        if result.revealed:
            await _reveal_hisopo_race(
                context.bot,
                state.settings,
                result.spawn,
                language,
            )
        await callback_query.answer(
            t(
                language,
                "hisopos.race_press_popup",
                current=result.user_press_count,
                target=HISOPO_RACE_REQUIRED_PRESSES,
            )
        )
        return
    if result.status == "too_fast":
        await callback_query.answer(t(language, "hisopos.race_too_fast_popup"))
        return
    if result.status == "duplicate":
        await callback_query.answer()
        return
    if result.status == "captured" and result.spawn is not None:
        type_label = t(language, f"hisopos.type.{result.spawn.hisopo_type}")
        if result.spawn.hisopo_type == BLACK_HOLE_HISOPO.key:
            if result.participant_count == 1:
                caption_key = "hisopos.black_hole_won_solo_caption"
            else:
                caption_key = "hisopos.black_hole_won_caption"
        else:
            caption_key = "hisopos.race_won_caption"
        await _edit_hisopo_result(
            context.bot,
            state.settings,
            result.spawn,
            t(
                language,
                caption_key,
                user=_display_name(user),
                type_label=type_label,
                points=result.awarded_points,
                rivals=max(result.participant_count - 1, 0),
                lost_points=sum(points for _user_id, points in result.lost_points_by_user),
            ),
            force_media=result.revealed,
        )
        if result.schedule is not None:
            _schedule_hisopo_appearance(context.application, result.schedule)
        await callback_query.answer(
            t(
                language,
                "hisopos.race_won_popup",
                points=result.awarded_points,
            ),
            show_alert=True,
        )
        return
    if result.status == "taken":
        await callback_query.answer(t(language, "hisopos.taken_alert"), show_alert=True)
        return
    if result.status == "rotten":
        expiration = state.db.claim_expired_hisopo(
            spawn.chat_id,
            spawn.message_id,
            str(user.id),
            now,
        )
        if expiration.status == "expired" and expiration.spawn is not None:
            await _edit_expired_hisopo(
                context.bot,
                state.settings,
                expiration.spawn,
                language,
                expiration.collected_expired,
            )
        await callback_query.answer(
            t(
                language,
                "hisopos.expired_popup_collected"
                if expiration.collected_expired
                else "hisopos.expired_popup_mystery",
                type_label=t(language, f"hisopos.type.{spawn.hisopo_type}"),
            ),
            show_alert=True,
        )
        return
    await callback_query.answer(t(language, "hisopos.unavailable_alert"), show_alert=True)


async def _handle_bomb_hisopo_reveal(
    context: ContextTypes.DEFAULT_TYPE,
    callback_query,
    user: User,
    spawn: HisopoSpawn,
    language: str,
    now: datetime,
) -> None:
    state = _state(context)
    result = state.db.reveal_bomb_hisopo(
        chat_id=spawn.chat_id,
        message_id=spawn.message_id,
        user_id=str(user.id),
        now=now,
    )
    if result.status == "revealed" and result.spawn is not None:
        await _edit_bomb_hisopo_board(
            context.bot,
            state.settings,
            result.spawn,
            t(language, "hisopos.bomb_revealed_caption"),
            force_media=True,
        )
        await callback_query.answer(
            t(language, "hisopos.bomb_revealed_popup"),
            show_alert=True,
        )
        return
    if result.status in {"already_revealed", "taken"}:
        await callback_query.answer()
        return
    if result.status == "rotten":
        if result.spawn is not None:
            await _edit_rotten_hisopo(context.bot, state.db, result.spawn)
        await callback_query.answer(t(language, "hisopos.rotten_alert"), show_alert=True)
        return
    await callback_query.answer(t(language, "hisopos.unavailable_alert"), show_alert=True)


async def _handle_bomb_hisopo_slot(
    context: ContextTypes.DEFAULT_TYPE,
    callback_query,
    user: User,
    spawn: HisopoSpawn,
    slot: int,
    language: str,
    now: datetime,
) -> None:
    state = _state(context)
    result = state.db.resolve_bomb_hisopo_slot(
        chat_id=spawn.chat_id,
        message_id=spawn.message_id,
        user_id=str(user.id),
        slot=slot,
        now=now,
        next_scheduled_for=random_next_day_datetime(now),
    )
    if result.status == "miss" and result.spawn is not None:
        await _edit_bomb_hisopo_board(
            context.bot,
            state.settings,
            result.spawn,
            t(language, "hisopos.appeared_bomb"),
        )
        await callback_query.answer(
            t(language, "hisopos.bomb_miss_popup"),
            show_alert=True,
        )
        return
    if result.status == "captured" and result.spawn is not None:
        await _edit_bomb_hisopo_terminal(
            context.bot,
            state.settings,
            result.spawn,
            state.settings.telegram_hisopo_bomb_defused_file_id,
            t(
                language,
                "hisopos.bomb_defused_caption",
                user=_display_name(user),
                points=result.spawn.points,
            ),
        )
        if result.schedule is not None:
            _schedule_hisopo_appearance(context.application, result.schedule)
        await callback_query.answer(
            t(language, "hisopos.bomb_defused_popup", points=result.spawn.points),
            show_alert=True,
        )
        return
    if result.status == "exploded" and result.spawn is not None:
        await _edit_bomb_hisopo_terminal(
            context.bot,
            state.settings,
            result.spawn,
            state.settings.telegram_hisopo_bomb_exploded_file_id,
            t(
                language,
                "hisopos.bomb_exploded_caption",
                user=_display_name(user),
                points=abs(result.spawn.points),
            ),
        )
        await callback_query.answer(
            t(language, "hisopos.bomb_exploded_popup", points=abs(result.spawn.points)),
            show_alert=True,
        )
        return
    if result.status in {"already_revealed", "taken"}:
        await callback_query.answer()
        return
    if result.status == "rotten":
        if result.spawn is not None:
            await _edit_rotten_hisopo(context.bot, state.db, result.spawn)
        await callback_query.answer(t(language, "hisopos.rotten_alert"), show_alert=True)
        return
    await callback_query.answer(t(language, "hisopos.unavailable_alert"), show_alert=True)


async def _handle_giant_hisopo_callback(
    context: ContextTypes.DEFAULT_TYPE,
    callback_query,
    user: User,
    spawn: HisopoSpawn,
    language: str,
    now: datetime,
) -> None:
    state = _state(context)
    result = state.db.contribute_to_giant_hisopo(
        chat_id=spawn.chat_id,
        message_id=spawn.message_id,
        user_id=str(user.id),
        now=now,
        next_scheduled_for=random_next_day_datetime(now),
    )
    if result.status == "joined" and result.spawn is not None:
        await _edit_giant_hisopo_progress(
            context.bot,
            state.settings,
            result.spawn,
            language,
            result.contribution_count,
            result.required_helpers,
            result.revealed,
        )
        await callback_query.answer(
            t(
                language,
                "hisopos.giant_joined_popup",
                current=result.contribution_count,
                required=result.required_helpers,
            )
        )
        return
    if result.status == "already_joined":
        await callback_query.answer(
            t(
                language,
                "hisopos.giant_already_joined_popup",
                current=result.contribution_count,
                required=result.required_helpers,
            ),
            show_alert=True,
        )
        return
    if result.status == "completed" and result.spawn is not None:
        await _edit_hisopo_result(
            context.bot,
            state.settings,
            result.spawn,
            t(
                language,
                "hisopos.giant_completed_caption",
                participants=result.contribution_count,
                points=result.spawn.points,
            ),
            force_media=result.revealed,
        )
        if result.schedule is not None:
            _schedule_hisopo_appearance(context.application, result.schedule)
        await callback_query.answer(
            t(
                language,
                "hisopos.giant_completed_popup",
                points=result.spawn.points,
            )
        )
        return
    if result.status == "taken":
        await callback_query.answer(t(language, "hisopos.taken_alert"), show_alert=True)
        return
    if result.status == "rotten":
        if result.spawn is not None:
            await _edit_rotten_hisopo(context.bot, state.db, result.spawn)
        await callback_query.answer(t(language, "hisopos.rotten_alert"), show_alert=True)
        return
    await callback_query.answer(t(language, "hisopos.unavailable_alert"), show_alert=True)


async def _edit_bomb_hisopo_board(
    bot: Bot,
    settings: Settings,
    spawn: HisopoSpawn,
    caption: str,
    *,
    force_media: bool = False,
) -> None:
    keyboard = _build_bomb_keyboard(spawn.bomb_revealed_mask)
    if force_media:
        file_id = settings.telegram_hisopo_bomb_file_id
        if file_id:
            try:
                await bot.edit_message_media(
                    chat_id=_parse_chat_id(spawn.chat_id),
                    message_id=int(spawn.message_id),
                    media=InputMediaPhoto(media=file_id, caption=caption),
                    reply_markup=keyboard,
                )
                return
            except TelegramError as exc:
                logger.warning(
                    "No pude revelar el tablero del Hisopo bomba %s en el chat %s: %s",
                    spawn.message_id,
                    spawn.chat_id,
                    exc,
                )
    try:
        await bot.edit_message_caption(
            chat_id=_parse_chat_id(spawn.chat_id),
            message_id=int(spawn.message_id),
            caption=caption,
            reply_markup=keyboard,
        )
    except TelegramError as exc:
        logger.warning(
            "No pude actualizar el tablero del Hisopo bomba %s en el chat %s: %s",
            spawn.message_id,
            spawn.chat_id,
            exc,
        )


async def _edit_bomb_hisopo_terminal(
    bot: Bot,
    settings: Settings,
    spawn: HisopoSpawn,
    file_id: str | None,
    caption: str,
) -> None:
    if file_id:
        try:
            await bot.edit_message_media(
                chat_id=_parse_chat_id(spawn.chat_id),
                message_id=int(spawn.message_id),
                media=InputMediaPhoto(media=file_id, caption=caption),
                reply_markup=None,
            )
            return
        except TelegramError as exc:
            logger.warning(
                "No pude mostrar el resultado visual del Hisopo bomba %s en el chat %s: %s",
                spawn.message_id,
                spawn.chat_id,
                exc,
            )
    await _edit_hisopo_caption(bot, spawn, caption)


async def _reveal_hisopo_race(
    bot: Bot,
    settings: Settings,
    spawn: HisopoSpawn,
    language: str,
) -> None:
    caption = t(
        language,
        "hisopos.appeared_race",
        type_label=t(language, f"hisopos.type.{spawn.hisopo_type}"),
        target=HISOPO_RACE_REQUIRED_PRESSES,
    )
    keyboard = _build_hisopo_race_keyboard(language)
    file_id = _hisopo_file_id(settings, spawn.hisopo_type)
    if file_id:
        try:
            await bot.edit_message_media(
                chat_id=_parse_chat_id(spawn.chat_id),
                message_id=int(spawn.message_id),
                media=InputMediaPhoto(media=file_id, caption=caption),
                reply_markup=keyboard,
            )
            return
        except TelegramError as exc:
            logger.warning(
                "No pude revelar la carrera del Hisopo %s en el chat %s: %s",
                spawn.message_id,
                spawn.chat_id,
                exc,
            )
    else:
        logger.warning(
            "No pude revelar la carrera del Hisopo %s en el chat %s: "
            "falta el file_id de %s.",
            spawn.message_id,
            spawn.chat_id,
            spawn.hisopo_type,
        )
    try:
        await bot.edit_message_caption(
            chat_id=_parse_chat_id(spawn.chat_id),
            message_id=int(spawn.message_id),
            caption=caption,
            reply_markup=keyboard,
        )
    except TelegramError as exc:
        logger.warning(
            "No pude terminar de revelar la carrera del Hisopo %s en el chat %s: %s",
            spawn.message_id,
            spawn.chat_id,
            exc,
        )


async def _edit_expired_hisopo(
    bot: Bot,
    settings: Settings,
    spawn: HisopoSpawn,
    language: str,
    collected_expired: bool,
) -> None:
    type_label = t(language, f"hisopos.type.{spawn.hisopo_type}")
    caption = t(
        language,
        (
            "hisopos.expired_caption_collected"
            if collected_expired
            else "hisopos.expired_caption_mystery"
        ),
        type_label=type_label,
    )
    target_type = EXPIRED_HISOPO.key if collected_expired else spawn.hisopo_type
    file_id = _hisopo_file_id(settings, target_type)
    if file_id:
        try:
            await bot.edit_message_media(
                chat_id=_parse_chat_id(spawn.chat_id),
                message_id=int(spawn.message_id),
                media=InputMediaPhoto(media=file_id, caption=caption),
                reply_markup=None,
            )
            return
        except TelegramError as exc:
            logger.warning(
                "No pude mostrar el resultado vencido del Hisopo %s en el chat %s: %s",
                spawn.message_id,
                spawn.chat_id,
                exc,
            )
    else:
        logger.warning(
            "No pude mostrar el resultado vencido del Hisopo %s en el chat %s: "
            "falta el file_id de %s.",
            spawn.message_id,
            spawn.chat_id,
            target_type,
        )
    await _edit_hisopo_caption(bot, spawn, caption)


async def _edit_giant_hisopo_progress(
    bot: Bot,
    settings: Settings,
    spawn: HisopoSpawn,
    language: str,
    current: int,
    required: int,
    revealed: bool,
) -> None:
    caption = t(
        language,
        "hisopos.giant_progress_caption",
        current=current,
        required=required,
        points=spawn.points,
    )
    keyboard = InlineKeyboardMarkup(
        [[
            InlineKeyboardButton(
                t(
                    language,
                    "hisopos.giant_help_button",
                    current=current,
                    required=required,
                ),
                callback_data=HISOPO_CAPTURE_CALLBACK,
            )
        ]]
    )
    if revealed:
        file_id = _hisopo_file_id(settings, GIANT_HISOPO.key)
        if file_id:
            try:
                await bot.edit_message_media(
                    chat_id=_parse_chat_id(spawn.chat_id),
                    message_id=int(spawn.message_id),
                    media=InputMediaPhoto(media=file_id, caption=caption),
                    reply_markup=keyboard,
                )
                return
            except TelegramError as exc:
                logger.warning(
                    "No pude revelar el Hisopo gigante %s en el chat %s: %s",
                    spawn.message_id,
                    spawn.chat_id,
                    exc,
                )
    try:
        await bot.edit_message_caption(
            chat_id=_parse_chat_id(spawn.chat_id),
            message_id=int(spawn.message_id),
            caption=caption,
            reply_markup=keyboard,
        )
    except TelegramError as exc:
        logger.warning(
            "No pude actualizar el progreso del Hisopo gigante %s en el chat %s: %s",
            spawn.message_id,
            spawn.chat_id,
            exc,
        )


async def _edit_rotten_hisopo(bot: Bot, db: Database, spawn: HisopoSpawn) -> None:
    language = _chat_language(db, spawn.chat_id)
    if spawn.hisopo_type == GIANT_HISOPO.key and spawn.appearance_type == GIANT_HISOPO.key:
        caption = t(
            language,
            "hisopos.giant_rotten_caption",
            current=db.get_giant_contribution_count(spawn.chat_id, spawn.message_id),
            required=spawn.required_helpers,
        )
    else:
        caption = t(
            language,
            "hisopos.rotten_caption",
            type_label=t(language, f"hisopos.type.{spawn.appearance_type}"),
        )
    await _edit_hisopo_caption(
        bot,
        spawn,
        caption,
    )


async def _edit_hisopo_result(
    bot: Bot,
    settings: Settings,
    spawn: HisopoSpawn,
    caption: str,
    *,
    force_media: bool = False,
) -> None:
    if force_media or spawn.appearance_type != spawn.hisopo_type:
        file_id = _hisopo_file_id(settings, spawn.hisopo_type)
        if file_id:
            try:
                await bot.edit_message_media(
                    chat_id=_parse_chat_id(spawn.chat_id),
                    message_id=int(spawn.message_id),
                    media=InputMediaPhoto(media=file_id, caption=caption),
                    reply_markup=None,
                )
                return
            except TelegramError as exc:
                logger.warning(
                    "No pude revelar la imagen del Hisopo %s en el chat %s: %s",
                    spawn.message_id,
                    spawn.chat_id,
                    exc,
                )
        else:
            logger.warning(
                "No pude revelar la imagen del Hisopo %s en el chat %s: "
                "falta el file_id de %s.",
                spawn.message_id,
                spawn.chat_id,
                spawn.hisopo_type,
            )
    await _edit_hisopo_caption(bot, spawn, caption)


async def _edit_hisopo_caption(bot: Bot, spawn: HisopoSpawn, caption: str) -> None:
    try:
        await bot.edit_message_caption(
            chat_id=_parse_chat_id(spawn.chat_id),
            message_id=int(spawn.message_id),
            caption=caption,
            reply_markup=None,
        )
    except TelegramError as exc:
        logger.warning(
            "No pude quitar la botonera del Hisopo %s en el chat %s: %s",
            spawn.message_id,
            spawn.chat_id,
            exc,
        )


async def _chat_migration_entrypoint(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if message is None:
        return

    _handle_chat_migration(message, _state(context).db)


async def _maybe_send_triggered_messages(
    db: Database,
    bot: Bot,
    message: Message,
) -> None:
    if message.chat.type not in {"group", "supergroup"}:
        return
    if not db.is_command_group_enabled(str(message.chat.id), "triggers"):
        return

    text = message.text or message.caption
    if not text:
        return

    normalized_text = text.casefold()
    for trigger in db.list_triggers(str(message.chat.id)):
        if trigger.trigger_name not in normalized_text:
            continue
        try:
            await _send_trigger_message(bot, message.chat.id, trigger)
        except TelegramError as exc:
            logger.warning("No pude enviar trigger %s en chat %s: %s", trigger.display_name, message.chat.id, exc)


async def _send_trigger_message(bot: Bot, chat_id: int, trigger: Trigger) -> None:
    if trigger.media_type == "photo" and trigger.file_id:
        await bot.send_photo(chat_id=chat_id, photo=trigger.file_id, caption=trigger.caption)
        return
    if trigger.media_type == "video" and trigger.file_id:
        await bot.send_video(chat_id=chat_id, video=trigger.file_id, caption=trigger.caption)
        return
    if trigger.media_type == "animation" and trigger.file_id:
        await bot.send_animation(chat_id=chat_id, animation=trigger.file_id, caption=trigger.caption)
        return
    if trigger.media_type == "audio" and trigger.file_id:
        await bot.send_audio(chat_id=chat_id, audio=trigger.file_id, caption=trigger.caption)
        return
    if trigger.media_type == "voice" and trigger.file_id:
        await bot.send_voice(chat_id=chat_id, voice=trigger.file_id, caption=trigger.caption)
        return
    if trigger.media_type == "document" and trigger.file_id:
        await bot.send_document(chat_id=chat_id, document=trigger.file_id, caption=trigger.caption)
        return
    if trigger.media_type == "video_note" and trigger.file_id:
        await bot.send_video_note(chat_id=chat_id, video_note=trigger.file_id)
        return
    if trigger.media_type == "sticker" and trigger.file_id:
        await bot.send_sticker(chat_id=chat_id, sticker=trigger.file_id)
        return
    if trigger.media_type == "dice" and trigger.text:
        await bot.send_dice(chat_id=chat_id, emoji=trigger.text)
        return
    payload = _trigger_payload_data(trigger)
    if trigger.media_type == "contact" and payload:
        await bot.send_contact(chat_id=chat_id, **payload)
        return
    if trigger.media_type == "location" and payload:
        await bot.send_location(chat_id=chat_id, **payload)
        return
    if trigger.media_type == "venue" and payload:
        await bot.send_venue(chat_id=chat_id, **payload)
        return
    if trigger.media_type == "poll" and payload:
        await bot.send_poll(chat_id=chat_id, **payload)
        return
    if trigger.text:
        await bot.send_message(chat_id=chat_id, text=trigger.text[:TELEGRAM_MESSAGE_LIMIT_CHARS])


def _trigger_payload_data(trigger: Trigger) -> dict[str, object] | None:
    if not trigger.payload_json:
        return None
    try:
        payload = json.loads(trigger.payload_json)
    except (TypeError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


async def _command_entrypoint(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _handle_command_update(update, context)


async def _handle_command_update(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    state = _state(context)
    message = update.effective_message
    user = update.effective_user
    chat = update.effective_chat
    if message is None or user is None or chat is None or not message.text:
        return

    command = get_command(message.text)
    if command is not None and getattr(command, "command_key", None) in {"reiniciarbot", "apagar"}:
        await _cleanup_expired_restart_confirmations(state.db, context.bot)

    state.db.get_or_create_user(str(user.id), _display_name(user), user.username, is_bot=getattr(user, 'is_bot', None))
    if state.db.is_user_blocked(str(user.id)):
        return
    if _is_user_restricted_in_message_chat(state.db, message, str(user.id)):
        return

    user_level = UserLevel.COMMON
    if command is not None and _is_command_group_disabled(state.db, chat, command.configurable_group):
        return

    if command is not None:
        user_level = await _resolve_user_level(
            user_id=str(user.id),
            chat=chat,
            db=state.db,
            bot=context.bot,
            dev_user_ids=state.settings.telegram_dev_user_ids,
        )

    reply_to_user = message.reply_to_message.from_user if message.reply_to_message else None
    response = await handle_command_async(
        text=message.text,
        sender_id=str(user.id),
        db=state.db,
        chat_id=str(chat.id),
        user_level=user_level,
        sender_username=user.username,
        sender_display_name=_display_name(user),
        reply_to_user_id=str(reply_to_user.id) if reply_to_user is not None else None,
        reply_to_username=reply_to_user.username if reply_to_user is not None else None,
        reply_to_display_name=_display_name(reply_to_user) if reply_to_user is not None else None,
        reply_to_trigger_payload=_trigger_payload_from_message(message.reply_to_message),
        chat_type=chat.type,
        language=_chat_language(state.db, chat.id),
        bot_user_id=state.bot_user_id,
        send_announcement=lambda text: _send_announcement(
            context.bot,
            state.settings.telegram_announcements_chat_id,
            text,
            state.settings.telegram_log_chat_id,
            _chat_language(state.db, chat.id),
        ),
        broadcast_announcement=lambda text: _broadcast_announcement(
            db=state.db,
            bot=context.bot,
            text=text,
            announcements_chat_id=state.settings.telegram_announcements_chat_id,
        ),
        send_report=lambda text: _send_report(
            db=state.db,
            bot=context.bot,
            log_chat_id=state.settings.telegram_log_chat_id,
            message=message,
            user=user,
            report_text=text,
        ),
        create_backup=lambda: _create_and_send_backup(state.db, message),
        send_debug_update=lambda: _send_debug_update(state.db, message, update),
        send_galerazas=lambda: _send_galerazas(state.db, message, str(user.id)),
        send_hisopos=lambda: _send_hisopos(state.db, message, str(user.id)),
        send_hisopo_collection=lambda: _send_hisopo_collection(
            db=state.db,
            message=message,
            requester=user,
            target_user=_collection_target_user(message, user),
            settings=state.settings,
            bot_username=state.bot_username,
            bot_user_id=state.bot_user_id,
        ),
        send_donation_menu=lambda: _send_donation_menu(
            bot=context.bot,
            bot_token=state.settings.telegram_bot_token,
            message=message,
            user_id=str(user.id),
            language=_chat_language(state.db, chat.id),
            mini_app_url=_available_mini_app_url(state.settings, state.bot_username),
            db=state.db,
        ),
        send_config_menu=lambda: _send_config_menu(state.db, message),
        send_free_games_menu=lambda: send_free_games_menu(state.db, message),
        create_restart_confirmation=lambda: _create_restart_confirmation(
            state.db,
            message,
            str(user.id),
        ),
        create_shutdown_confirmation=lambda: _create_restart_confirmation(
            state.db,
            message,
            str(user.id),
            shutdown=True,
        ),
        leave_chat=lambda: _leave_chat(state.db, context.bot, chat.id),
        can_run_russian_roulette=lambda: _bot_can_ban_members(
            context.bot,
            chat.id,
            state.bot_user_id,
        ),
        resolve_russian_roulette_hit=lambda target_user_id: _resolve_russian_roulette_hit(
            context.bot,
            chat.id,
            target_user_id,
            state.bot_user_id,
            state.settings.telegram_dev_user_ids,
        ),
    )
    if response is None:
        return

    try:
        await _send_text_response(
            db=state.db,
            message=message,
            text=response,
            requester_user_id=str(user.id),
            list_type="command",
            paginate=command.list_response if command is not None else False,
            bot=context.bot,
            log_chat_id=state.settings.telegram_log_chat_id,
            response_parse_mode=(
                getattr(command, "response_parse_mode", None) if command is not None else None
            ),
        )
        if command is not None and command.name == "start" and chat.type == "private":
            await _sync_chat_language_menu(state, context.bot, chat)
        language = _chat_language(state.db, chat.id)
        if response == t(language, "hisopos.rules"):
            await message.reply_text(t(language, "boss.rules"), do_quote=True)
    except TelegramError as exc:
        if _is_bot_removed_error(exc):
            state.db.mark_chat_inactive(str(chat.id), "send_message_failed")
            return
        raise


def _collection_target_user(message: Message, requester: User) -> User:
    reply = message.reply_to_message
    if reply is not None and reply.sender_chat is None and reply.from_user is not None and reply.from_user.id > 0:
        return reply.from_user
    return requester


async def _send_hisopo_collection(
    *,
    db: Database,
    message: Message,
    requester: User,
    target_user: User,
    settings: Settings,
    bot_username: str,
    bot_user_id: str | None = None,
) -> bool:
    chat_id = str(message.chat.id)
    language = _chat_language(db, chat_id)
    private = message.chat.type == "private"
    if private:
        target_user = requester
    db.get_or_create_user(str(target_user.id), _display_name(target_user), target_user.username, is_bot=getattr(target_user, 'is_bot', None))
    entries = [] if private else db.get_hisopo_collection(chat_id, str(target_user.id))
    db.reconcile_club_rewards(user_id=str(target_user.id))
    text = render_hisopo_collection(
        entries,
        user_name=_display_name(target_user),
        user_id=str(target_user.id),
        language=language,
        ownership=db.get_paid_hisopo_ownership(str(target_user.id)),
        include_chat=not private,
        showcase=str(target_user.id) == bot_user_id,
    )
    reply_markup = None
    mini_app_url = _available_mini_app_url(settings, bot_username)
    if private and mini_app_url:
        reply_markup = InlineKeyboardMarkup(
            [[InlineKeyboardButton(t(language, "hisopos.collection.open_app"), web_app=WebAppInfo(mini_app_url))]]
        )
    elif (
        mini_app_url
        and settings.telegram_mini_app_short_name
        and bot_username
    ):
        url = direct_mini_app_url(
            settings.telegram_bot_token,
            bot_username=bot_username,
            short_name=settings.telegram_mini_app_short_name,
            chat_id=chat_id,
            user_id=str(target_user.id),
        )
        reply_markup = InlineKeyboardMarkup(
            [[InlineKeyboardButton(t(language, "hisopos.collection.open_app"), url=url)]]
        )
    try:
        await message.reply_text(text, reply_markup=reply_markup, do_quote=True)
        return True
    except TelegramError as exc:
        logger.warning("No pude enviar la colección de Hisopos: %s", exc)
        return False


async def _callback_query_entrypoint(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    state = _state(context)
    callback_query = update.callback_query
    user = update.effective_user
    if callback_query is None or user is None:
        return

    state.db.get_or_create_user(str(user.id), _display_name(user), user.username, is_bot=getattr(user, 'is_bot', None))
    if state.db.is_user_blocked(str(user.id)):
        await callback_query.answer()
        return
    if _is_user_restricted_in_callback_chat(state.db, callback_query, str(user.id)):
        await callback_query.answer()
        return

    parsed = parse_callback_data(callback_query.data or "")
    popup_text = None
    if parsed is not None:
        popup_text = await _handle_paginated_callback(
            callback_query=callback_query,
            db=state.db,
            dev_user_ids=state.settings.telegram_dev_user_ids,
            parsed=parsed,
        )
    await callback_query.answer(text=popup_text)


async def _restart_callback_entrypoint(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    state = _state(context)
    callback_query = update.callback_query
    user = update.effective_user
    message = callback_query.message if callback_query is not None else None
    if callback_query is None or user is None or message is None:
        return

    await _cleanup_expired_restart_confirmations(state.db, context.bot)
    confirmation = state.db.get_restart_confirmation(str(message.chat.id), str(message.message_id))
    language = _chat_language(state.db, message.chat.id)
    if confirmation is None:
        await _delete_restart_confirmation_message(state.db, message)
        await callback_query.answer(t(language, "restart.deleted"))
        return
    if str(user.id) != confirmation.requester_user_id:
        await callback_query.answer(t(language, "restart.invalid_user"))
        return

    callback_prefix, _, action = (callback_query.data or "").partition(":")
    await _delete_restart_confirmation_message(state.db, message)
    if action == "no":
        await callback_query.answer(t(language, "restart.cancelled"))
        return
    if action != "yes":
        await callback_query.answer(t(language, "restart.deleted"))
        return

    if callback_prefix == SHUTDOWN_CALLBACK_PREFIX:
        await callback_query.answer(t(language, "shutdown.confirmed"))
        _request_shutdown(context.application)
        return
    await callback_query.answer(t(language, "restart.confirmed"))
    _request_restart(context.application)


async def _config_callback_entrypoint(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    state = _state(context)
    callback_query = update.callback_query
    user = update.effective_user
    if callback_query is None or user is None:
        return

    state.db.get_or_create_user(str(user.id), _display_name(user), user.username, is_bot=getattr(user, 'is_bot', None))
    message = callback_query.message
    language = _chat_language(state.db, message.chat.id) if message is not None else DEFAULT_LANGUAGE
    if message is None or message.chat.type not in {"private", "group", "supergroup"}:
        await callback_query.answer(t(language, "config.unsupported_chat"))
        return

    parsed = parse_config_callback(callback_query.data or "")
    if state.db.is_user_blocked(str(user.id)):
        await callback_query.answer()
        return
    if _is_user_restricted_in_callback_chat(state.db, callback_query, str(user.id)):
        await callback_query.answer()
        return

    user_level = await _resolve_user_level(
        user_id=str(user.id),
        chat=message.chat,
        db=state.db,
        bot=context.bot,
        dev_user_ids=state.settings.telegram_dev_user_ids,
    )
    if (message.chat.type in {"group", "supergroup"} and user_level < UserLevel.ADMIN) or (
        message.chat.type == "private" and message.chat.id != user.id
    ):
        await callback_query.answer(t(language, "config.permission_popup"))
        return

    if parsed is None:
        await callback_query.answer()
        return

    popup_text = None
    try:
        popup_text = await _handle_config_callback(state.db, message, parsed)
        if parsed[0] == "lang" and popup_text is not None:
            await _sync_chat_language_menu(state, context.bot, message.chat)
    finally:
        await callback_query.answer(text=popup_text)


def _membership_present(member: ChatMember | None) -> bool | None:
    if member is None:
        return None
    if member.status == ChatMember.RESTRICTED:
        return member.is_member
    if member.status in {ChatMember.LEFT, ChatMember.BANNED}:
        return False
    if member.status in {ChatMember.MEMBER, ChatMember.ADMINISTRATOR, ChatMember.OWNER}:
        return True
    return None


async def _my_chat_member_entrypoint(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    state = _state(context)
    chat_member_update = update.my_chat_member
    if chat_member_update is None:
        return

    chat = chat_member_update.chat
    new_chat_member = chat_member_update.new_chat_member
    from_user = chat_member_update.from_user
    user = new_chat_member.user

    if str(user.id) != state.bot_user_id:
        return

    # Telegram reports an actor on every status change, including promotions and kicks.
    previous = _membership_present(getattr(chat_member_update, "old_chat_member", None))
    present = _membership_present(new_chat_member)
    joined = chat.type in {"group", "supergroup"} and previous is False and present is True
    state.db.register_chat(
        chat_id=str(chat.id),
        chat_type=chat.type,
        title=chat.title,
        added_by_user_id=str(from_user.id) if joined and from_user is not None else None,
        bot_joined=joined,
    )

    if present is False:
        state.db.mark_chat_inactive(str(chat.id), new_chat_member.status)


async def _handle_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    if (
        update is None
        and isinstance(context.error, NetworkError)
        and getattr(context, "job", None) is None
        and getattr(context, "coroutine", None) is None
    ):
        logger.warning(
            "Error transitorio de red durante polling; python-telegram-bot reintentara: %s",
            context.error,
        )
        return

    if update is None and isinstance(context.error, Conflict):
        now = datetime.now(timezone.utc)
        last_notice = context.application.bot_data.get("polling_conflict_notice_at")
        if last_notice is None or now - last_notice >= POLLING_CONFLICT_NOTICE_INTERVAL:
            context.application.bot_data["polling_conflict_notice_at"] = now
            logger.warning(
                "Telegram rechazo temporalmente getUpdates; python-telegram-bot reintentara: %s",
                context.error,
            )
            settings = context.application.bot_data.get("settings")
            if settings is not None:
                await _send_log_event(
                    context.bot,
                    settings.telegram_log_chat_id,
                    "Telegram rechazo temporalmente getUpdates por una consulta superpuesta. "
                    "El bot sigue activo y reintenta automaticamente. "
                    "Si persiste, se avisara de nuevo en 15 minutos.",
                )
        return

    if context.error is not None and _is_stale_callback_query_error(context.error):
        logger.debug("Callback query vencida ignorada: %s", context.error)
        return

    chat_context = _update_chat_context(update)
    logger.exception(
        "Error no handleado procesando update%s.",
        f" en {chat_context}" if chat_context else "",
        exc_info=context.error,
    )
    settings = context.application.bot_data.get("settings")
    if settings is None or context.error is None:
        return
    await _send_unhandled_error_event(
        context.bot,
        settings.telegram_log_chat_id,
        context.error,
        update,
    )


def _display_name(user: User | None) -> str | None:
    if user is None:
        return None
    return user.full_name or user.username


def _is_user_restricted_in_message_chat(db: Database, message: Message, user_id: str) -> bool:
    if message.chat.type not in {"group", "supergroup"}:
        return False
    return db.is_user_restricted_in_chat(str(message.chat.id), user_id)


def _is_user_restricted_in_callback_chat(db: Database, callback_query, user_id: str) -> bool:
    message = callback_query.message
    if message is None or message.chat.type not in {"group", "supergroup"}:
        return False
    return db.is_user_restricted_in_chat(str(message.chat.id), user_id)


def _trigger_payload_from_message(message: Message | None) -> TriggerPayload | None:
    if message is None:
        return None
    if message.text:
        return TriggerPayload(text=message.text)
    if message.photo:
        photo = message.photo[-1]
        return TriggerPayload(
            media_type="photo",
            file_id=photo.file_id,
            caption=message.caption,
        )
    if message.video:
        return TriggerPayload(
            media_type="video",
            file_id=message.video.file_id,
            caption=message.caption,
        )
    if message.animation:
        return TriggerPayload(media_type="animation", file_id=message.animation.file_id, caption=message.caption)
    if message.audio:
        return TriggerPayload(media_type="audio", file_id=message.audio.file_id, caption=message.caption)
    if message.voice:
        return TriggerPayload(media_type="voice", file_id=message.voice.file_id, caption=message.caption)
    if message.document:
        return TriggerPayload(
            media_type="document",
            file_id=message.document.file_id,
            caption=message.caption,
        )
    if message.video_note:
        return TriggerPayload(
            media_type="video_note",
            file_id=message.video_note.file_id,
        )
    if message.sticker:
        return TriggerPayload(
            media_type="sticker",
            file_id=message.sticker.file_id,
        )
    if message.dice:
        return TriggerPayload(text=message.dice.emoji, media_type="dice")
    if message.contact:
        return TriggerPayload(
            media_type="contact",
            data={
                key: value
                for key, value in {
                    "phone_number": message.contact.phone_number,
                    "first_name": message.contact.first_name,
                    "last_name": message.contact.last_name,
                    "vcard": message.contact.vcard,
                }.items()
                if value is not None
            },
        )
    if message.venue:
        return TriggerPayload(
            media_type="venue",
            data={
                key: value
                for key, value in {
                    "latitude": message.venue.location.latitude,
                    "longitude": message.venue.location.longitude,
                    "title": message.venue.title,
                    "address": message.venue.address,
                    "foursquare_id": message.venue.foursquare_id,
                    "foursquare_type": message.venue.foursquare_type,
                    "google_place_id": message.venue.google_place_id,
                    "google_place_type": message.venue.google_place_type,
                }.items()
                if value is not None
            },
        )
    if message.location:
        return TriggerPayload(
            media_type="location",
            data={
                key: value
                for key, value in {
                    "latitude": message.location.latitude,
                    "longitude": message.location.longitude,
                    "horizontal_accuracy": message.location.horizontal_accuracy,
                }.items()
                if value is not None
            },
        )
    if message.poll:
        poll_data: dict[str, object] = {
            "question": message.poll.question,
            "options": [option.text for option in message.poll.options],
            "is_anonymous": message.poll.is_anonymous,
            "type": message.poll.type,
            "allows_multiple_answers": message.poll.allows_multiple_answers,
        }
        if message.poll.correct_option_id is not None:
            poll_data["correct_option_id"] = message.poll.correct_option_id
        if message.poll.explanation:
            poll_data["explanation"] = message.poll.explanation
        return TriggerPayload(media_type="poll", data=poll_data)
    return None


async def _send_text_response(
    db: Database,
    message: Message,
    text: str,
    requester_user_id: str,
    list_type: str,
    paginate: bool,
    bot: Bot,
    log_chat_id: str | None,
    response_parse_mode: str | None = None,
) -> None:
    response_format: dict[str, object] = {}
    if response_parse_mode is not None:
        response_format["parse_mode"] = response_parse_mode

    if len(text) > TELEGRAM_MESSAGE_LIMIT_CHARS and not paginate:
        await message.reply_text(
            text[:TELEGRAM_MESSAGE_LIMIT_CHARS],
            do_quote=True,
            **response_format,
        )
        await _send_log_event(
            bot,
            log_chat_id,
            (
                f"{t(_chat_language(db, message.chat.id), 'long_message.truncated_log')}\n"
                f"chat_id={message.chat.id} message_id={message.message_id}"
            ),
        )
        return

    lines = text.splitlines()
    header = lines[0] if lines else ""
    body_lines = lines[1:]
    page = render_page(header, body_lines, page=1)

    entities = _bold_first_line_entities(page.text) if list_type == "triggers" else None
    result = await message.reply_text(
        page.text,
        do_quote=True,
        entities=entities,
        **response_format,
    )
    message_id = str(result.message_id)
    if page.total_pages <= 1 or not message_id:
        return

    content_json = json.dumps({"header": header, "lines": body_lines}, ensure_ascii=False)
    db.save_paginated_message_state(
        chat_id=str(message.chat.id),
        message_id=message_id,
        list_type=list_type,
        requester_user_id=requester_user_id,
        content_json=content_json,
        unlocked=False,
        current_page=page.page,
    )
    await result.edit_text(
        text=page.text,
        reply_markup=build_keyboard(message_id, page.page, page.total_pages, unlocked=False),
        entities=entities,
        **response_format,
    )


async def _send_report(
    db: Database,
    bot: Bot,
    log_chat_id: str | None,
    message: Message,
    user: User,
    report_text: str,
) -> bool:
    if not log_chat_id:
        return False

    language = _chat_language(db, message.chat.id)
    username = f"@{user.username}" if user.username else "-"
    display_name = _display_name(user) or "-"
    chat_title = message.chat.title or "-"
    log_text = (
        f"{t(language, 'reportar.log_title')}\n"
        f"user_id={user.id}\n"
        f"username={username}\n"
        f"display_name={display_name}\n"
        f"chat_id={message.chat.id}\n"
        f"chat_type={message.chat.type}\n"
        f"chat_title={chat_title}\n"
        f"message_id={message.message_id}\n"
        "\n"
        f"{report_text}"
    )
    return await _send_log_text_with_truncation(
        bot,
        log_chat_id,
        log_text,
        t(language, "long_message.truncated_log"),
    )


async def _send_config_menu(db: Database, message: Message) -> bool:
    language = _chat_language(db, message.chat.id)
    try:
        await message.reply_text(
            t(language, "config.title"),
            reply_markup=build_main_menu(language, _chat_supports_command_groups(message.chat.type)),
            do_quote=True,
        )
        db.get_chat_settings(str(message.chat.id))
        return True
    except TelegramError as exc:
        logger.warning("No pude enviar configuracion del chat %s: %s", message.chat.id, exc)
        return False


async def _handle_config_callback(db: Database, message: Message, parsed: tuple[str, ...]) -> str | None:
    action = parsed[0]
    if action == "social":
        return await handle_social_menu(db, message, parsed[1:])
    if action == "freegames":
        return await handle_free_games_menu(db, message, parsed[1:])
    chat_id = str(message.chat.id)
    language = _chat_language(db, message.chat.id)

    if action == "close":
        await message.delete()
        return t(language, "config.closed")

    if action == "main":
        await message.edit_text(
            t(language, "config.title"),
            reply_markup=build_main_menu(language, _chat_supports_command_groups(message.chat.type)),
        )
        return None

    if action in {"language", "langpage", "lang"}:
        selection = parse_language_action(parsed, language)
        if selection is None:
            return None
        page, selected = selection
        if selected == language:
            return None
        if selected is not None:
            db.set_chat_language(chat_id, selected)
            language = selected
        try:
            await message.edit_text(language_menu_text(language), reply_markup=build_language_menu(language, page))
        except BadRequest as exc:
            if "message is not modified" not in str(exc).lower():
                raise
        return t(language, "config.language_updated") if selected is not None else None

    if action == "announcements":
        settings = db.get_chat_settings(chat_id)
        await message.edit_text(
            t(language, "config.announcements"),
            reply_markup=build_announcements_menu(settings.announcements_enabled, language),
        )
        return None

    if action == "setannouncements" and len(parsed) == 2:
        enabled = parsed[1] == "1"
        settings = db.get_chat_settings(chat_id)
        if settings.announcements_enabled == enabled:
            return None
        db.set_chat_announcements_enabled(chat_id, enabled)
        await message.edit_text(
            t(language, "config.announcements"),
            reply_markup=build_announcements_menu(enabled, language),
        )
        return t(language, "config.updated")

    if action == "commands":
        if not _chat_supports_command_groups(message.chat.type):
            return None
        await message.edit_text(t(language, "config.commands"), reply_markup=build_command_groups_menu(language))
        return None

    if action == "command" and len(parsed) == 2:
        command_group = parsed[1]
        if not is_valid_command_group(command_group):
            return None
        enabled = db.is_command_group_enabled(chat_id, command_group)
        if command_group == "hisopos":
            intensity_percent = db.get_hisopo_intensity_percent(chat_id)
            await message.edit_text(
                _hisopo_config_text(language),
                reply_markup=build_hisopo_menu(enabled, intensity_percent, language),
            )
            return None
        await message.edit_text(
            f"{command_group_label(command_group, language)}\n\n{t(language, 'config.enabled_question')}",
            reply_markup=build_command_group_menu(command_group, enabled, language),
        )
        return None

    if action == "set" and len(parsed) == 3:
        command_group = parsed[1]
        if not is_valid_command_group(command_group):
            return None
        enabled = parsed[2] == "1"
        current_enabled = db.is_command_group_enabled(chat_id, command_group)
        if current_enabled == enabled:
            return None
        db.set_command_group_enabled(chat_id, command_group, enabled)
        if command_group == "hisopos":
            await message.edit_text(
                _hisopo_config_text(language),
                reply_markup=build_hisopo_menu(
                    enabled,
                    db.get_hisopo_intensity_percent(chat_id),
                    language,
                ),
            )
            return t(language, "config.updated")
        await message.edit_text(
            f"{command_group_label(command_group, language)}\n\n{t(language, 'config.enabled_question')}",
            reply_markup=build_command_group_menu(command_group, enabled, language),
        )
        return t(language, "config.updated")

    if action == "intensity" and len(parsed) == 2:
        try:
            intensity_percent = int(parsed[1])
            current_intensity = db.get_hisopo_intensity_percent(chat_id)
            if current_intensity == intensity_percent:
                return None
            db.set_hisopo_intensity_percent(chat_id, intensity_percent)
        except ValueError:
            return None
        await message.edit_text(
            _hisopo_config_text(language),
            reply_markup=build_hisopo_menu(
                db.is_command_group_enabled(chat_id, "hisopos"),
                intensity_percent,
                language,
            ),
        )
        return t(language, "config.updated")

    return None


def _chat_supports_command_groups(chat_type: str) -> bool:
    return chat_type in {"group", "supergroup"}


def _hisopo_config_text(language: str) -> str:
    return (
        f"{command_group_label('hisopos', language)}\n\n"
        f"{t(language, 'config.enabled_question')}\n\n"
        f"{t(language, 'hisopos.intensity.title')}"
    )


async def _handle_paginated_callback(
    callback_query,
    db: Database,
    dev_user_ids: frozenset[str],
    parsed: tuple[str, str, str | None],
) -> str | None:
    action, message_id, value = parsed
    user = callback_query.from_user
    message = callback_query.message
    if message is None or message.chat is None:
        return None

    chat_id = message.chat.id
    language = _chat_language(db, chat_id)
    state = db.get_paginated_message_state(str(chat_id), message_id)
    if state is None:
        await _delete_paginated_message(db, message, message_id)
        return t(language, "pagination.deleted")

    if state.list_type != "boss_rewards" and _is_paginated_state_expired(state.created_at):
        await _delete_paginated_message(db, message, message_id)
        return t(language, "pagination.deleted")

    user_id = str(user.id)
    is_dev = user_id in dev_user_ids
    is_owner = user_id == state.requester_user_id
    can_page = state.unlocked or is_owner or is_dev
    can_delete = is_owner or is_dev

    if action == "unlock":
        if not is_owner:
            return None
        unlocked = not state.unlocked
        db.set_paginated_message_unlocked(str(chat_id), message_id, unlocked)
        await _edit_paginated_message(db, message, message_id, page=state.current_page, unlocked=unlocked)
        if unlocked:
            return t(language, "pagination.unlocked")
        return t(language, "pagination.locked")

    if action == "delete":
        if not can_delete:
            return None
        await _delete_paginated_message(db, message, message_id)
        return t(language, "pagination.deleted")

    if action == "page":
        if not can_page or value is None:
            return None
        try:
            target_page = int(value)
        except ValueError:
            return None
        if target_page == state.current_page:
            return None
        await _edit_paginated_message(db, message, message_id, page=target_page, unlocked=state.unlocked)

    return None


async def _delete_paginated_message(
    db: Database,
    message: Message,
    message_id: str,
) -> None:
    try:
        await message.delete()
    except TelegramError as exc:
        logger.warning("No pude eliminar mensaje paginado %s en chat %s: %s", message_id, message.chat.id, exc)
    finally:
        db.delete_paginated_message_state(str(message.chat.id), message_id)


async def _delete_paginated_message_by_id(
    db: Database,
    bot: Bot,
    chat_id: int | str,
    message_id: str,
) -> None:
    try:
        await bot.delete_message(chat_id=chat_id, message_id=int(message_id))
    except TelegramError as exc:
        logger.warning("No pude eliminar mensaje paginado %s en chat %s: %s", message_id, chat_id, exc)
    finally:
        db.delete_paginated_message_state(str(chat_id), message_id)


async def _cleanup_old_paginated_messages(db: Database, bot: Bot) -> None:
    cutoff = _paginated_metadata_cutoff()
    states = db.list_paginated_message_states_before(cutoff)
    if not states:
        return

    logger.info("Limpiando %s botoneras vencidas.", len(states))
    for state in states:
        await _delete_paginated_message_by_id(
            db=db,
            bot=bot,
            chat_id=_parse_chat_id(state.chat_id),
            message_id=state.message_id,
        )


async def _create_restart_confirmation(
    db: Database,
    message: Message,
    requester_user_id: str,
    shutdown: bool = False,
) -> bool:
    language = _chat_language(db, message.chat.id)
    keyboard = InlineKeyboardMarkup(
        [[
            InlineKeyboardButton(t(language, "restart.yes"), callback_data=f"{SHUTDOWN_CALLBACK_PREFIX if shutdown else RESTART_CALLBACK_PREFIX}:yes"),
            InlineKeyboardButton(t(language, "restart.no"), callback_data=f"{SHUTDOWN_CALLBACK_PREFIX if shutdown else RESTART_CALLBACK_PREFIX}:no"),
        ]]
    )
    try:
        confirmation_message = await message.reply_text(
            t(language, "shutdown.prompt" if shutdown else "restart.prompt"),
            reply_markup=keyboard,
            do_quote=True,
        )
    except TelegramError:
        logger.warning("No pude crear el tablero de reinicio en chat %s.", message.chat.id)
        return False

    db.save_restart_confirmation(
        chat_id=str(message.chat.id),
        message_id=str(confirmation_message.message_id),
        requester_user_id=requester_user_id,
    )
    return True


async def _delete_restart_confirmation_message(db: Database, message: Message) -> None:
    try:
        await message.delete()
    except TelegramError as exc:
        logger.warning("No pude eliminar tablero de reinicio %s en chat %s: %s", message.message_id, message.chat.id, exc)
    finally:
        db.delete_restart_confirmation(str(message.chat.id), str(message.message_id))


async def _delete_restart_confirmation_by_id(
    db: Database,
    bot: Bot,
    chat_id: int | str,
    message_id: str,
) -> None:
    try:
        await bot.delete_message(chat_id=chat_id, message_id=int(message_id))
    except TelegramError as exc:
        logger.warning("No pude eliminar tablero de reinicio %s en chat %s: %s", message_id, chat_id, exc)
    finally:
        db.delete_restart_confirmation(str(chat_id), message_id)


async def _cleanup_expired_restart_confirmations(db: Database, bot: Bot) -> None:
    cutoff = (datetime.now(timezone.utc) - RESTART_CONFIRMATION_TTL).strftime("%Y-%m-%d %H:%M:%S")
    for confirmation in db.list_restart_confirmations_before(cutoff):
        await _delete_restart_confirmation_by_id(
            db,
            bot,
            _parse_chat_id(confirmation.chat_id),
            confirmation.message_id,
        )


def _request_restart(application: Application) -> None:
    if application.bot_data.get("power_requested"):
        return
    application.bot_data["restart_requested"] = True
    application.bot_data["power_requested"] = "restart"
    application.create_task(_stop_after_pending_updates(application, "restart"), name="restart-after-pending-updates")


def _request_shutdown(application: Application) -> None:
    if application.bot_data.get("power_requested"):
        return
    application.bot_data["power_requested"] = "shutdown"
    application.create_task(_stop_after_pending_updates(application, "shutdown"), name="shutdown-after-pending-updates")


async def _stop_after_pending_updates(application: Application, action: str) -> None:
    await asyncio.sleep(0)
    try:
        await application.updater.stop()
    except RuntimeError:
        logger.info("El Updater ya estaba detenido durante %s.", action)
    try:
        await asyncio.wait_for(application.update_queue.join(), timeout=UPDATE_DRAIN_TIMEOUT_SECONDS)
    except TimeoutError:
        text = f"El drenaje de updates excedio {UPDATE_DRAIN_TIMEOUT_SECONDS} segundos durante {action}."
        logger.error(text)
        await _send_log_event(application.bot, application.bot_data["settings"].telegram_log_chat_id, text)
        if action == "restart":
            _mark_panel_restart_pending()
            os.execv(sys.executable, [sys.executable, *sys.argv])
        os._exit(0)
    application.stop_running()


async def _restart_after_pending_updates(application: Application) -> None:
    await _stop_after_pending_updates(application, "restart")


def _paginated_metadata_cutoff() -> str:
    return (datetime.now(timezone.utc) - PAGINATED_METADATA_TTL).strftime("%Y-%m-%d %H:%M:%S")


def _is_paginated_state_expired(created_at: str) -> bool:
    try:
        created = datetime.fromisoformat(created_at.replace(" ", "T"))
    except ValueError:
        logger.warning("Fecha invalida en metadata de botonera: %s", created_at)
        return False

    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - created > PAGINATED_METADATA_TTL


async def _edit_paginated_message(
    db: Database,
    message: Message,
    message_id: str,
    page: int,
    unlocked: bool,
) -> None:
    state = db.get_paginated_message_state(str(message.chat.id), message_id)
    if state is None:
        return

    content = json.loads(state.content_json)
    if state.list_type in {"galeraza", "hisopos", "boss_rewards"} and "pages" in content:
        rendered = render_prebuilt_pages(content["pages"], page=page)
    else:
        rendered = render_page(content["header"], content["lines"], page=page)
    db.set_paginated_message_page(str(message.chat.id), message_id, rendered.page)
    edit_options = {}
    if state.list_type in {"galeraza", "hisopos", "triggers"}:
        edit_options["entities"] = _bold_first_line_entities(rendered.text)
    await message.edit_text(
        text=rendered.text,
        reply_markup=build_keyboard(message_id, rendered.page, rendered.total_pages, unlocked=unlocked),
        **edit_options,
    )


def _register_chat_from_message(message: Message, db: Database) -> None:
    chat = message.chat
    if chat is None:
        return

    db.register_chat(
        chat_id=str(chat.id),
        chat_type=chat.type,
        title=chat.title,
    )


def _handle_chat_migration(message: Message, db: Database) -> bool:
    migration_ids = chat_migration_ids(message)
    if migration_ids is None:
        return False
    old_chat_id, new_chat_id = migration_ids

    if not db.migrate_chat_id(old_chat_id=str(old_chat_id), new_chat_id=str(new_chat_id)):
        return False
    logger.info("Chat migrado de %s a %s.", old_chat_id, new_chat_id)
    return True


def _register_bot_added_event(message: Message, db: Database, bot_user_id: str) -> None:
    chat = message.chat
    from_user = message.from_user
    if chat is None or chat.type not in {"group", "supergroup"} or from_user is None:
        return

    was_bot_added = any(str(member.id) == bot_user_id for member in (message.new_chat_members or []))
    if not was_bot_added:
        return

    db.get_or_create_user(str(from_user.id), _display_name(from_user), from_user.username, is_bot=getattr(from_user, 'is_bot', None))
    db.register_chat(
        chat_id=str(chat.id),
        chat_type=chat.type,
        title=chat.title,
        added_by_user_id=str(from_user.id),
        bot_joined=True,
    )


def _register_bot_removed_event(message: Message, db: Database, bot_user_id: str) -> None:
    chat = message.chat
    if chat is None:
        return

    left_member = message.left_chat_member
    if left_member is not None and str(left_member.id) == bot_user_id:
        db.mark_chat_inactive(str(chat.id), "left_chat_member")


async def _resolve_user_level(
    user_id: str,
    chat: Chat,
    db: Database,
    bot: Bot,
    dev_user_ids: frozenset[str],
) -> UserLevel:
    if user_id in dev_user_ids:
        return UserLevel.DEV

    if chat.type in {"group", "supergroup"}:
        if db.get_chat_added_by_user_id(str(chat.id)) == user_id:
            return UserLevel.ADMIN
        if await _is_chat_admin(chat.id, user_id, bot):
            return UserLevel.ADMIN

    return UserLevel.COMMON


def _is_command_group_disabled(db: Database, chat: Chat, command_group: str | None) -> bool:
    if command_group is None or chat.type not in {"group", "supergroup"}:
        return False
    return not db.is_command_group_enabled(str(chat.id), command_group)


async def _is_chat_admin(chat_id: int, user_id: str, bot: Bot) -> bool:
    try:
        administrators = await bot.get_chat_administrators(chat_id)
    except TelegramError as exc:
        logger.warning("No pude leer admines del chat %s: %s", chat_id, exc)
        return False

    return any(str(admin.user.id) == user_id for admin in administrators)


async def _bot_can_ban_members(bot: Bot, chat_id: int, bot_user_id: str) -> bool:
    try:
        member = await bot.get_chat_member(chat_id, int(bot_user_id))
    except TelegramError as exc:
        logger.warning("No pude validar permisos de ruleta rusa en chat %s: %s", chat_id, exc)
        return False

    if member.status == ChatMember.OWNER:
        return True
    return member.status == ChatMember.ADMINISTRATOR and bool(
        getattr(member, "can_restrict_members", False)
    )


async def _resolve_russian_roulette_hit(
    bot: Bot,
    chat_id: int,
    target_user_id: str,
    bot_user_id: str,
    dev_user_ids: frozenset[str],
) -> RussianRouletteHitResult:
    if target_user_id == bot_user_id:
        return RussianRouletteHitResult.BOT_IMMUNE
    if target_user_id in dev_user_ids:
        return RussianRouletteHitResult.DEV_IMMUNE

    try:
        member = await bot.get_chat_member(chat_id, int(target_user_id))
        if member.status in {ChatMember.OWNER, ChatMember.ADMINISTRATOR}:
            return RussianRouletteHitResult.ADMIN_IMMUNE
        await bot.ban_chat_member(
            chat_id=chat_id,
            user_id=int(target_user_id),
            revoke_messages=False,
        )
    except TelegramError as exc:
        logger.warning(
            "No pude resolver el disparo de ruleta rusa para %s en chat %s: %s",
            target_user_id,
            chat_id,
            exc,
        )
        return RussianRouletteHitResult.FAILED
    return RussianRouletteHitResult.BANNED


async def _send_unhandled_error_event(
    bot: Bot,
    log_chat_id: str | None,
    exc: BaseException,
    update: object = None,
) -> None:
    summary = exception_summary(exc)
    chat_context = _update_chat_context(update)
    if chat_context:
        summary = f"{summary}\nChat: {chat_context}"
    trace = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    update_json = _serialize_update(update)
    debug_text = redact_secrets(
        f"Error no handleado:\n{trace}\nUpdate JSON:\n{update_json}"
    )
    await _send_log_text_with_truncation(bot, log_chat_id, summary)
    if not log_chat_id:
        return

    update_id = update.update_id if isinstance(update, Update) else None
    update_label = str(update_id) if update_id is not None else "sin id"
    await _send_log_document(
        bot,
        log_chat_id,
        debug_text.encode("utf-8"),
        f"Debug del error de la update {update_label}.txt",
    )


def _update_chat_context(update: object) -> str | None:
    if not isinstance(update, Update):
        return None
    chat = update.effective_chat
    if chat is None:
        return None
    raw_name = (
        getattr(chat, "title", None)
        or getattr(chat, "full_name", None)
        or getattr(chat, "username", None)
    )
    name = " ".join(str(raw_name).split())[:200] if raw_name else None
    return f"{name} ({chat.id})" if name else str(chat.id)


async def _send_log_document(
    bot: Bot,
    log_chat_id: str,
    payload: bytes,
    filename: str,
) -> bool:
    async def send_document() -> None:
        await bot.send_document(
            chat_id=_parse_chat_id(log_chat_id), **_log_topic(log_chat_id),
            document=BytesIO(payload),
            filename=filename,
            read_timeout=TELEGRAM_DOCUMENT_TIMEOUT_SECONDS,
            write_timeout=TELEGRAM_DOCUMENT_TIMEOUT_SECONDS,
            connect_timeout=TELEGRAM_DOCUMENT_TIMEOUT_SECONDS,
            pool_timeout=TELEGRAM_DOCUMENT_TIMEOUT_SECONDS,
        )

    try:
        await send_document()
    except (TelegramError, OSError, ValueError) as exc:
        logger.warning("No pude enviar el TXT de un error al canal de logging: %s", exc)
        return False
    return True


def _log_topic(chat_id: str | int) -> dict[str, int]:
    return {"message_thread_id": 1349} if str(chat_id) == "-1004440313456" else {}


async def _send_log_event(bot: Bot, log_chat_id: str | None, text: str) -> bool:
    return await _send_log_text_with_truncation(bot, log_chat_id, text)


async def _send_log_text_with_truncation(
    bot: Bot,
    log_chat_id: str | None,
    text: str,
    truncation_notice: str | None = None,
) -> bool:
    if not log_chat_id:
        save_logging_status(False, "El canal de logging no está configurado.")
        return False

    try:
        was_truncated = len(text) > TELEGRAM_MESSAGE_LIMIT_CHARS
        await bot.send_message(
            chat_id=_parse_chat_id(log_chat_id), **_log_topic(log_chat_id),
            text=text[:TELEGRAM_MESSAGE_LIMIT_CHARS],
        )
        if was_truncated and truncation_notice:
            await bot.send_message(chat_id=_parse_chat_id(log_chat_id), **_log_topic(log_chat_id), text=truncation_notice)
        save_logging_status(True, "Canal de logging accesible.")
    except (TelegramError, ValueError) as exc:
        logger.warning("No pude enviar evento al canal de logging: %s", exc)
        save_logging_status(
            False,
            "No se pudo acceder al canal configurado. Verificá que el bot sea miembro y tenga permiso para enviar mensajes.",
        )
        return False

    return True


async def _send_announcement(
    bot: Bot,
    announcements_chat_id: str | None,
    text: str,
    log_chat_id: str | None = None,
    language: str = DEFAULT_LANGUAGE,
) -> bool:
    if not announcements_chat_id:
        return False

    try:
        was_truncated = len(text) > TELEGRAM_MESSAGE_LIMIT_CHARS
        await bot.send_message(
            chat_id=_parse_chat_id(announcements_chat_id), **_log_topic(announcements_chat_id),
            text=text[:TELEGRAM_MESSAGE_LIMIT_CHARS],
            link_preview_options=DISABLED_LINK_PREVIEW_OPTIONS,
        )
        if was_truncated:
            await _send_log_event(bot, log_chat_id, t(language, "long_message.truncated_log"))
    except (TelegramError, ValueError) as exc:
        logger.warning("No pude enviar novedad al canal de anuncios: %s", exc)
        return False

    return True


async def _broadcast_announcement(
    db: Database,
    bot: Bot,
    text: str,
    announcements_chat_id: str | None,
) -> AnnouncementBroadcastResult:
    if not announcement_fits(text, TELEGRAM_MESSAGE_LIMIT_CHARS):
        return AnnouncementBroadcastResult(too_long=True)

    announcement_chat_id = str(announcements_chat_id) if announcements_chat_id else None
    sent_count = 0
    skipped_count = 0
    inactive_count = 0
    failed_count = 0
    for chat in db.list_active_chats():
        if chat.chat_id == announcement_chat_id:
            continue
        settings = db.get_chat_settings(chat.chat_id)
        if not settings.announcements_enabled:
            skipped_count += 1
            continue
        try:
            await bot.send_message(
                chat_id=_parse_chat_id(chat.chat_id), **_log_topic(chat.chat_id),
                text=format_announcement(text, settings.language),
                link_preview_options=DISABLED_LINK_PREVIEW_OPTIONS,
            )
        except TelegramError as exc:
            if _is_bot_removed_error(exc):
                db.mark_chat_inactive(chat.chat_id, "announcement_send_failed")
                inactive_count += 1
            else:
                failed_count += 1
            logger.warning("No pude enviar anuncio al chat %s: %s", chat.chat_id, exc)
            continue
        sent_count += 1

    announcement_channel_sent = False
    if announcement_chat_id:
        channel_language = _chat_language(db, announcement_chat_id)
        try:
            await bot.send_message(
                chat_id=_parse_chat_id(announcement_chat_id), **_log_topic(announcement_chat_id),
                text=format_announcement(text, channel_language),
                link_preview_options=DISABLED_LINK_PREVIEW_OPTIONS,
            )
        except (TelegramError, ValueError) as exc:
            logger.warning("No pude enviar anuncio al canal de anuncios: %s", exc)
        else:
            announcement_channel_sent = True

    return AnnouncementBroadcastResult(
        sent_count=sent_count,
        skipped_count=skipped_count,
        inactive_count=inactive_count,
        failed_count=failed_count,
        announcement_channel_sent=announcement_channel_sent,
    )


async def _create_and_send_backup(
    db: Database,
    message: Message,
) -> BackupResult:
    backup_path = db.create_backup(Path("backups"))
    size_bytes = backup_path.stat().st_size

    if size_bytes > TELEGRAM_DOCUMENT_UPLOAD_LIMIT_BYTES:
        return BackupResult(
            path=backup_path,
            size_bytes=size_bytes,
            max_size_bytes=TELEGRAM_DOCUMENT_UPLOAD_LIMIT_BYTES,
            sent=False,
        )

    await message.reply_document(
        document=backup_path,
        caption=t(_chat_language(db, message.chat.id), "backup.caption"),
        do_quote=True,
    )
    return BackupResult(
        path=backup_path,
        size_bytes=size_bytes,
        max_size_bytes=TELEGRAM_DOCUMENT_UPLOAD_LIMIT_BYTES,
        sent=True,
    )


async def _send_debug_update(
    db: Database,
    message: Message,
    update: Update,
) -> bool:
    debug_json = _serialize_update(update)

    try:
        if len(debug_json) <= TELEGRAM_MESSAGE_LIMIT_CHARS:
            await message.reply_text(
                text=debug_json,
                do_quote=True,
            )
            return True

        update_id = update.update_id if isinstance(update, Update) else None
        update_label = str(update_id) if update_id is not None else "sin id"
        filename = f"Debug de la update {update_label}"
        payload = debug_json.encode("utf-8")

        async def send_document() -> None:
            await message.reply_document(
                document=BytesIO(payload),
                filename=filename,
                do_quote=True,
                read_timeout=TELEGRAM_DOCUMENT_TIMEOUT_SECONDS,
                write_timeout=TELEGRAM_DOCUMENT_TIMEOUT_SECONDS,
                connect_timeout=TELEGRAM_DOCUMENT_TIMEOUT_SECONDS,
                pool_timeout=TELEGRAM_DOCUMENT_TIMEOUT_SECONDS,
            )

        await send_document()
        return True
    except (TelegramError, OSError) as exc:
        logger.warning("No pude enviar update de debug: %s", exc)
        return False


def _serialize_update(update: object) -> str:
    if isinstance(update, Update):
        payload = update.to_dict()
    elif update is None:
        payload = None
    else:
        payload = update
    return json.dumps(payload, ensure_ascii=False, indent=2, default=repr)


def _is_stale_callback_query_error(exc: BaseException) -> bool:
    if not isinstance(exc, BadRequest):
        return False
    detail = str(exc).casefold()
    return all(marker in detail for marker in STALE_CALLBACK_QUERY_ERROR_MARKERS)


async def _leave_chat(db: Database, bot: Bot, chat_id: int) -> bool:
    try:
        await bot.leave_chat(chat_id)
    except TelegramError as exc:
        logger.warning("No pude salir del chat %s: %s", chat_id, exc)
        return False

    db.mark_chat_inactive(str(chat_id), "left_by_command")
    return True


def _parse_chat_id(raw_chat_id: str) -> int | str:
    if raw_chat_id.lstrip("-").isdigit():
        return int(raw_chat_id)
    return raw_chat_id


def _chat_language(db: Database, chat_id: int | str | None) -> str:
    if chat_id is None:
        return DEFAULT_LANGUAGE
    return db.get_chat_settings(str(chat_id)).language


def _is_bot_removed_error(exc: TelegramError) -> bool:
    if isinstance(exc, Forbidden):
        return True
    if not isinstance(exc, BadRequest):
        return False
    message = str(exc).lower()
    markers = [
        "bot was blocked by the user",
        "bot was kicked",
        "bot is not a member",
        "chat not found",
        "forbidden",
    ]
    return any(marker in message for marker in markers)
