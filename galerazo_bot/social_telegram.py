from __future__ import annotations

import asyncio
import logging
import os
import shutil
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import ExitStack
from dataclasses import dataclass
from itertools import chain
from pathlib import Path
from tempfile import TemporaryDirectory

from telegram import InputFile, InputMediaPhoto, InputMediaVideo, LinkPreviewOptions, Message, MessageEntity, ReplyParameters
from telegram.error import BadRequest, TelegramError
from telegram.ext import Application

from .database import CachedSocialPost, Database
from .i18n import t
from .social_heavy_upload import HeavySocialUpload
from .social_links import (
    ALBUM_SIZE, CAPTION_LIMIT, HEAVY_POST_BYTES, POST_BYTES, POST_TEXT_FILE, SIZE_LIMIT_EXIT,
    TEXT_LIMIT, VIDEO_BYTES, WORKER_ERRORS, SocialLink, parse_social_link,
)


logger = logging.getLogger(__name__)
SUPPORTED_CHATS = {'private', 'group', 'supergroup'}
_MAX_WAITING_JOBS = 20
_DOWNLOAD_TIMEOUT = 75
_HEAVY_DOWNLOAD_TIMEOUT = 20 * 60


class WorkerError(Exception):
    def __init__(self, reason: str, retry_on_disk: bool = False) -> None:
        super().__init__(reason)
        self.retry_on_disk = retry_on_disk


class InvalidCachedMedia(BadRequest):
    pass


@dataclass(frozen=True)
class SocialMedia:
    is_video: bool
    source: Path | str


def _message_links(message: Message) -> Iterator[SocialLink]:
    types = [MessageEntity.URL, MessageEntity.TEXT_LINK]
    entities = message.parse_entities(types) if message.text else message.parse_caption_entities(types)
    for entity, text in entities.items():
        if link := parse_social_link(entity.url or text):
            yield link


async def _download(link: SocialLink, directory: Path, *, heavy: bool = False) -> None:
    # Limit the child to runtime/OS variables. Production credentials stay in the parent.
    env = {key: value for key, value in os.environ.items()
           if key.upper() in {'PATH', 'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'PATHEXT', 'TEMP', 'TMP', 'LANG'}}
    arguments = [sys.executable, '-m', 'galerazo_bot.social_media_worker', link.url, str(directory)]
    if heavy:
        arguments.append('--heavy')
    process = await asyncio.create_subprocess_exec(
        *arguments,
        cwd=Path(__file__).resolve().parent.parent, env=env,
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        code = await asyncio.wait_for(process.wait(), _HEAVY_DOWNLOAD_TIMEOUT if heavy else _DOWNLOAD_TIMEOUT)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    if code:
        raise WorkerError(WORKER_ERRORS.get(code, 'temporary'), retry_on_disk=code == SIZE_LIMIT_EXIT)


def _fit_text(text: str, limit: int, language: str) -> str:
    data = text.encode('utf-16-le')
    if len(data) <= limit * 2:
        return text
    notice = '\n\n… ' + t(language, 'social.truncated')
    available = limit * 2 - len(notice.encode('utf-16-le'))
    return data[:available].decode('utf-16-le', errors='ignore').rstrip() + notice


def _media_batches(items: list[SocialMedia]) -> Iterator[list[SocialMedia]]:
    batch: list[SocialMedia] = []
    upload_bytes = 0
    for item in items:
        size = item.source.stat().st_size if isinstance(item.source, Path) else 0
        if len(batch) == ALBUM_SIZE or upload_bytes + size > POST_BYTES:
            yield batch
            batch = []
            upload_bytes = 0
        batch.append(item)
        upload_bytes += size
    if batch:
        yield batch


async def _send_media(message: Message, items: list[SocialMedia], caption: str) -> list[Message]:
    bot = message.get_bot()
    sent: list[Message] = []
    params = {
        'chat_id': message.chat_id,
        'message_thread_id': message.message_thread_id if message.is_topic_message else None,
        'reply_parameters': ReplyParameters(message.message_id, allow_sending_without_reply=False),
        'write_timeout': 60,
        'read_timeout': 60,
        'rate_limit_args': 0,
    }
    for batch in _media_batches(items):
        with ExitStack() as stack:
            media = []
            for item in batch:
                content = item.source
                if isinstance(content, Path):
                    content = InputFile(stack.enter_context(content.open('rb')), attach=len(batch) > 1,
                                        read_file_handle=False)
                media.append(InputMediaVideo(content, caption=caption, parse_mode=None, supports_streaming=True)
                             if item.is_video else InputMediaPhoto(content, caption=caption, parse_mode=None))
                caption = ''
            try:
                if len(media) > 1:
                    sent.extend(await bot.send_media_group(media=media, **params))
                elif isinstance(media[0], InputMediaVideo):
                    sent.append(await bot.send_video(video=media[0].media, caption=media[0].caption, parse_mode=None,
                                                     supports_streaming=True, **params))
                else:
                    sent.append(await bot.send_photo(photo=media[0].media, caption=media[0].caption, parse_mode=None,
                                                     **params))
            except BadRequest as error:
                detail = str(error).lower()
                if not sent and any(marker in detail for marker in (
                    'wrong file identifier', 'wrong remote file id', 'file reference expired', 'file_reference_expired',
                )):
                    raise InvalidCachedMedia('Telegram rejected a stored file identifier') from error
                raise
    return sent


async def _publish_post(message: Message, items: list[SocialMedia], text: str, language: str) -> CachedSocialPost:
    if items:
        sent = await _send_media(message, items, _fit_text(text, CAPTION_LIMIT, language))
        media = tuple((True, item.video.file_id) if item.video else (False, item.photo[-1].file_id) for item in sent)
        return CachedSocialPost(text, media)
    if not text:
        raise WorkerError('unavailable')
    await message.reply_text(_fit_text(text, TEXT_LIMIT, language), parse_mode=None, do_quote=True,
                             link_preview_options=LinkPreviewOptions(is_disabled=True))
    return CachedSocialPost(text)


async def _send_post(message: Message, directory: Path, language: str,
                     heavy: HeavySocialUpload | None = None) -> CachedSocialPost:
    body = directory / POST_TEXT_FILE
    text = body.read_text(encoding='utf-8') if body.exists() else ''
    files = sorted(file for file in directory.iterdir() if file.suffix in {'.mp4', '.jpg'})
    oversized = [path for path in files if path.suffix == '.mp4' and path.stat().st_size > VIDEO_BYTES]
    file_ids = await heavy.prepare_video_ids(message, oversized) if heavy and oversized else {}
    items = [SocialMedia(path.suffix == '.mp4', file_ids.get(path, path)) for path in files]
    return await _publish_post(message, items, text, language)


class SocialDownloads:
    def __init__(self, heavy: HeavySocialUpload | None = None) -> None:
        self._heavy = heavy
        self._transfer_lock = asyncio.Lock()
        self._scheduled = 0

    async def consider(self, application: Application, db: Database, message: Message) -> None:
        if message.chat.type not in SUPPORTED_CHATS:
            return
        links = _message_links(message)
        first_link = next(links, None)
        if first_link is None:
            return
        chat_id = message.chat_id
        settings = db.get_chat_settings(str(chat_id))
        if not settings.social_downloads_enabled:
            return
        selected = settings.selected_social_networks
        link = next((candidate for candidate in chain((first_link,), links) if candidate.platform in selected), None)
        if link is None:
            return
        if self._scheduled >= 1 + _MAX_WAITING_JOBS:
            await self._report(message, settings.language, 'busy')
            return
        self._scheduled += 1
        application.create_task(self._run_queued(application, db, message, link), name='social-media-download')

    async def _run_queued(self, application: Application, db: Database, message: Message, link: SocialLink) -> None:
        try:
            async with self._transfer_lock:
                if application.running:
                    await self._deliver(db, message, link)
        finally:
            self._scheduled -= 1

    async def _deliver(self, db: Database, message: Message, link: SocialLink) -> None:
        try:
            settings = db.get_chat_settings(str(message.chat_id))
            if not settings.allows_social_download(link.platform):
                return
            bot_id = message.get_bot().id
            cache_url, *legacy_urls = link.cache_urls
            try:
                cached = db.get_cached_social_post(bot_id, cache_url, aliases=tuple(legacy_urls))
            except sqlite3.Error as error:
                logger.warning('Could not read social post cache (%s)', type(error).__name__)
                cached = None
            if cached is not None:
                items = [SocialMedia(is_video, file_id) for is_video, file_id in cached.media]
                try:
                    post = await _publish_post(message, items, cached.text, settings.language)
                except InvalidCachedMedia:
                    pass
                else:
                    self._save_cache(db, bot_id, cache_url, post)
                    return
            try:
                post = await self._attempt(db, message, link)
            except WorkerError as error:
                if not error.retry_on_disk or self._heavy is None:
                    raise
                if not db.get_chat_settings(str(message.chat_id)).allows_social_download(link.platform):
                    return
                if shutil.disk_usage(self._heavy.spool).free < HEAVY_POST_BYTES * 2:
                    raise WorkerError('temporary') from error
                post = await self._attempt(db, message, link, self._heavy)
            if post is not None:
                self._save_cache(db, bot_id, cache_url, post)
        except WorkerError as error:
            await self._report_if_enabled(db, message, link.platform, str(error))
        except TimeoutError:
            await self._report_if_enabled(db, message, link.platform, 'timeout')
        except TelegramError:
            await self._report_if_enabled(db, message, link.platform, 'send')
        except OSError:
            await self._report_if_enabled(db, message, link.platform, 'temporary')

    async def _attempt(self, db: Database, message: Message, link: SocialLink,
                       heavy: HeavySocialUpload | None = None) -> CachedSocialPost | None:
        with TemporaryDirectory(prefix='job-', dir=heavy.spool if heavy else None) as temporary:
            directory = Path(temporary)
            if heavy:
                await _download(link, directory, heavy=True)
            else:
                await _download(link, directory)
            settings = db.get_chat_settings(str(message.chat_id))
            if settings.allows_social_download(link.platform):
                return await _send_post(message, directory, settings.language, heavy)
            return None

    @staticmethod
    def _save_cache(db: Database, bot_id: int, url: str, post: CachedSocialPost) -> None:
        try:
            db.save_cached_social_post(bot_id, url, post)
        except sqlite3.Error as error:
            logger.warning('Could not save social post cache (%s)', type(error).__name__)

    async def _report_if_enabled(self, db: Database, message: Message, platform: str, reason: str) -> None:
        settings = db.get_chat_settings(str(message.chat_id))
        if settings.allows_social_download(platform):
            await self._report(message, settings.language, reason)

    @staticmethod
    async def _report(message: Message, language: str, reason: str) -> None:
        try:
            await message.reply_text(t(language, f'social.{reason}'), do_quote=True)
        except TelegramError as error:
            logger.warning('Social download reply rejected (%s)', type(error).__name__)
