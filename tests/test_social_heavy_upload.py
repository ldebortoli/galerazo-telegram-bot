from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from telegram import MessageEntity
from telegram.error import TelegramError

from galerazo_bot import config, social_heavy_upload as heavy, social_media_worker as worker, social_telegram as delivery, telegram_bot
from galerazo_bot.config import Settings
from galerazo_bot.social_links import HEAVY_POST_BYTES, HEAVY_VIDEO_BYTES, SIZE_LIMIT_EXIT, VIDEO_BYTES, parse_social_link
from tests.test_social_downloads import URL, db, make_message


def settings(path, *, api_id=11, api_hash='fake-hash'):
    return Settings('123:fake-token', frozenset(), None, None, path / 'test.db', telegram_api_id=api_id,
                    telegram_api_hash=api_hash, social_heavy_uploads=True)


def test_startup_cleans_only_old_job_directories_in_private_disk_spool(tmp_path, monkeypatch):
    root = tmp_path / '.social-media-spool'
    old_job = root / 'job-stale'
    old_job.mkdir(parents=True)
    (old_job / 'part.mp4').touch()
    (root / 'outside-job.txt').touch()
    (root / 'job-file.txt').touch()
    spool = heavy.HeavySocialUpload(settings(tmp_path)).spool
    assert spool == root and not old_job.exists()
    assert sorted(file.name for file in spool.iterdir()) == ['job-file.txt', 'outside-job.txt']
    for bad in (settings(tmp_path, api_id=None), settings(tmp_path, api_hash=None)):
        with pytest.raises(ValueError, match='requires TELEGRAM_API_ID'):
            heavy.HeavySocialUpload(bad)
    monkeypatch.setattr(Path, 'is_symlink', lambda path: path == root)
    with pytest.raises(ValueError, match='real directory'):
        heavy.HeavySocialUpload(settings(tmp_path))


@pytest.mark.parametrize(('status', 'count'), [('success', 11), ('bad-bot', 2), ('false-bot', 2),
                                              ('deleted', 2), ('transport', 2)])
async def test_mtproto_is_write_only_and_uploads_ordered_replies(tmp_path, monkeypatch, status, count):
    message = make_message()
    message.set_bot(SimpleNamespace(id=123))
    connected = SimpleNamespace(
        connect=AsyncMock(), disconnect=AsyncMock(), get_input_entity=AsyncMock(return_value='peer'),
        sign_in=AsyncMock(return_value=SimpleNamespace(id=111 if status == 'bad-bot' else 123,
                                                      bot=status != 'false-bot')),
        get_messages=AsyncMock(return_value=None if status == 'deleted' else message),
        send_file=AsyncMock(side_effect=OSError('private request URL') if status == 'transport' else None),
    )
    factory = Mock(return_value=connected)
    monkeypatch.setattr(heavy, 'TelegramClient', factory)
    files = [tmp_path / f'{i:02}.mp4' for i in range(count)]
    service = heavy.HeavySocialUpload(settings(tmp_path))
    if status == 'success':
        await service.send(message, files, 'Original')
        calls = connected.send_file.await_args_list
        assert len(calls) == 2 and len(calls[0].args[1]) == 10 and calls[1].args[1] == str(files[-1])
        assert [call.kwargs['caption'] for call in calls] == ['Original', '']
        assert all(call.kwargs['reply_to'] == message.message_id for call in calls)
    else:
        with pytest.raises(TelegramError) as error:
            await service.send(message, files, '')
        assert 'private request URL' not in str(error.value)
        assert connected.send_file.await_count == (1 if status == 'transport' else 0)
    connected.disconnect.assert_awaited_once()
    assert factory.call_args.kwargs['receive_updates'] is False
    assert factory.call_args.kwargs['request_retries'] == 2


@pytest.mark.parametrize('state', ['disabled', 'unavailable', 'busy', 'disk-full', 'small', 'large', 'album'])
async def test_only_large_results_use_mtproto_and_spool_is_always_removed(db, tmp_path, monkeypatch, state):
    db.set_social_downloads_enabled('-41', True)
    spool = tmp_path / 'heavy'
    spool.mkdir()
    sender = AsyncMock()
    service = delivery.SocialDownloads(None if state == 'unavailable' else SimpleNamespace(spool=spool, send=sender))
    if state == 'busy':
        await service._heavy_slot.acquire()
    usage = Mock(return_value=SimpleNamespace(free=0 if state == 'disk-full' else HEAVY_POST_BYTES * 3))
    monkeypatch.setattr(delivery.shutil, 'disk_usage', usage)
    regular = AsyncMock()
    notice = AsyncMock()
    monkeypatch.setattr(delivery, '_send_media', regular)
    monkeypatch.setattr(service, '_report', notice)
    origins = []

    async def download(_link, directory, heavy=False):
        origins.append(directory.parent)
        if not heavy:
            if state == 'disabled':
                db.set_social_downloads_enabled('-41', False)
            raise delivery.WorkerError('limit', retry_on_disk=True)
        paths = (directory / '01.mp4', directory / '02.mp4') if state == 'album' else (directory / '01.mp4',)
        for path in paths:
            with path.open('wb') as stream:
                stream.truncate({'large': VIDEO_BYTES + 1, 'album': 45_000_000}.get(state, 1024))

    monkeypatch.setattr(delivery, '_download', download)
    message = make_message(text=URL, entities=(MessageEntity('url', 0, len(URL)),))
    application = SimpleNamespace(create_task=Mock())
    await service.consider(application, db, message)
    await application.create_task.call_args.args[0]
    assert not any(spool.iterdir())
    if state in {'small', 'large', 'album'}:
        assert origins[-1] == spool
        assert sender.await_count == int(state in {'large', 'album'})
        assert regular.await_count == int(state == 'small')
    else:
        assert len(origins) == 1
        if state != 'disabled':
            expected = {'unavailable': 'limit', 'busy': 'busy', 'disk-full': 'temporary'}[state]
            notice.assert_awaited_once_with(message, 'es', expected)
        sender.assert_not_awaited()


def test_heavy_worker_bounds_both_video_and_total_bytes(tmp_path, monkeypatch):
    link = parse_social_link('https://youtu.be/EflMbGYHrsA')
    video = ('https://a.googlevideo.com/video', True, {})
    monkeypatch.setattr(worker, '_extract_video', Mock(return_value=worker.ExtractedPost('', (video, video))))
    limits = []

    def copy(_session, _url, _headers, file, limit):
        limits.append(limit)
        file.write_bytes(b'MP4!ftyp')
        return limit

    monkeypatch.setattr(worker, '_copy_media', copy)
    worker.download(link, tmp_path, Mock(), heavy=True)
    assert limits == [HEAVY_VIDEO_BYTES, HEAVY_POST_BYTES - HEAVY_VIDEO_BYTES]


def test_gallery_normalization_respects_remaining_post_disk_budget(tmp_path, monkeypatch):
    link = parse_social_link(URL)
    monkeypatch.setattr(worker, 'HEAVY_POST_BYTES', 10)
    monkeypatch.setattr(worker, '_extract_gallery', Mock(return_value=worker.ExtractedPost('', (
        ('https://cdninstagram.com/p.jpg', False, {}),
    ))))

    def copy(_session, _url, _headers, filename, _limit):
        filename.write_bytes(b'img')
        return 3

    monkeypatch.setattr(worker, '_copy_media', copy)
    monkeypatch.setattr(worker, '_prepare_photo', Mock(return_value=11))
    with pytest.raises(worker.DownloadFailure) as error:
        worker.download(link, tmp_path, Mock(), heavy=True)
    assert error.value.code == SIZE_LIMIT_EXIT


async def test_startup_wires_heavy_transport_only_when_environment_enables_it(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'load_dotenv', lambda: None)
    monkeypatch.setenv('SOCIAL_HEAVY_UPLOADS', '1')
    monkeypatch.setenv('TELEGRAM_API_ID', '123')
    monkeypatch.setenv('TELEGRAM_API_HASH', 'test-only')
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'enabled.db'))
    loaded = config.load_settings()
    app = SimpleNamespace(bot_data={'settings': loaded, 'db': Mock()},
                          bot=SimpleNamespace(get_me=AsyncMock(return_value=SimpleNamespace(id=123))))
    for name in ('_sync_botfather_commands', '_configure_mini_app', '_announce_current_release',
                 '_cleanup_old_paginated_messages', '_send_log_event'):
        monkeypatch.setattr(telegram_bot, name, AsyncMock())
    for name in ('_restore_hisopo_jobs', '_schedule_club_rewards'):
        monkeypatch.setattr(telegram_bot, name, Mock())
    await telegram_bot._post_init(app)
    assert app.bot_data['state'].social_downloads._heavy.spool == tmp_path / '.social-media-spool'
