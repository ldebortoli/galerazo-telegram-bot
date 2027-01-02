from __future__ import annotations

import asyncio
import io
import runpy
import socket
import sys
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest
import requests
from PIL import Image, UnidentifiedImageError

from galerazo_bot import social_media_worker as worker, social_telegram as delivery
from galerazo_bot.social_links import POST_TEXT_FILE, SIZE_LIMIT_EXIT, TEXT_LIMIT, parse_social_link


PHOTO = parse_social_link('https://instagram.com/p/abc123')
VIDEO = parse_social_link('https://www.instagram.com/reel/abc123')
SHORT = parse_social_link('https://vm.tiktok.com/abc123')
TWEET = parse_social_link('https://twitter.com/NASA/status/12345')
MEDIA = 'https://media.cdninstagram.com/picture.jpg'


def dns_entry(ip):
    return (socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, 443))


def test_resolution_only_returns_public_unicast_from_the_selected_provider():
    public = dns_entry('8.8.8.8')
    private = dns_entry('127.0.0.1')
    multicast = dns_entry('224.0.0.1')
    lookup = Mock(return_value=[private, public, multicast])
    assert worker._public_dns(lookup, 'instagram', 'SNS.CDNinstagram.com.', 443) == [public]
    assert worker._public_dns(lookup, 'instagram', 'instagram.com', 443) == [public]
    for host, port in [('cdninstagram.com.invalid', 443), ('instagram.com', 80), (None, 443), ('127.0.0.1', 443)]:
        with pytest.raises(socket.gaierror, match='Blocked'):
            worker._public_dns(lookup, 'instagram', host, port)
    lookup.return_value = [private]
    with pytest.raises(socket.gaierror, match='No public'):
        worker._public_dns(lookup, 'instagram', 'instagram.com', 443)


def response(session, *, url=MEDIA, chunks=(b'data',), headers=None):
    result = session.get.return_value.__enter__.return_value
    result.url = url
    result.headers = {} if headers is None else headers
    result.iter_content.return_value = iter(chunks)
    return result


def test_worker_rejects_youtube_before_any_network_access(tmp_path, monkeypatch):
    session = Mock()
    monkeypatch.setattr(worker.requests, 'Session', session)
    assert worker.main('https://www.youtube.com/watch?v=EflMbGYHrsA', tmp_path) == 2
    session.assert_not_called()
    assert set(worker._DESTINATIONS) == {'instagram', 'tiktok', 'facebook', 'twitter'}
    assert set(worker._VIDEO_EXTRACTORS) == {'instagram', 'tiktok', 'facebook'}
    for network in worker._DESTINATIONS:
        with pytest.raises(socket.gaierror, match='Blocked'):
            worker._public_dns(Mock(), network, 'media.googlevideo.com', 443)


def test_short_link_must_resolve_to_a_concrete_post_on_same_network():
    session = Mock()
    session.get = Mock()
    session.get.return_value = MagicMock()
    result = response(session, url='https://www.tiktok.com/@author/photo/12345')
    assert worker._resolve_short(session, SHORT).kind == 'gallery'
    for url, reason in [('https://www.tiktok.com/login', 3), ('https://www.tiktok.com/', 2),
                        ('https://vm.tiktok.com/again', 2), (PHOTO.url, 2)]:
        result.url = url
        with pytest.raises(worker.DownloadFailure) as exc:
            worker._resolve_short(session, SHORT)
        assert exc.value.code == reason


def test_gallery_only_emits_photo_and_video_in_original_order(monkeypatch):
    video = 'https://media.cdninstagram.com/video'
    monkeypatch.setattr(worker.extractor, 'find', Mock(return_value=iter([
        (worker.Message.Directory, '', {'description': 'Original gallery caption'}),
        (worker.Message.Url, MEDIA, {}),
        (worker.Message.Url, video, {'extension': 'mp4'}),
        (worker.Message.Url, 'https://media.cdninstagram.com/sound.mp3', {}),
    ])))
    assert worker._extract_gallery(PHOTO) == worker.ExtractedPost('Original gallery caption', (
        (MEDIA, False, {}), (video, True, {}),
    ))
    monkeypatch.setattr(worker.extractor, 'find', Mock(return_value=None))
    with pytest.raises(worker.DownloadFailure):
        worker._extract_gallery(PHOTO)


def test_gallery_rejects_large_albums_and_reads_text_only_posts(monkeypatch):
    monkeypatch.setattr(worker, 'MAX_ITEMS', 1)
    gallery = Mock(return_value=iter([(worker.Message.Url, MEDIA, {})] * 2))
    monkeypatch.setattr(worker.extractor, 'find', gallery)
    with pytest.raises(worker.DownloadFailure) as error:
        worker._extract_gallery(PHOTO)
    assert error.value.code == 4
    gallery.return_value = iter([(worker.Message.Directory, '', {'content': 'Solo texto'})])
    assert worker._extract_gallery(TWEET) == worker.ExtractedPost('Solo texto', ())


@pytest.mark.parametrize('metadata', [
    {'url': 'https://media.cdninstagram.com/video', 'description': 'Video description',
     'http_headers': {'Referer': 'https://www.instagram.com'}},
    {'url': 'https://media.cdninstagram.com/video'},
    {'is_live': True}, {}, {'url': 'https://media.cdninstagram.com/video', 'has_drm': True},
])
def test_video_extractor_only_accepts_single_playable_media(monkeypatch, metadata):
    mocked = MagicMock()
    mocked.return_value.__enter__.return_value.extract_info.return_value = metadata
    monkeypatch.setattr(worker, 'YoutubeDL', mocked)
    if not metadata or metadata.get('is_live') or metadata.get('has_drm'):
        with pytest.raises(worker.DownloadFailure):
            worker._extract_video(VIDEO)
    else:
        assert worker._extract_video(VIDEO) == worker.ExtractedPost(metadata.get('description', ''), (
            (metadata['url'], True, metadata.get('http_headers', {})),
        ))
    options = mocked.call_args.args[0]
    assert options['allowed_extractors'] == ['Instagram']
    assert not options['remote_components'] and options['noplaylist']


@pytest.mark.parametrize(('url', 'chunks', 'headers', 'failure'), [
    (MEDIA, (b'ab', b'c'), {'Content-Length': '3'}, None),
    ('http://media.cdninstagram.com/pic.jpg', (), {}, 2),
    (MEDIA, (b'a',), {'Content-Length': '6'}, SIZE_LIMIT_EXIT),
    (MEDIA, (b'abc', b'def'), {}, SIZE_LIMIT_EXIT),
    (MEDIA, (), {}, 2),
])
def test_media_copy_enforces_declared_and_actual_size(tmp_path, url, chunks, headers, failure):
    session = MagicMock()
    response(session, chunks=chunks, headers=headers)
    path = tmp_path / 'result'
    if failure:
        with pytest.raises(worker.DownloadFailure) as exc:
            worker._copy_media(session, url, {}, path, 5)
        assert exc.value.code == failure
    else:
        assert worker._copy_media(session, url, {}, path, 5) == 3
        assert path.read_bytes() == b'abc'


def image_bytes(size):
    stream = io.BytesIO()
    Image.new('RGB', size).save(stream, format='PNG')
    return stream.getvalue()


@pytest.mark.parametrize(('types', 'failure'), [
    (('photo', 'video'), None), ((), 2), (('badvideo',), 2), (('wide',), 4), (('oversize',), 4),
])
def test_download_validates_media_before_exposing_an_album(monkeypatch, tmp_path, types, failure):
    assets = {'photo': image_bytes((64, 64)), 'video': b'MP4!ftypfixt', 'badvideo': b'HTML instead',
              'wide': image_bytes((64, 1)), 'oversize': image_bytes((64, 64))}
    monkeypatch.setattr(worker, '_resolve_short', Mock(return_value=PHOTO))
    monkeypatch.setattr(worker, '_extract_gallery', Mock(return_value=worker.ExtractedPost('', tuple(
        (kind, kind.endswith('video'), {}) for kind in types))))

    def copy(_session, url, _headers, file, _limit):
        file.write_bytes(assets[url])
        return len(assets[url])

    monkeypatch.setattr(worker, '_copy_media', copy)
    if types == ('oversize',):
        monkeypatch.setattr(worker, '_prepare_photo', Mock(return_value=worker.PHOTO_BYTES + 1))
    if failure is None:
        worker.download(SHORT, tmp_path, Mock())
        assert sorted(file.name for file in tmp_path.iterdir()) == ['01.jpg', '02.mp4']
    else:
        with pytest.raises(worker.DownloadFailure) as exc:
            worker.download(SHORT, tmp_path, Mock())
        assert exc.value.code == failure


@pytest.mark.parametrize(('error', 'status'), [
    (None, 0), (worker.DownloadFailure(4), 4), (requests.HTTPError('403'), 3),
    (requests.ConnectionError('connection dropped'), 5), (requests.HTTPError('404'), 2),
    (UnidentifiedImageError(), 2), (Image.DecompressionBombError(), 2),
])
def test_worker_converts_metadata_and_http_failures_to_safe_exit_codes(monkeypatch, tmp_path, error, status):
    original = socket.getaddrinfo
    backend = Mock(side_effect=error)
    monkeypatch.setattr(worker, 'download', backend)
    assert worker.main(VIDEO.url, tmp_path) == status
    assert backend.call_args.args[2].trust_env is False
    assert socket.getaddrinfo is original
    assert worker.main('https://example.com', tmp_path) == 2


def test_worker_as_module_returns_failure_for_non_post(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, 'argv', ['social_media_worker', 'https://example.com', str(tmp_path)])
    with pytest.warns(RuntimeWarning, match='found in sys.modules'), pytest.raises(SystemExit) as error:
        runpy.run_module('galerazo_bot.social_media_worker', run_name='__main__')
    assert error.value.code == 2
    assert worker.config.get(('cache',), 'file') == ':memory:'


def test_direct_mp4_download_keeps_the_video_bytes(tmp_path, monkeypatch):
    original = b'MP4!ftypfixture'
    session = MagicMock()
    response(session, chunks=(original,))
    monkeypatch.setattr(worker, '_extract_video', Mock(return_value=worker.ExtractedPost('Example', (
        ('https://media.cdninstagram.com/test', True, {}),
    ))))
    worker.download(VIDEO, tmp_path, session)
    assert (tmp_path / '01.mp4').read_bytes() == original
    assert (tmp_path / POST_TEXT_FILE).read_text() == 'Example'


def test_twitter_oembed_extracts_only_original_plain_text(monkeypatch, tmp_path):
    monkeypatch.setattr(worker, '_extract_gallery', Mock(side_effect=worker.exception.NotFoundError('post')))
    session = MagicMock()
    session.get.return_value.json.return_value = {
        'html': '<blockquote><p>Hello &amp; <a href="https://x.com/">world</a><br>second line</p>'
                'Author and date<p>Other content</p><br></blockquote><script>wrong</script>',
    }
    worker.download(TWEET, tmp_path, session)
    assert (tmp_path / POST_TEXT_FILE).read_text(encoding='utf-8') == 'Hello & world\nsecond line'
    assert session.get.call_args.args == ('https://publish.x.com/oembed',)


def test_twitter_prefers_full_extractor_text_and_preserves_truncation_signal(monkeypatch, tmp_path):
    long_text = '🙂' * (TEXT_LIMIT + 100)
    monkeypatch.setattr(worker, '_extract_gallery', Mock(return_value=worker.ExtractedPost(long_text, ())))
    session = MagicMock()
    worker.download(TWEET, tmp_path, session)
    session.get.assert_not_called()
    assert (tmp_path / POST_TEXT_FILE).read_text(encoding='utf-8') == long_text[:TEXT_LIMIT + 1]


def test_twitter_keeps_confirmed_media_if_embedding_text_is_unavailable(monkeypatch):
    post = worker.ExtractedPost('', ((MEDIA, False, {}),))
    monkeypatch.setattr(worker, '_extract_gallery', Mock(return_value=post))
    session = MagicMock()
    session.get.return_value.ok = False
    assert worker._extract_twitter(TWEET, session) == post


@pytest.mark.parametrize(('code', 'reason', 'heavy'), [(0, None, False), (3, 'restricted', False),
                                                       (111, 'temporary', False), (SIZE_LIMIT_EXIT, 'limit', True)])
async def test_parent_keeps_credentials_out_of_child_environment(monkeypatch, tmp_path, code, reason, heavy):
    monkeypatch.setenv('TELEGRAM_BOT_TOKEN', 'dummy-secret')
    process = Mock(returncode=code, wait=AsyncMock(return_value=code))
    create = AsyncMock(return_value=process)
    monkeypatch.setattr(asyncio, 'create_subprocess_exec', create)
    if reason:
        with pytest.raises(delivery.WorkerError, match=reason) as error:
            await delivery._download(VIDEO, tmp_path, heavy=heavy)
        assert error.value.retry_on_disk is (code == SIZE_LIMIT_EXIT)
    else:
        await delivery._download(VIDEO, tmp_path)
    assert 'TELEGRAM_BOT_TOKEN' not in create.await_args.kwargs['env']
    assert create.await_args.args[1:] == ('-m', 'galerazo_bot.social_media_worker', VIDEO.url, str(tmp_path)) + (
        ('--heavy',) if heavy else ()
    )


async def test_timed_out_worker_is_killed_and_reaped(monkeypatch, tmp_path):
    monkeypatch.setattr(delivery, '_DOWNLOAD_TIMEOUT', 0.01)
    process = Mock(returncode=None, wait=AsyncMock())

    async def wait():
        if not process.kill.called:
            await asyncio.sleep(1)

    process.wait.side_effect = wait
    monkeypatch.setattr(asyncio, 'create_subprocess_exec', AsyncMock(return_value=process))
    with pytest.raises(TimeoutError):
        await delivery._download(VIDEO, tmp_path)
    process.kill.assert_called_once()
    assert process.wait.await_count == 2
