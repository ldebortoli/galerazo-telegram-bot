from __future__ import annotations

import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from telegram import MessageEntity
from telegram.error import BadRequest, TimedOut

from galerazo_bot import database, social_telegram as delivery
from galerazo_bot.database import CachedSocialPost, SOCIAL_CACHE_TTL_SECONDS
from galerazo_bot.social_links import POST_TEXT_FILE, parse_social_link
from tests.test_social_downloads import URL, db, make_message


CACHE_URL = parse_social_link(URL).url
YOUTUBE_URL = 'https://youtu.be/EflMbGYHrsA'
YOUTUBE_WATCH = 'https://www.youtube.com/watch?v=EflMbGYHrsA'
YOUTUBE_SHORTS = 'https://www.youtube.com/shorts/EflMbGYHrsA'


@pytest.fixture
def clock(monkeypatch):
    clock = Mock(return_value=1_000_000_000.0)
    monkeypatch.setattr(database, 'time', clock)
    return clock


def cache_message(*urls):
    text = ' '.join(urls)
    entities = []
    offset = 0
    for url in urls:
        entities.append(MessageEntity('url', offset, len(url)))
        offset += len(url) + 1
    message = make_message(text=text, entities=entities)
    bot = SimpleNamespace(
        id=123,
        send_photo=AsyncMock(return_value=SimpleNamespace(video=None, photo=[SimpleNamespace(file_id='telegram-photo')])),
        send_message=AsyncMock(),
        send_media_group=AsyncMock(return_value=[SimpleNamespace(
            video=SimpleNamespace(file_id='telegram-video'),
        ), SimpleNamespace(video=None, photo=[SimpleNamespace(file_id='telegram-photo')])]),
    )
    message.set_bot(bot)
    return message, bot


async def deliver(service, db, message):
    tasks = Mock()
    await service.consider(SimpleNamespace(running=True, create_task=tasks), db, message)
    if tasks.called:
        await tasks.call_args.args[0]
    return tasks.called


def cache_rows(db):
    with sqlite3.connect(db.path) as conn:
        return conn.execute('SELECT url, expires_at FROM social_post_cache ORDER BY url').fetchall()


@pytest.mark.parametrize('url', [YOUTUBE_URL, YOUTUBE_WATCH, YOUTUBE_SHORTS])
async def test_retired_links_never_queue_work_even_with_a_valid_cache_entry(db, monkeypatch, url):
    db.set_social_downloads_enabled('-41', True)
    db.save_cached_social_post(123, url, CachedSocialPost('Old', ((True, 'old-id'),)))
    service = delivery.SocialDownloads()
    message, bot = cache_message(url)
    monkeypatch.setattr(db, 'get_cached_social_post', Mock())
    assert not await deliver(service, db, message)
    assert service._scheduled == 0
    db.get_cached_social_post.assert_not_called()
    bot.send_message.assert_not_awaited()


@pytest.mark.parametrize('network, url', [
    ('instagram', 'https://www.instagram.com/reel/abc123'),
    ('tiktok', 'https://www.tiktok.com/@author/video/12345'),
    ('facebook', 'https://www.facebook.com/reel/12345'),
    ('twitter', 'https://x.com/NASA/status/12345'),
])
async def test_mixed_messages_skip_removed_platform_and_reuse_other_videos(db, monkeypatch, network, url):
    db.set_social_downloads_enabled('-41', True)
    db.set_social_download_networks('-41', frozenset({network}))
    db.save_cached_social_post(123, YOUTUBE_WATCH, CachedSocialPost('Old', ((True, 'old-id'),)))
    service = delivery.SocialDownloads()
    attempted = []

    async def download(link, directory):
        attempted.append(link.url)
        (directory/'01.mp4').touch()
        (directory/POST_TEXT_FILE).write_text('Video caption', encoding='utf-8')

    monkeypatch.setattr(delivery, '_download', download)
    for index, first in enumerate((YOUTUBE_WATCH, YOUTUBE_SHORTS, YOUTUBE_URL)):
        message, bot = cache_message(first, url, YOUTUBE_WATCH)
        bot.send_video = AsyncMock(return_value=SimpleNamespace(video=SimpleNamespace(file_id='new-id')))
        assert await deliver(service, db, message)
        bot.send_video.assert_awaited_once()
        assert bot.send_video.await_args.kwargs['caption'] == 'Video caption'
        if index:
            assert bot.send_video.await_args.kwargs['video'] == 'new-id'

    assert attempted == [url]
    assert db.get_cached_social_post(123, url) == CachedSocialPost('Video caption', ((True, 'new-id'),))
    assert db.get_cached_social_post(124, url) is None


@pytest.mark.parametrize('allow_tiktok', [True, False])
async def test_disallowed_links_never_use_cache_and_do_not_hide_later_allowed_links(db, monkeypatch, allow_tiktok):
    db.set_social_downloads_enabled('-41', True)
    db.set_social_download_networks('-41', frozenset({'tiktok'}) if allow_tiktok else frozenset())
    db.save_cached_social_post(123, CACHE_URL, CachedSocialPost('Never send', ((False, 'old-instagram'),)))
    service = delivery.SocialDownloads()
    message, bot = cache_message(URL, YOUTUBE_URL, 'https://www.tiktok.com/@author/video/12345')
    report = AsyncMock()
    monkeypatch.setattr(service, '_report', report)
    download = AsyncMock(side_effect=delivery.WorkerError('restricted'))
    monkeypatch.setattr(delivery, '_download', download)

    assert await deliver(service, db, message) is allow_tiktok
    if allow_tiktok:
        assert download.await_args.args[0].platform == 'tiktok'
    else:
        download.assert_not_awaited()
        report.assert_not_awaited()
    bot.send_photo.assert_not_awaited()


@pytest.mark.parametrize('failure', [None, delivery.WorkerError('limit', retry_on_disk=True)])
async def test_disabling_a_network_during_extraction_stops_delivery_and_retry(db, monkeypatch, tmp_path, failure):
    db.set_social_downloads_enabled('-41', True)
    service = delivery.SocialDownloads(SimpleNamespace(spool=tmp_path))
    message, bot = cache_message(URL)
    report = AsyncMock()
    monkeypatch.setattr(service, '_report', report)

    async def download(_link, directory):
        (directory/'01.jpg').touch()
        db.set_social_download_networks('-41', frozenset({'tiktok'}))
        if failure:
            raise failure

    monkeypatch.setattr(delivery, '_download', download)
    assert await deliver(service, db, message)
    report.assert_not_awaited()
    bot.send_photo.assert_not_awaited()
    assert db.get_cached_social_post(123, CACHE_URL) is None


async def test_disabled_after_queuing_never_reads_the_cache(db, monkeypatch):
    db.set_social_downloads_enabled('-41', True)
    message, _ = cache_message(URL)
    tasks = Mock()
    service = delivery.SocialDownloads()
    await service.consider(SimpleNamespace(running=True, create_task=tasks), db, message)
    db.set_social_download_networks('-41', frozenset())
    read = Mock()
    monkeypatch.setattr(db, 'get_cached_social_post', read)
    await tasks.call_args.args[0]
    read.assert_not_called()


async def test_cached_media_uses_telegram_ids_and_slides_expiry_only_after_complete_delivery(db, monkeypatch, clock):
    db.set_social_downloads_enabled('-41', True)
    obsolete = 'https://youtu.be/old12345678'
    db.save_cached_social_post(123, obsolete, CachedSocialPost('Expired'))
    start = clock.return_value
    clock.return_value += SOCIAL_CACHE_TTL_SECONDS
    service = delivery.SocialDownloads()
    message, bot = cache_message(URL)

    assert db.get_cached_social_post(123, obsolete) is None
    assert cache_rows(db) == [(obsolete, start + SOCIAL_CACHE_TTL_SECONDS)]

    async def download(_link, directory):
        (directory/'01.mp4').touch()
        (directory/'02.jpg').touch()
        (directory/POST_TEXT_FILE).write_text('Texto original', encoding='utf-8')

    monkeypatch.setattr(delivery, '_download', download)
    first_send = bot.send_media_group.return_value

    async def send_first(**kwargs):
        assert cache_rows(db) == [(obsolete, start + SOCIAL_CACHE_TTL_SECONDS)]
        return first_send
    bot.send_media_group.side_effect = send_first
    assert await deliver(service, db, message)
    post = db.get_cached_social_post(123, CACHE_URL)
    assert post == CachedSocialPost('Texto original', ((True, 'telegram-video'), (False, 'telegram-photo')))
    assert db.get_cached_social_post(124, CACHE_URL) is None
    first_expiration = clock.return_value + SOCIAL_CACHE_TTL_SECONDS
    assert cache_rows(db) == [(CACHE_URL, first_expiration)]

    download = AsyncMock()
    monkeypatch.setattr(delivery, '_download', download)
    clock.return_value += 3600

    async def send_cached(**kwargs):
        assert cache_rows(db) == [(CACHE_URL, first_expiration)]
        assert [item.media for item in kwargs['media']] == ['telegram-video', 'telegram-photo']
        assert [item.caption for item in kwargs['media']] == ['Texto original', '']
        return first_send
    bot.send_media_group.side_effect = send_cached
    assert await deliver(service, db, message)
    download.assert_not_awaited()
    assert cache_rows(db) == [(CACHE_URL, clock.return_value + SOCIAL_CACHE_TTL_SECONDS)]

    clock.return_value += 3600
    bot.send_media_group.side_effect = TimedOut()
    monkeypatch.setattr(service, '_report', AsyncMock())
    assert await deliver(service, db, message)
    assert cache_rows(db) == [(CACHE_URL, clock.return_value - 3600 + SOCIAL_CACHE_TTL_SECONDS)]
    download.assert_not_awaited()


@pytest.mark.parametrize('download_succeeds', [True, False])
async def test_bad_cached_file_id_tries_fresh_download_and_only_success_replaces_it(db, monkeypatch, download_succeeds):
    db.set_social_downloads_enabled('-41', True)
    stale = CachedSocialPost('Old', ((False, 'broken-file-id'),))
    db.save_cached_social_post(123, CACHE_URL, stale)
    service = delivery.SocialDownloads()
    message, bot = cache_message(URL)
    fresh = bot.send_photo.return_value
    bot.send_photo.side_effect = [BadRequest('Wrong file identifier/HTTP URL specified'), fresh]

    async def download(_link, directory):
        assert db.get_cached_social_post(123, CACHE_URL) == stale
        if not download_succeeds:
            raise delivery.WorkerError('restricted')
        (directory/'01.jpg').touch()

    monkeypatch.setattr(delivery, '_download', download)
    monkeypatch.setattr(service, '_report', AsyncMock())
    await deliver(service, db, message)
    expected = CachedSocialPost('', ((False, 'telegram-photo'),)) if download_succeeds else stale
    assert db.get_cached_social_post(123, CACHE_URL) == expected
    assert bot.send_photo.await_count == (2 if download_succeeds else 1)


@pytest.mark.parametrize('error', [BadRequest('Wrong file identifier'), BadRequest('Chat not found')])
async def test_failed_cached_album_does_not_repeat_or_refresh(db, monkeypatch, clock, error):
    db.set_social_downloads_enabled('-41', True)
    db.save_cached_social_post(123, CACHE_URL, CachedSocialPost('Album', ((False, 'old-photo'),) * 11))
    rows = cache_rows(db)
    clock.return_value += 10
    service = delivery.SocialDownloads()
    message, bot = cache_message(URL)
    if 'identifier' in str(error):
        bot.send_media_group.return_value = [bot.send_photo.return_value] * 10
        bot.send_photo.side_effect = error
    else:
        bot.send_media_group.side_effect = error
    download = AsyncMock()
    monkeypatch.setattr(delivery, '_download', download)
    monkeypatch.setattr(service, '_report', AsyncMock())
    await deliver(service, db, message)
    download.assert_not_awaited()
    service._report.assert_awaited_once_with(message, 'es', 'send')
    assert cache_rows(db) == rows


async def test_cached_text_only_post_and_cache_io_errors_do_not_block_delivery(db, monkeypatch):
    db.set_social_downloads_enabled('-41', True)
    db.save_cached_social_post(123, CACHE_URL, CachedSocialPost('Public text'))
    service = delivery.SocialDownloads()
    message, bot = cache_message(URL)
    monkeypatch.setattr(db, 'save_cached_social_post', Mock(side_effect=sqlite3.OperationalError('unavailable')))
    download = AsyncMock()
    monkeypatch.setattr(delivery, '_download', download)
    await deliver(service, db, message)
    download.assert_not_awaited()
    assert bot.send_message.await_args.kwargs['text'] == 'Public text'
    assert bot.send_message.await_args.kwargs['reply_parameters'].message_id == message.message_id
    monkeypatch.setattr(db, 'get_cached_social_post', Mock(side_effect=sqlite3.OperationalError('unavailable')))

    async def download_after_read_error(_link, directory):
        (directory/POST_TEXT_FILE).write_text('Fresh text', encoding='utf-8')

    monkeypatch.setattr(delivery, '_download', download_after_read_error)
    await deliver(service, db, message)
    assert bot.send_message.await_args.kwargs['text'] == 'Fresh text'
