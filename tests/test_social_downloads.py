from __future__ import annotations

import asyncio
import sqlite3
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from telegram import Chat, InputMediaPhoto, InputMediaVideo, Message, MessageEntity
from telegram.error import BadRequest

from galerazo_bot import social_telegram as delivery, telegram_bot
from galerazo_bot.chat_config import build_social_menu
from galerazo_bot.database import ChatSettings, Database
from galerazo_bot.i18n import t
from galerazo_bot.language_catalogs import LANGUAGE_OPTIONS, SOCIAL_LOCALES
from galerazo_bot.social_links import ALL_SOCIAL_NETWORKS, CAPTION_LIMIT, POST_TEXT_FILE, SOCIAL_NETWORKS, TEXT_LIMIT, parse_social_link


URL = 'https://www.instagram.com/p/abc123'


@pytest.mark.parametrize(('url', 'platform', 'kind'), [
    (URL, 'instagram', 'gallery'),
    ('http://instagram.com/reel/abc123/?igsh=foo#tracking', 'instagram', 'video'),
    ('instagram.com/share/reel/abc123', 'instagram', 'redirect'),
    ('https://www.tiktok.com/@galerazo/video/12345', 'tiktok', 'video'),
    ('https://www.tiktok.com/@galerazo/photo/12345', 'tiktok', 'gallery'),
    ('https://www.tiktok.com/t/abc123', 'tiktok', 'redirect'),
    ('https://vm.tiktok.com/ABC123', 'tiktok', 'redirect'),
    ('https://fb.watch/xyz123', 'facebook', 'redirect'),
    ('https://www.facebook.com/share/r/abc123', 'facebook', 'redirect'),
    ('https://facebook.com/reel/12345', 'facebook', 'video'),
    ('https://m.facebook.com/watch/?v=12345', 'facebook', 'video'),
    ('https://facebook.com/photo.php?fbid=12345', 'facebook', 'gallery'),
    ('https://facebook.com/media/set?set=a.12345', 'facebook', 'gallery'),
    ('https://facebook.com/groups/gallery/posts/12345', 'facebook', 'gallery'),
    ('https://twitter.com/NASA/status/12345/photo/1?s=20', 'twitter', 'gallery'),
    ('https://x.com/jack/status/20', 'twitter', 'gallery'),
])
def test_post_links_are_classified_and_normalized(url, platform, kind):
    result = parse_social_link(url)
    assert (result.platform, result.kind) == (platform, kind)
    assert result.url.startswith('https://')
    assert not any(marker in result.url for marker in ('tracking', 'igsh', 'list=', 'm.facebook', 'm.youtube'))


@pytest.mark.parametrize('url', [
    'https://evil.example/instagram.com/p/abc', 'https://instagram.com.evil.example/p/abc',
    'https://instagram.com@evil.example/p/abc', 'https://www.instagram.com:443/p/abc',
    'https://www.instagram.com/p/ábc', 'file://instagram.com/p/abc', 'https://[malformed',
    'https://instagram.com/../p/abc', 'https://instagram.com\\@example.com/p/abc',
    'https://youtu.be/EflMbGYHrsA', 'https://m.youtube.com/shorts/EflMbGYHrsA',
    'https://youtube.com/watch?v=EflMbGYHrsA&list=ignore', 'https://www.youtube.com/watch?v=EflMbGYHrsA',
    'https://youtube.com/playlist?list=ABC', 'https://youtube.com/watch?v=bad',
    'https://youtu.be/short', 'https://tiktok.com/@user', 'https://facebook.com/groups/12',
    'https://facebook.com/watch?v=bad', 'https://facebook.com/photo', 'https://facebook.com/media/set',
    'https://instagram.com/' + 'a' * 2048,
    'https://x.com/NASA', 'https://x.com/i/trending/1234', 'https://x.com/jack/status/abc',
])
def test_links_to_other_destinations_and_non_posts_are_ignored(url):
    assert parse_social_link(url) is None


def make_message(chat_type='supergroup', *, chat_id=-41, text=None, caption=None, entities=(), caption_entities=(), topic=False):
    message = Message(1, datetime.now(timezone.utc), Chat(chat_id, chat_type), text=text, caption=caption,
                      entities=entities, caption_entities=caption_entities, is_topic_message=topic,
                      message_thread_id=7)
    message.set_bot(SimpleNamespace(id=123))
    return message


def test_message_entities_handle_utf16_and_caption_links():
    other = 'https://example.com/'
    plain = make_message(text=f'🔗{other} {URL}', entities=(MessageEntity('url', 2, len(other)),
                         MessageEntity('url', 3 + len(other), len(URL))))
    caption = make_message(caption='Instagram', caption_entities=(MessageEntity('text_link', 0, 9, url=URL),))
    assert list(delivery._message_links(plain)) == list(delivery._message_links(caption)) == [parse_social_link(URL)]
    assert list(delivery._message_links(make_message(text='Hi'))) == []


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / 'bot.sqlite3')
    database.register_chat('-41', 'supergroup', 'QA')
    database.register_chat('-42', 'supergroup', 'After migration')
    return database


@pytest.mark.parametrize('chat_type', ['private', 'group', 'supergroup'])
async def test_setting_defaults_off_enables_and_disables_only_that_chat(db, chat_type):
    message = SimpleNamespace(chat=Chat(-41, chat_type), edit_text=AsyncMock())
    assert not db.get_chat_settings('-41').social_downloads_enabled
    assert await telegram_bot._handle_config_callback(db, message, ('social',)) is None
    markup = message.edit_text.await_args.kwargs['reply_markup']
    assert markup.inline_keyboard[0][1].text == f"[ {t('es', 'config.no')} ]"
    assert await telegram_bot._handle_config_callback(db, message, ('social', 'bad')) is None
    assert await telegram_bot._handle_config_callback(db, message, ('social', '1')) == t('es', 'config.updated')
    assert db.get_chat_settings('-41').social_downloads_enabled
    assert not db.get_chat_settings('-42').social_downloads_enabled
    assert await telegram_bot._handle_config_callback(db, message, ('social', '1')) is None
    await telegram_bot._handle_config_callback(db, message, ('social', '0'))
    assert not db.get_chat_settings('-41').social_downloads_enabled


def test_group_migration_preserves_opt_in(db):
    db.set_social_downloads_enabled('-41', True)
    db.set_social_download_networks('-41', frozenset({'facebook'}))
    db.migrate_chat_id('-41', '-42')
    assert db.resolve_chat_id('-41') == '-42'
    settings = db.get_chat_settings('-42')
    assert settings.social_downloads_enabled
    assert settings.social_download_networks == frozenset({'facebook'})


def test_existing_chat_keeps_downloads_enabled_for_all_networks_after_upgrade(db):
    db.set_social_downloads_enabled('-41', True)
    with sqlite3.connect(db.path) as conn:
        conn.execute('ALTER TABLE chat_settings DROP COLUMN social_download_networks')
    upgraded = Database(db.path)
    settings = upgraded.get_chat_settings('-41')
    assert settings.social_downloads_enabled
    assert settings.social_download_networks is None
    assert settings.selected_social_networks == ALL_SOCIAL_NETWORKS


async def test_network_buttons_preserve_manual_choices_and_enable_all(db):
    message = SimpleNamespace(chat=Chat(-41, 'supergroup'), edit_text=AsyncMock())
    callback = telegram_bot._handle_config_callback
    await callback(db, message, ('social', '1'))
    keyboard = message.edit_text.await_args.kwargs['reply_markup'].inline_keyboard
    assert [row[0].text for row in keyboard[1:-1]] == ['✅ Todas', *(f'✅ {name}' for name in SOCIAL_NETWORKS.values())]
    assert await callback(db, message, ('social', 'all', '1')) is None
    assert await callback(db, message, ('social', 'all', '0')) == t('es', 'config.updated')
    assert db.get_chat_settings('-41').social_download_networks == ALL_SOCIAL_NETWORKS
    keyboard = message.edit_text.await_args.kwargs['reply_markup'].inline_keyboard
    assert [row[0].text for row in keyboard[1:-1]] == ['❌ Todas', *(f'✅ {name}' for name in SOCIAL_NETWORKS.values())]
    await callback(db, message, ('social', 'all', '1'))
    assert db.get_chat_settings('-41').social_download_networks is None
    assert await callback(db, message, ('social', 'instagram', '1')) is None
    await callback(db, message, ('social', 'instagram', '0'))
    keyboard = message.edit_text.await_args.kwargs['reply_markup'].inline_keyboard
    assert [row[0].text for row in keyboard[1:3]] == ['❌ Todas', '❌ Instagram']
    assert await callback(db, message, ('social', 'invalid', '0')) is None
    assert await callback(db, message, ('social', 'all', '0', '0')) is None
    await callback(db, message, ('social', '0'))
    assert await callback(db, message, ('social', 'instagram', '1')) is None
    assert db.get_chat_settings('-41').selected_social_networks == ALL_SOCIAL_NETWORKS - {'instagram'}
    await callback(db, message, ('social', '1'))
    await callback(db, message, ('social', 'instagram', '1'))
    assert db.get_chat_settings('-41').social_download_networks == ALL_SOCIAL_NETWORKS
    await callback(db, message, ('social', 'all', '1'))
    await callback(db, message, ('social', 'all', '0'))
    assert await callback(db, message, ('social', 'all', '0')) is None
    assert db.get_chat_settings('-42').social_download_networks is None


@pytest.mark.parametrize(('legacy', 'remaining'), [
    ('youtube', frozenset()),
    ('youtube tiktok facebook', frozenset({'tiktok', 'facebook'})),
    ('facebook instagram tiktok twitter youtube', ALL_SOCIAL_NETWORKS),
])
async def test_old_network_selections_never_enable_other_networks(db, legacy, remaining):
    db.set_social_downloads_enabled('-41', True)
    with sqlite3.connect(db.path) as conn:
        conn.execute('UPDATE chat_settings SET social_download_networks = ? WHERE chat_id = ?', (legacy, '-41'))
    message = SimpleNamespace(chat=Chat(-41, 'supergroup'), edit_text=AsyncMock())
    for enabled in ('0', '1'):
        assert await telegram_bot._handle_config_callback(db, message, ('social', 'youtube', enabled)) is None
    message.edit_text.assert_not_awaited()
    settings = db.get_chat_settings('-41')
    assert settings.social_download_networks == remaining
    assert settings.selected_social_networks == remaining
    assert not settings.allows_social_download('youtube')
    db.set_social_download_networks('-41', remaining | {'youtube'})
    with sqlite3.connect(db.path) as conn:
        stored, = conn.execute('SELECT social_download_networks FROM chat_settings WHERE chat_id = ?', ('-41',)).fetchone()
    assert stored == ' '.join(sorted(remaining))


def test_all_locales_have_translated_menu_and_error_messages():
    assert list(SOCIAL_NETWORKS.items()) == [
        ('instagram', 'Instagram'), ('tiktok', 'TikTok'), ('facebook', 'Facebook'), ('twitter', 'X (Twitter)'),
    ]
    assert list(SOCIAL_LOCALES) == [option['code'] for option in LANGUAGE_OPTIONS]
    for code, messages in SOCIAL_LOCALES.items():
        assert messages.keys() == {'title', 'prompt', 'all', 'busy', 'limit', 'restricted', 'timeout',
                                    'unavailable', 'network', 'send', 'temporary', 'truncated'}
        assert all(text == t(code, f'social.{key}') and 0 < len(text) < 4096 for key, text in messages.items())
        keyboard = build_social_menu(ChatSettings('42', code, True, True)).inline_keyboard
        assert keyboard[1][0].text == f"✅ {messages['all']}"
        assert [row[0].text for row in keyboard[2:-1]] == [f"✅ {name}" for name in SOCIAL_NETWORKS.values()]
        assert all(1 <= len(button.callback_data.encode('utf-8')) <= 64 for row in keyboard for button in row)
        if code not in {'en', 'es', 'es_ES'}:
            assert all(value not in {SOCIAL_LOCALES['es'][key], SOCIAL_LOCALES['en'][key]}
                       for key, value in messages.items())


@pytest.mark.parametrize('suffixes', [('.jpg',), ('.mp4',), ('.jpg', '.mp4') * 6])
async def test_upload_uses_original_reply_and_topic_and_batches_in_order(tmp_path, suffixes):
    message = make_message(topic=len(suffixes) > 1)
    bot = SimpleNamespace(send_photo=AsyncMock(), send_video=AsyncMock(), send_media_group=AsyncMock())
    message.set_bot(bot)
    files = []
    for number, suffix in enumerate(suffixes):
        file = tmp_path / f'{number}{suffix}'
        file.write_bytes(b'media')
        files.append(file)
    await delivery._send_media(message, [delivery.SocialMedia(f.suffix == '.mp4', f) for f in files], 'Texto original')
    if len(suffixes) == 1:
        send = bot.send_video if suffixes[0] == '.mp4' else bot.send_photo
        assert send.await_count == 1
        params = send.await_args.kwargs
        assert params['message_thread_id'] is None
        assert params['caption'] == 'Texto original'
    else:
        assert [len(call.kwargs['media']) for call in bot.send_media_group.await_args_list] == [10, 2]
        params = bot.send_media_group.await_args.kwargs
        assert params['message_thread_id'] == 7
        assert [type(entry) for entry in params['media']] == [InputMediaPhoto, InputMediaVideo]
        assert all(entry.media.attach_uri.startswith('attach://') for entry in params['media'])
        assert [entry.caption for entry in bot.send_media_group.await_args_list[0].kwargs['media'][:2]] == ['Texto original', '']
        assert all(not entry.caption for entry in params['media'])
    assert params['reply_parameters'].message_id == 1
    assert params['reply_parameters'].allow_sending_without_reply is False


@pytest.mark.parametrize(('failure', 'expected'), [
    (delivery.WorkerError('restricted'), 'restricted'), (TimeoutError(), 'timeout'),
    (BadRequest('private server detail'), 'send'), (OSError(), 'temporary'), (None, 'unavailable'),
])
async def test_enabled_chat_receives_safe_error_and_releases_slot(db, monkeypatch, failure, expected):
    db.set_social_downloads_enabled('-41', True)
    message = make_message(text=URL, entities=(MessageEntity('url', 0, len(URL)),))
    service = delivery.SocialDownloads()
    monkeypatch.setattr(delivery, '_download', AsyncMock(side_effect=failure))
    report = AsyncMock()
    monkeypatch.setattr(service, '_report', report)
    app = SimpleNamespace(running=True, create_task=Mock())
    await service.consider(app, db, message)
    await app.create_task.call_args.args[0]
    report.assert_awaited_once_with(message, 'es', expected)
    assert service._scheduled == 0


async def test_download_runs_only_when_enabled_and_drops_result_after_disable(db, monkeypatch):
    service = delivery.SocialDownloads()
    app = SimpleNamespace(running=True, create_task=Mock())
    message = make_message(text=URL, entities=(MessageEntity('url', 0, len(URL)),))
    await service.consider(app, db, message)
    app.create_task.assert_not_called()
    db.set_social_downloads_enabled('-41', True)
    send = AsyncMock(return_value=[SimpleNamespace(video=None, photo=[SimpleNamespace(file_id='photo-id')])])
    monkeypatch.setattr(delivery, '_send_media', send)

    async def download(_link, directory):
        (directory / '01.jpg').write_bytes(b'photo')

    monkeypatch.setattr(delivery, '_download', download)
    await service.consider(app, db, make_message(chat_type='channel', text=URL))
    await service.consider(app, db, make_message(text='hello'))
    await service.consider(app, db, message)
    task = app.create_task.call_args.args[0]
    await task
    send.assert_awaited_once()
    await service.consider(app, db, message)
    db.set_social_downloads_enabled('-41', False)
    await app.create_task.call_args.args[0]
    assert send.await_count == 1


async def test_social_jobs_wait_for_the_previous_upload_in_arrival_order_while_config_responds(db, monkeypatch):
    service = delivery.SocialDownloads()
    db.set_social_downloads_enabled('-41', True)
    db.set_social_downloads_enabled('-42', True)
    operations = []
    tasks = []
    first_upload = asyncio.Event()
    release_first = asyncio.Event()

    def create_task(coroutine, *, name):
        tasks.append(asyncio.create_task(coroutine, name=name))

    app = SimpleNamespace(running=True, create_task=create_task)

    async def download(link, directory):
        operations.append(('download', link.url))
        (directory / '01.jpg').touch()

    async def send(message, *_):
        operations.append(('send', message.text))
        if len(operations) == 2:
            first_upload.set()
            await release_first.wait()
        return [SimpleNamespace(video=None, photo=[SimpleNamespace(file_id='confirmed')])]

    monkeypatch.setattr(delivery, '_download', download)
    monkeypatch.setattr(delivery, '_send_media', send)
    urls = [URL, 'https://www.tiktok.com/@author/video/12345', 'https://x.com/jack/status/20']
    for chat_id, url in zip((-41, -41, -42), urls, strict=True):
        message = make_message(chat_id=chat_id, text=url, entities=(MessageEntity('url', 0, len(url)),))
        await service.consider(app, db, message)

    try:
        await asyncio.wait_for(first_upload.wait(), timeout=3)
        await asyncio.sleep(0)
        assert operations == [('download', parse_social_link(URL).url), ('send', URL)]
        config_message = SimpleNamespace(chat=Chat(-41, 'supergroup'), reply_text=AsyncMock())
        assert await telegram_bot._send_config_menu(db, config_message)
        config_message.reply_text.assert_awaited_once()
    finally:
        release_first.set()
        await asyncio.gather(*tasks)

    assert operations == [event for url in urls for event in [('download', parse_social_link(url).url), ('send', url)]]
    assert service._scheduled == 0


async def test_full_social_queue_replies_and_waiting_jobs_do_not_start_on_shutdown(db, monkeypatch):
    service = delivery.SocialDownloads()
    app = SimpleNamespace(running=True, create_task=Mock())
    db.set_social_downloads_enabled('-41', True)
    message = make_message(text=URL, entities=(MessageEntity('url', 0, len(URL)),))
    report = AsyncMock()
    extract = AsyncMock()
    monkeypatch.setattr(delivery, '_MAX_WAITING_JOBS', 1)
    monkeypatch.setattr(delivery, '_download', extract)
    monkeypatch.setattr(service, '_report', report)
    for _ in range(3):
        await service.consider(app, db, message)

    assert app.create_task.call_count == 2
    report.assert_awaited_once_with(message, 'es', 'busy')
    app.running = False
    for call in app.create_task.call_args_list:
        await call.args[0]

    extract.assert_not_awaited()
    assert service._scheduled == 0


async def test_error_reply_never_exposes_api_details():
    message = SimpleNamespace(reply_text=AsyncMock(side_effect=BadRequest('secret query')))
    await delivery.SocialDownloads._report(message, 'es', 'send')
    message.reply_text.assert_awaited_once_with(t('es', 'social.send'), do_quote=True)


async def test_disabling_config_during_extraction_suppresses_failure_notice(db, monkeypatch):
    service = delivery.SocialDownloads()
    app = SimpleNamespace(running=True, create_task=Mock())
    message = make_message(text=URL, entities=(MessageEntity('url', 0, len(URL)),))
    db.set_social_downloads_enabled('-41', True)
    report = AsyncMock()
    monkeypatch.setattr(service, '_report', report)
    async def download(_link, _directory):
        db.set_social_downloads_enabled('-41', False)
        raise delivery.WorkerError('restricted')

    monkeypatch.setattr(delivery, '_download', download)
    await service.consider(app, db, message)
    await app.create_task.call_args.args[0]
    report.assert_not_awaited()


@pytest.mark.parametrize('is_bot', [False, True])
async def test_bot_routes_only_new_user_messages_to_downloads(db, monkeypatch, is_bot):
    from telegram import Update, User

    router = AsyncMock()
    service = SimpleNamespace(consider=router)
    state = SimpleNamespace(db=db, bot_user_id='123', social_downloads=service)
    context = SimpleNamespace(application=SimpleNamespace(), bot=Mock())
    monkeypatch.setattr(telegram_bot, '_state', lambda _context: state)
    monkeypatch.setattr(telegram_bot, '_is_galeraza_candidate', lambda *_: False)
    monkeypatch.setattr(telegram_bot, '_maybe_send_triggered_messages', AsyncMock())
    src = Message(1, datetime.now(timezone.utc), Chat(-41, 'supergroup'), from_user=User(1234, 'QA', is_bot), text=URL)
    await telegram_bot._preprocess_message(Update(1, message=src), context)
    await telegram_bot._preprocess_message(Update(2, edited_message=src), context)
    if is_bot:
        router.assert_not_awaited()
    else:
        router.assert_awaited_once_with(context.application, db, src)


@pytest.mark.parametrize('limit', [CAPTION_LIMIT, TEXT_LIMIT])
def test_text_truncation_keeps_unicode_and_puts_notice_at_end(limit):
    original = 'Á🙂' * limit
    expected = '🙂' * (limit // 2)
    assert delivery._fit_text(expected, limit, 'es') == expected
    fitted = delivery._fit_text(original, limit, 'es')
    prefix, _, notice = fitted.rpartition('\n\n… ')
    assert notice == t('es', 'social.truncated') and original.startswith(prefix)
    assert 0 < len(fitted.encode('utf-16-le')) // 2 <= limit


async def test_text_only_post_goes_in_a_plain_reply_and_keeps_line_breaks(tmp_path):
    (tmp_path / POST_TEXT_FILE).write_text('<3\n#SayHello', encoding='utf-8')
    message = SimpleNamespace(reply_text=AsyncMock())
    await delivery._send_post(message, tmp_path, 'en')
    assert message.reply_text.await_args.args == ('<3\n#SayHello',)
    assert message.reply_text.await_args.kwargs['do_quote'] is True
    assert message.reply_text.await_args.kwargs['parse_mode'] is None
    assert message.reply_text.await_args.kwargs['link_preview_options'].is_disabled is True


async def test_bot_api_skips_an_empty_media_batch():
    message = make_message()
    bot = Mock()
    message.set_bot(bot)

    await delivery._send_media(message, [], '')

    assert not bot.mock_calls


@pytest.mark.parametrize('prepared', [False, True])
async def test_bot_api_groups_media_using_only_actual_upload_bytes(tmp_path, prepared):
    message = make_message()
    bot = Mock()
    bot.send_media_group = AsyncMock()
    bot.send_video = AsyncMock()
    message.set_bot(bot)
    photo, first, second = [tmp_path / name for name in ('01.jpg', '02.mp4', '03.mp4')]
    for path, size in ((photo, 1_000_000), (first, 54_000_000 if prepared else 45_000_000), (second, 45_000_000)):
        with path.open('wb') as stream:
            stream.truncate(size)

    await delivery._send_media(message, [
        delivery.SocialMedia(False, photo),
        delivery.SocialMedia(True, 'cached-video' if prepared else first),
        delivery.SocialMedia(True, second),
    ], 'Publicación')

    media = bot.send_media_group.await_args.kwargs['media']
    assert len(media) == (3 if prepared else 2)
    assert [item.caption for item in media] == ['Publicación'] + [''] * (len(media) - 1)
    assert isinstance(media[0], delivery.InputMediaPhoto)
    assert isinstance(media[1], delivery.InputMediaVideo)
    if prepared:
        assert media[1].media == 'cached-video'
        assert isinstance(media[2].media, delivery.InputFile)
        bot.send_video.assert_not_awaited()
    else:
        assert isinstance(media[1].media, delivery.InputFile)
        bot.send_video.assert_awaited_once()
        assert bot.send_video.await_args.kwargs['caption'] == ''
