from __future__ import annotations

import asyncio
import logging
import os
import sys
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

from telegram import InputFile, InputMediaPhoto, InputMediaVideo, LinkPreviewOptions, Message, MessageEntity, ReplyParameters
from telegram.error import TelegramError
from telegram.ext import Application

from .database import Database
from .i18n import t
from .social_links import ALBUM_SIZE, CAPTION_LIMIT, POST_TEXT_FILE, TEXT_LIMIT, WORKER_ERRORS, SocialLink, parse_social_link


logger = logging.getLogger(__name__)
SUPPORTED_CHATS = {'private', 'group', 'supergroup'}
_MAX_JOBS = 2
_DOWNLOAD_TIMEOUT = 75


class WorkerError(Exception):
    pass


def _first_link(message: Message) -> SocialLink | None:
    types = [MessageEntity.URL, MessageEntity.TEXT_LINK]
    entities = message.parse_entities(types) if message.text else message.parse_caption_entities(types)
    for entity, text in entities.items():
        if link := parse_social_link(entity.url or text):
            return link
    return None


async def _download(link: SocialLink, directory: Path) -> None:
    # Limit the child to runtime/OS variables. Production credentials stay in the parent.
    env = {key: value for key, value in os.environ.items()
           if key.upper() in {'PATH', 'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'PATHEXT', 'TEMP', 'TMP', 'LANG'}}
    process = await asyncio.create_subprocess_exec(
        sys.executable, '-m', 'galerazo_bot.social_media_worker', link.url, str(directory),
        cwd=Path(__file__).resolve().parent.parent, env=env,
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        code = await asyncio.wait_for(process.wait(), _DOWNLOAD_TIMEOUT)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    if code:
        raise WorkerError(WORKER_ERRORS.get(code, 'temporary'))


def _fit_text(text: str, limit: int, language: str) -> str:
    data = text.encode('utf-16-le')
    if len(data) <= limit * 2:
        return text
    notice = '\n\n… ' + t(language, 'social.truncated')
    available = limit * 2 - len(notice.encode('utf-16-le'))
    return data[:available].decode('utf-16-le', errors='ignore').rstrip() + notice


async def _send_media(message: Message, files: list[Path], caption: str = '') -> None:
    bot = message.get_bot()
    params = {
        'chat_id': message.chat_id,
        'message_thread_id': message.message_thread_id if message.is_topic_message else None,
        'reply_parameters': ReplyParameters(message.message_id, allow_sending_without_reply=False),
        'write_timeout': 60,
        'read_timeout': 60,
        'rate_limit_args': 0,
    }
    for offset in range(0, len(files), ALBUM_SIZE):
        batch = files[offset:offset + ALBUM_SIZE]
        with ExitStack() as stack:
            media = []
            for file in batch:
                content = InputFile(stack.enter_context(file.open('rb')), attach=len(batch) > 1, read_file_handle=False)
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


async def _send_post(message: Message, directory: Path, language: str) -> None:
    body = directory / POST_TEXT_FILE
    text = body.read_text(encoding='utf-8') if body.exists() else ''
    files = sorted(file for file in directory.iterdir() if file.suffix in {'.mp4', '.jpg'})
    if files:
        await _send_media(message, files, _fit_text(text, CAPTION_LIMIT, language))
    elif text:
        await message.reply_text(_fit_text(text, TEXT_LIMIT, language), parse_mode=None, do_quote=True,
                                 link_preview_options=LinkPreviewOptions(is_disabled=True))
    else:
        raise WorkerError('unavailable')


class SocialDownloads:
    def __init__(self) -> None:
        self._active_chats: set[int] = set()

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
            with TemporaryDirectory(prefix='galerazo-media-') as temporary:
                directory = Path(temporary)
                await _download(link, directory)
                settings = db.get_chat_settings(str(message.chat_id))
                if settings.social_downloads_enabled:
                    await _send_post(message, directory, settings.language)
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
