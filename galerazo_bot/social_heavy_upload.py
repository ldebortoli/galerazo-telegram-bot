from __future__ import annotations

import asyncio
import shutil
from pathlib import Path

from telegram import Message
from telegram.error import TelegramError
from telethon import TelegramClient
from telethon.errors import RPCError

from .config import Settings
from .social_links import ALBUM_SIZE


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

    async def send(self, message: Message, files: list[Path], caption: str) -> None:
        client = TelegramClient(None, self._api_id, self._api_hash, receive_updates=False,
                                timeout=15, request_retries=2, flood_sleep_threshold=0)
        try:
            async with asyncio.timeout(300):
                await client.connect()
                sender = await client.sign_in(bot_token=self._token)
                if not sender.bot or sender.id != message.get_bot().id:
                    raise TelegramError('MTProto bot identity mismatch')
                peer = await client.get_input_entity(message.chat_id)
                if not await client.get_messages(peer, ids=message.message_id):
                    raise TelegramError('Original message is unavailable')
                for start in range(0, len(files), ALBUM_SIZE):
                    batch = [str(path) for path in files[start:start + ALBUM_SIZE]]
                    payload = batch[0] if len(batch) == 1 else batch
                    await client.send_file(peer, payload, caption=caption, parse_mode=None,
                                           reply_to=message.message_id, supports_streaming=True)
                    caption = ''
        except (RPCError, OSError, ValueError) as error:
            raise TelegramError('MTProto media delivery did not complete') from error
        finally:
            await client.disconnect()
