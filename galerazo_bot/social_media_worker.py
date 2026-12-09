"""Resolve and download one public post in an isolated, time-bounded process."""
from __future__ import annotations

import ipaddress
import logging
import socket
import sys
from dataclasses import dataclass
from functools import partial
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

import requests
from gallery_dl import config, exception, extractor, output
from gallery_dl.extractor.message import Message
from PIL import Image, ImageOps
from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError

from .social_links import (
    HEAVY_PHOTO_SOURCE_BYTES, HEAVY_POST_BYTES, HEAVY_VIDEO_BYTES, MAX_ITEMS, PHOTO_BYTES,
    POST_BYTES, POST_TEXT_FILE, SIZE_LIMIT_EXIT, TEXT_LIMIT, VIDEO_BYTES, SocialLink, parse_social_link,
)


_DESTINATIONS = {
    'instagram': ('instagram.com', 'cdninstagram.com', 'fbcdn.net'),
    'tiktok': ('tiktok.com', 'tiktokcdn.com', 'tiktokcdn-us.com', 'tiktokv.com', 'byteoversea.com', 'ibyteimg.com'),
    'facebook': ('facebook.com', 'fb.watch', 'fb.com', 'fbcdn.net', 'fbsbx.com'),
    'youtube': ('youtube.com', 'youtu.be', 'youtube-nocookie.com', 'googlevideo.com', 'ytimg.com', 'youtubei.googleapis.com'),
    'twitter': ('x.com', 'twitter.com', 'twimg.com'),
}
_VIDEO_EXTRACTORS = {
    'instagram': ['Instagram'],
    'tiktok': ['TikTok'],
    'facebook': ['facebook', 'facebook:reel'],
    'youtube': ['youtube'],
}
_IMAGE_EXTENSIONS = {'jpg', 'jpeg', 'png', 'webp', 'avif'}
_TEXT_FIELDS = {'instagram': ('description',), 'tiktok': ('desc',), 'facebook': ('caption', 'post_text', 'title'),
                'twitter': ('content',)}
_TIMEOUT = 12


class DownloadFailure(Exception):
    def __init__(self, code: int):
        self.code = code


@dataclass(frozen=True)
class ExtractedPost:
    text: str
    media: tuple[tuple[str, bool, dict], ...]


class _EmbeddedPostText(HTMLParser):
    """Keep just the first paragraph containing the post in X's oEmbed markup."""

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.reading = False
        self.finished = False

    def handle_starttag(self, tag, attrs):
        if tag == 'p' and not self.finished:
            self.reading = True
        if tag == 'br' and self.reading:
            self.parts.append('\n')

    def handle_endtag(self, tag):
        if tag == 'p' and self.reading:
            self.reading = False
            self.finished = True

    def handle_data(self, data):
        if self.reading:
            self.parts.append(data)


def _public_dns(resolve, platform: str, host: str, port: int, *args, **kwargs):
    # Resolve once and return only approved public addresses to the transport.
    normalized = host.lower().rstrip('.') if isinstance(host, str) else ''
    if port != 443 or not any(normalized == domain or normalized.endswith('.' + domain)
                              for domain in _DESTINATIONS[platform]):
        raise socket.gaierror('Blocked download destination')
    addresses = []
    for entry in resolve(host, port, *args, **kwargs):
        address = ipaddress.ip_address(entry[4][0])
        if address.is_global and not address.is_multicast:
            addresses.append(entry)
    if not addresses:
        raise socket.gaierror('No public download address')
    return addresses


def _resolve_short(session: requests.Session, link: SocialLink) -> SocialLink:
    with session.get(link.url, stream=True, timeout=_TIMEOUT) as response:
        response.raise_for_status()
        resolved = parse_social_link(response.url)
        if resolved and resolved.platform == link.platform and resolved.kind != 'redirect':
            return resolved
        if urlsplit(response.url).path.startswith(('/login', '/accounts/login', '/checkpoint')):
            raise DownloadFailure(3)
    raise DownloadFailure(2)


def _extract_gallery(link: SocialLink) -> ExtractedPost:
    config.set((), 'timeout', _TIMEOUT)
    config.set((), 'retries', 0)
    config.set(('extractor', 'facebook'), 'author-followups', False)
    config.set(('extractor', 'twitter'), 'text-tweets', True)
    config.set(('extractor', 'twitter'), 'articles', False)
    gallery = extractor.find(link.url)
    if gallery is None:
        raise DownloadFailure(2)
    caption = ''
    entries = []
    for kind, url, metadata in gallery:
        if not caption:
            caption = next((metadata.get(field) for field in _TEXT_FIELDS[link.platform] if metadata.get(field)), '')
        if kind != Message.Url:
            continue
        extension = metadata.get('extension') or Path(urlsplit(url).path).suffix.lstrip('.')
        if extension in _IMAGE_EXTENSIONS or extension == 'mp4':
            if len(entries) == MAX_ITEMS:
                raise DownloadFailure(4)
            entries.append((url, extension == 'mp4', {}))
    return ExtractedPost(caption, tuple(entries))


def _extract_twitter(link: SocialLink, session: requests.Session) -> ExtractedPost:
    try:
        post = _extract_gallery(link)
    except exception.GalleryDLException:
        post = ExtractedPost('', ())
    if post.text:
        return post

    response = session.get('https://publish.x.com/oembed', params={'url': link.url, 'omit_script': 'true',
                                                                   'hide_thread': 'true'}, timeout=_TIMEOUT)
    if post.media and not response.ok:
        return post
    response.raise_for_status()
    parser = _EmbeddedPostText()
    parser.feed(response.json().get('html', ''))
    parser.close()
    return ExtractedPost(''.join(parser.parts), post.media)


def _extract_video(link: SocialLink) -> ExtractedPost:
    # Progressive MP4 uses one HTTPS transfer and needs no transcoding or merging.
    with YoutubeDL({
        'allowed_extractors': _VIDEO_EXTRACTORS[link.platform],
        'noplaylist': True,
        'playlistend': 1,
        'format': 'best[protocol=https][ext=mp4][vcodec^=avc1]/best[protocol=https][ext=mp4]',
        'quiet': True,
        'no_warnings': True,
        'cachedir': False,
        'socket_timeout': _TIMEOUT,
        'retries': 0,
        'extractor_retries': 0,
        'js_runtimes': {'node': {}},
        'remote_components': set(),
        'proxy': '',
    }) as downloader:
        result = downloader.extract_info(link.url, download=False)
    if result.get('is_live') or not result.get('url') or result.get('has_drm'):
        raise DownloadFailure(2)
    return ExtractedPost(result.get('description') or '', ((result['url'], True, dict(result.get('http_headers', {}))),))


def _copy_media(session, url: str, headers: dict, file: Path, limit: int) -> int:
    if urlsplit(url).scheme != 'https':
        raise DownloadFailure(2)
    size = 0
    with session.get(url, headers=headers, stream=True, timeout=_TIMEOUT) as response:
        response.raise_for_status()
        length = response.headers.get('Content-Length', '')
        if length.isdecimal() and int(length) > limit:
            raise DownloadFailure(SIZE_LIMIT_EXIT)
        with file.open('wb') as output:
            for chunk in response.iter_content(chunk_size=64 * 1024):
                size += len(chunk)
                if size > limit:
                    raise DownloadFailure(SIZE_LIMIT_EXIT)
                output.write(chunk)
    if size == 0:
        raise DownloadFailure(2)
    return size


def _prepare_photo(source: Path, target: Path) -> int:
    with Image.open(source, formats=('JPEG', 'PNG', 'WEBP', 'AVIF')) as image:
        if image.width * image.height > 20_000_000 or max(image.size) > min(image.size) * 20:
            raise DownloadFailure(4)
        photo = ImageOps.exif_transpose(image).convert('RGB')
        photo.thumbnail((2560, 2560))
        photo.save(target, format='JPEG', quality=90)
    return target.stat().st_size


def download(link: SocialLink, directory: Path, session: requests.Session, heavy: bool = False) -> None:
    if link.kind == 'redirect':
        link = _resolve_short(session, link)
    if link.platform == 'twitter':
        post = _extract_twitter(link, session)
    else:
        post = _extract_gallery(link) if link.kind == 'gallery' else _extract_video(link)
    caption = post.text.strip()
    if not post.media and not caption:
        raise DownloadFailure(2)
    budget = HEAVY_POST_BYTES if heavy else POST_BYTES
    video_limit = HEAVY_VIDEO_BYTES if heavy else VIDEO_BYTES
    photo_source_limit = HEAVY_PHOTO_SOURCE_BYTES if heavy else PHOTO_BYTES
    for count, (url, video, headers) in enumerate(post.media, 1):
        pending = directory / 'pending'
        limit = video_limit if video else photo_source_limit
        size = _copy_media(session, url, headers, pending, min(budget, limit))
        if video:
            with pending.open('rb') as downloaded:
                if downloaded.read(8)[4:8] != b'ftyp':
                    raise DownloadFailure(2)
            pending.rename(directory / f'{count:02d}.mp4')
        else:
            normalized_size = _prepare_photo(pending, directory / f'{count:02d}.jpg')
            pending.unlink()
            if normalized_size > PHOTO_BYTES:
                raise DownloadFailure(4)
            size = max(size, normalized_size)
            if size > budget:
                raise DownloadFailure(SIZE_LIMIT_EXIT)
        budget -= size
    if caption:
        (directory / POST_TEXT_FILE).write_text(caption[:TEXT_LIMIT + 1], encoding='utf-8')


def _extraction_error(error: Exception) -> int:
    # Upstream diagnostics can contain URLs, temporary tokens or paths.
    detail = str(error).lower()
    if any(phrase in detail for phrase in ('sign in', 'login', 'log in', 'private', '429', '403',
                                          'age restrict', 'region lock', 'geo restrict', 'rate limit')):
        return 3
    if any(phrase in detail for phrase in ('timed out', 'connection', 'certificate', 'resolve host')):
        return 5
    return 2


def main(url: str, directory: Path, heavy: bool = False) -> int:
    link = parse_social_link(url)
    if link is None:
        return 2
    original = socket.getaddrinfo
    socket.getaddrinfo = partial(_public_dns, original, link.platform)
    try:
        with requests.Session() as session:
            session.trust_env = False
            download(link, directory, session, heavy)
    except DownloadFailure as error:
        return error.code
    except (exception.GalleryDLException, DownloadError, requests.RequestException) as error:
        return _extraction_error(error)
    except (Image.DecompressionBombError, Image.UnidentifiedImageError):
        return 2
    finally:
        socket.getaddrinfo = original
    return 0


if __name__ == '__main__':
    config.set(('cache',), 'file', ':memory:')
    output.initialize_logging(logging.CRITICAL)
    sys.exit(main(sys.argv[1], Path(sys.argv[2]), sys.argv[3:] == ['--heavy']))
