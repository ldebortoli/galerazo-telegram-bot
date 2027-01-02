from __future__ import annotations

from contextlib import nullcontext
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


@pytest.mark.parametrize('status', ['success', 'bad-bot', 'false-bot', 'deleted', 'transport', 'no-id'])
async def test_mtproto_prepares_videos_without_posting(tmp_path, monkeypatch, status):
    message = make_message()
    message.set_bot(SimpleNamespace(id=123))
    connected = AsyncMock(return_value='media')
    connected.get_input_entity.return_value = heavy.types.InputPeerChat(41)
    connected.sign_in.return_value = SimpleNamespace(id=111 if status == 'bad-bot' else 123,
                                                      bot=status != 'false-bot')
    connected.get_messages.return_value = None if status == 'deleted' else message
    connected.upload_file.return_value = heavy.types.InputFileBig(42, 1, 'video.mp4')
    if status == 'transport':
        connected.upload_file.side_effect = OSError('private request URL')
    factory = Mock(return_value=connected)
    monkeypatch.setattr(heavy, 'TelegramClient', factory)
    encoder = Mock(side_effect=['video-one', 'video-two'] if status != 'no-id' else [None])
    monkeypatch.setattr(heavy.utils, 'pack_bot_file_id', encoder)
    files = [tmp_path / '01.mp4', tmp_path / '02.mp4']
    service = heavy.HeavySocialUpload(settings(tmp_path))
    if status == 'success':
        assert await service.prepare_video_ids(message, files) == dict(zip(files, ('video-one', 'video-two')))
        assert [call.args[0] for call in connected.upload_file.await_args_list] == list(map(str, files))
        requests = [call.args[0] for call in connected.await_args_list]
        assert len(requests) == 2
        assert all(isinstance(request, heavy.functions.messages.UploadMediaRequest) for request in requests)
        assert all(request.media.mime_type == 'video/mp4' for request in requests)
    else:
        with pytest.raises(TelegramError) as error:
            await service.prepare_video_ids(message, files)
        assert 'private request URL' not in str(error.value)
        assert connected.upload_file.await_count == int(status in {'transport', 'no-id'})
    connected.send_file.assert_not_awaited()
    connected.disconnect.assert_awaited_once()
    assert factory.call_args.kwargs['receive_updates'] is False
    assert factory.call_args.kwargs['request_retries'] == 2


@pytest.mark.parametrize('state', ['disabled', 'unavailable', 'disk-full', 'small', 'large', 'album', 'mixed'])
async def test_only_large_results_use_mtproto_and_spool_is_always_removed(db, tmp_path, monkeypatch, state):
    db.set_social_downloads_enabled('-41', True)
    spool = tmp_path / 'heavy'
    spool.mkdir()
    prepare = AsyncMock(side_effect=lambda message, paths: {path: 'cached-video' for path in paths})
    service = delivery.SocialDownloads(None if state == 'unavailable'
                                       else SimpleNamespace(spool=spool, prepare_video_ids=prepare))
    usage = Mock(return_value=SimpleNamespace(free=0 if state == 'disk-full' else HEAVY_POST_BYTES * 3))
    monkeypatch.setattr(delivery.shutil, 'disk_usage', usage)
    regular = AsyncMock(return_value=[SimpleNamespace(video=SimpleNamespace(file_id='confirmed-video'))])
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
        assets = {
            'album': [('01.mp4', VIDEO_BYTES), ('02.mp4', 40_000_000)],
            'large': [('01.mp4', VIDEO_BYTES + 1)],
            'mixed': [('01.jpg', 2_000_000), ('02.mp4', VIDEO_BYTES + 1), ('03.mp4', VIDEO_BYTES)],
        }
        for name, size in assets.get(state, [('01.mp4', 1024)]):
            path = directory / name
            with path.open('wb') as stream:
                stream.truncate(size)

    monkeypatch.setattr(delivery, '_download', download)
    message = make_message(text=URL, entities=(MessageEntity('url', 0, len(URL)),))
    application = SimpleNamespace(running=True, create_task=Mock())
    await service.consider(application, db, message)
    await application.create_task.call_args.args[0]
    assert not any(spool.iterdir())
    if state in {'small', 'large', 'album', 'mixed'}:
        assert origins[-1] == spool
        regular.assert_awaited_once()
        if state in {'large', 'mixed'}:
            prepare.assert_awaited_once()
            [video] = prepare.await_args.args[1]
            assert video.name == ('02.mp4' if state == 'mixed' else '01.mp4')
            assert delivery.SocialMedia(True, 'cached-video') in regular.await_args.args[1]
        else:
            prepare.assert_not_awaited()
            assert not regular.await_args.kwargs
    else:
        assert len(origins) == 1
        if state != 'disabled':
            expected = {'unavailable': 'limit', 'disk-full': 'temporary'}[state]
            notice.assert_awaited_once_with(message, 'es', expected)
        prepare.assert_not_awaited()


def test_heavy_worker_bounds_both_video_and_total_bytes(tmp_path, monkeypatch):
    link = parse_social_link('https://www.instagram.com/reel/abc123')
    video = ('https://media.cdninstagram.com/video', True, {})
    monkeypatch.setattr(worker, '_extract_video', Mock(return_value=worker.ExtractedPost('', (video, video))))
    limits = []

    def copy(_session, _url, _headers, file, limit):
        limits.append(limit)
        file.write_bytes(b'MP4!ftyp')
        return limit

    monkeypatch.setattr(worker, '_copy_media', copy)
    worker.download(link, tmp_path, Mock(), heavy=True)
    assert limits == [2_000_000_000, 40_000_000]
    assert HEAVY_POST_BYTES == 2_040_000_000


@pytest.mark.parametrize('extra_bytes', [0, 1])
def test_worker_streams_the_two_gigabyte_boundary_without_buffering_it(extra_bytes):
    size = 2_000_000_000 + extra_bytes
    count = 0

    def chunks(chunk_size):
        assert chunk_size == 64 * 1024
        chunk = bytes(chunk_size)
        full, remainder = divmod(size, chunk_size)
        for _ in range(full):
            yield chunk
        yield chunk[:remainder]

    def write(block):
        nonlocal count
        count += len(block)

    response = SimpleNamespace(headers={}, raise_for_status=lambda: None, iter_content=chunks)
    session = SimpleNamespace(get=lambda *_args, **_kwargs: nullcontext(response))
    file = SimpleNamespace(open=lambda _mode: nullcontext(SimpleNamespace(write=write)))
    if extra_bytes:
        with pytest.raises(worker.DownloadFailure) as error:
            worker._copy_media(session, 'https://media.cdninstagram.com/test', {}, file, HEAVY_VIDEO_BYTES)
        assert error.value.code == SIZE_LIMIT_EXIT
        assert count < HEAVY_VIDEO_BYTES
    else:
        assert worker._copy_media(session, 'https://media.cdninstagram.com/test', {}, file, HEAVY_VIDEO_BYTES) == size
        assert count == size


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
    app = SimpleNamespace(bot_data={'settings': loaded, 'db': Mock()}, job_queue=Mock(),
                          bot=SimpleNamespace(get_me=AsyncMock(return_value=SimpleNamespace(id=123))))
    for name in ('_sync_botfather_commands', '_configure_mini_app', '_announce_current_release',
                 '_cleanup_old_paginated_messages', '_send_log_event'):
        monkeypatch.setattr(telegram_bot, name, AsyncMock())
    for name in ('_restore_hisopo_jobs', '_schedule_club_rewards'):
        monkeypatch.setattr(telegram_bot, name, Mock())
    await telegram_bot._post_init(app)
    app.job_queue.run_repeating.assert_called_once_with(
        telegram_bot._free_games_job, interval=3600, first=60, name='free-games')
    assert app.bot_data['state'].social_downloads._heavy.spool == tmp_path / '.social-media-spool'
