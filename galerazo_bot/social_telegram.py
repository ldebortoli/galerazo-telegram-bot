from __future__ import annotations

import asyncio
import logging
import os
import shutil
import sys
from collections.abc import Iterator
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

from telegram import InputFile, InputMediaPhoto, InputMediaVideo, LinkPreviewOptions, Message, MessageEntity, ReplyParameters
from telegram.error import TelegramError
from telegram.ext import Application

from .database import Database
from .i18n import t
from .social_heavy_upload import HeavySocialUpload
from .social_links import (
    ALBUM_SIZE, CAPTION_LIMIT, HEAVY_POST_BYTES, POST_BYTES, POST_TEXT_FILE, SIZE_LIMIT_EXIT,
    TEXT_LIMIT, VIDEO_BYTES, WORKER_ERRORS, SocialLink, parse_social_link,
)


logger = logging.getLogger(__name__)
SUPPORTED_CHATS = {'private', 'group', 'supergroup'}
_MAX_JOBS = 2
_DOWNLOAD_TIMEOUT = 75


class WorkerError(Exception):
    def __init__(self, reason: str, retry_on_disk: bool = False) -> None:
        super().__init__(reason)
        self.retry_on_disk = retry_on_disk


def _first_link(message: Message) -> SocialLink | None:
    types = [MessageEntity.URL, MessageEntity.TEXT_LINK]
    entities = message.parse_entities(types) if message.text else message.parse_caption_entities(types)
    for entity, text in entities.items():
        if link := parse_social_link(entity.url or text):
            return link
    return None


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
        code = await asyncio.wait_for(process.wait(), 240 if heavy else _DOWNLOAD_TIMEOUT)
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


def _media_batches(files: list[Path], file_ids: dict[Path, str]) -> Iterator[list[Path]]:
    batch: list[Path] = []
    upload_bytes = 0
    for path in files:
        size = 0 if path in file_ids else path.stat().st_size
        if len(batch) == ALBUM_SIZE or upload_bytes + size > POST_BYTES:
            yield batch
            batch = []
            upload_bytes = 0
        batch.append(path)
        upload_bytes += size
    if batch:
        yield batch


async def _send_media(message: Message, files: list[Path], caption: str = '',
                      *, file_ids: dict[Path, str] | None = None) -> None:
    bot = message.get_bot()
    file_ids = file_ids or {}
    params = {
        'chat_id': message.chat_id,
        'message_thread_id': message.message_thread_id if message.is_topic_message else None,
        'reply_parameters': ReplyParameters(message.message_id, allow_sending_without_reply=False),
        'write_timeout': 60,
        'read_timeout': 60,
        'rate_limit_args': 0,
    }
    for batch in _media_batches(files, file_ids):
        with ExitStack() as stack:
            media = []
            for file in batch:
                content = file_ids.get(file)
                if content is None:
                    content = InputFile(stack.enter_context(file.open('rb')), attach=len(batch) > 1,
                                        read_file_handle=False)
                media.append(InputMediaVideo(content, caption=caption, parse_mode=None, supports_streaming=True)
                             if file.suffix == '.mp4' else InputMediaPhoto(content, caption=caption, parse_mode=None))
                caption = ''
            if len(media) > 1:
                await bot.send_media_group(media=media, **params)
            elif isinstance(media[0], InputMediaVideo):
                await bot.send_video(video=media[0].media, caption=media[0].caption, parse_mode=None,
                                     supports_streaming=True, **params)
            else:
                await bot.send_photo(photo=media[0].media, caption=media[0].caption, parse_mode=None, **params)


async def _send_post(message: Message, directory: Path, language: str, heavy: HeavySocialUpload | None = None) -> None:
    body = directory / POST_TEXT_FILE
    text = body.read_text(encoding='utf-8') if body.exists() else ''
    files = sorted(file for file in directory.iterdir() if file.suffix in {'.mp4', '.jpg'})
    if files:
        caption = _fit_text(text, CAPTION_LIMIT, language)
        oversized = [path for path in files if path.suffix == '.mp4' and path.stat().st_size > VIDEO_BYTES]
        if heavy and oversized:
            file_ids = await heavy.prepare_video_ids(message, oversized)
            await _send_media(message, files, caption, file_ids=file_ids)
        else:
            await _send_media(message, files, caption)
    elif text:
        await message.reply_text(_fit_text(text, TEXT_LIMIT, language), parse_mode=None, do_quote=True,
                                 link_preview_options=LinkPreviewOptions(is_disabled=True))
    else:
        raise WorkerError('unavailable')


class SocialDownloads:
    def __init__(self, heavy: HeavySocialUpload | None = None) -> None:
        self._active_chats: set[int] = set()
        self._heavy = heavy
        self._heavy_slot = asyncio.Lock()

    async def consider(self, application: Application, db: Database, message: Message) -> None:
        if message.chat.type not in SUPPORTED_CHATS or (link := _first_link(message)) is None:
            return
        chat_id = message.chat_id
        settings = db.get_chat_settings(str(chat_id))
        if not settings.social_downloads_enabled:
            return
        if chat_id in self._active_chats or len(self._active_chats) >= _MAX_JOBS:
            await self._report(message, settings.language, 'busy')
            return
        self._active_chats.add(chat_id)
        application.create_task(self._deliver(db, message, link), name='social-media-download')

    async def _deliver(self, db: Database, message: Message, link: SocialLink) -> None:
        try:
            try:
                await self._attempt(db, message, link)
            except WorkerError as error:
                if not error.retry_on_disk or self._heavy is None:
                    raise
                if not db.get_chat_settings(str(message.chat_id)).social_downloads_enabled:
                    return
                if self._heavy_slot.locked():
                    raise WorkerError('busy') from error
                async with self._heavy_slot:
                    if shutil.disk_usage(self._heavy.spool).free < HEAVY_POST_BYTES * 2:
                        raise WorkerError('temporary') from error
                    await self._attempt(db, message, link, self._heavy)
        except WorkerError as error:
            await self._report_if_enabled(db, message, str(error))
        except TimeoutError:
            await self._report_if_enabled(db, message, 'timeout')
        except TelegramError:
            await self._report_if_enabled(db, message, 'send')
        except OSError:
            await self._report_if_enabled(db, message, 'temporary')
        finally:
            self._active_chats.remove(message.chat_id)

    async def _attempt(self, db: Database, message: Message, link: SocialLink,
                       heavy: HeavySocialUpload | None = None) -> None:
        with TemporaryDirectory(prefix='job-', dir=heavy.spool if heavy else None) as temporary:
            directory = Path(temporary)
            if heavy:
                await _download(link, directory, heavy=True)
            else:
                await _download(link, directory)
            settings = db.get_chat_settings(str(message.chat_id))
            if settings.social_downloads_enabled:
                await _send_post(message, directory, settings.language, heavy)

    async def _report_if_enabled(self, db: Database, message: Message, reason: str) -> None:
        settings = db.get_chat_settings(str(message.chat_id))
        if settings.social_downloads_enabled:
            await self._report(message, settings.language, reason)

    @staticmethod
    async def _report(message: Message, language: str, reason: str) -> None:
        try:
            await message.reply_text(t(language, f'social.{reason}'), do_quote=True)
        except TelegramError as error:
            logger.warning('Social download reply rejected (%s)', type(error).__name__)
