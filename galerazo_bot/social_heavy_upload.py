from __future__ import annotations

import asyncio
import shutil
from pathlib import Path

from telegram import Message
from telegram.error import TelegramError
from telethon import TelegramClient, functions, types, utils
from telethon.errors import RPCError

from .config import Settings


_UPLOAD_TIMEOUT = 20 * 60


class HeavySocialUpload:
    def __init__(self, settings: Settings) -> None:
        if settings.telegram_api_id is None or not settings.telegram_api_hash:
            raise ValueError('SOCIAL_HEAVY_UPLOADS requires TELEGRAM_API_ID and TELEGRAM_API_HASH')
        self.spool = settings.database_path.parent.resolve() / '.social-media-spool'
        self._token = settings.telegram_bot_token
        self._api_id = settings.telegram_api_id
        self._api_hash = settings.telegram_api_hash
        if self.spool.is_symlink():
            raise ValueError('The social media spool must be a real directory')
        self.spool.mkdir(mode=0o700, exist_ok=True)
        # Initialization runs while this process holds the bot's instance lock.
        for directory in self.spool.glob('job-*'):
            if directory.is_dir() and not directory.is_symlink():
                shutil.rmtree(directory)

    async def prepare_video_ids(self, message: Message, files: list[Path]) -> dict[Path, str]:
        client = TelegramClient(None, self._api_id, self._api_hash, receive_updates=False,
                                timeout=15, request_retries=2, flood_sleep_threshold=0)
        file_ids: dict[Path, str] = {}
        try:
            async with asyncio.timeout(_UPLOAD_TIMEOUT):
                await client.connect()
                sender = await client.sign_in(bot_token=self._token)
                if not sender.bot or sender.id != message.get_bot().id:
                    raise TelegramError('MTProto bot identity mismatch')
                peer = await client.get_input_entity(message.chat_id)
                if not await client.get_messages(peer, ids=message.message_id):
                    raise TelegramError('Original message is unavailable')
                for path in files:
                    source = str(path)
                    uploaded = await client.upload_file(source)
                    attributes, mime_type = utils.get_attributes(source, supports_streaming=True)
                    media = await client(functions.messages.UploadMediaRequest(
                        peer=peer,
                        media=types.InputMediaUploadedDocument(
                            file=uploaded, mime_type=mime_type, attributes=attributes,
                        ),
                    ))
                    file_id = utils.pack_bot_file_id(media)
                    if not file_id:
                        raise TelegramError('Telegram did not return an uploaded video identifier')
                    file_ids[path] = file_id
                return file_ids
        except (RPCError, OSError, ValueError) as error:
            raise TelegramError('MTProto media delivery did not complete') from error
        finally:
            await client.disconnect()
