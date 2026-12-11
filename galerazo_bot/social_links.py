from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from telegram.constants import FileSizeLimit


MAX_ITEMS = 20
ALBUM_SIZE = 10
CAPTION_LIMIT = 1024
TEXT_LIMIT = 4096
POST_TEXT_FILE = 'post.txt'
PHOTO_BYTES = 8_000_000
VIDEO_BYTES = FileSizeLimit.FILESIZE_UPLOAD
POST_BYTES = 80_000_000
HEAVY_VIDEO_BYTES = 2_000_000_000
HEAVY_PHOTO_SOURCE_BYTES = 24_000_000
HEAVY_POST_BYTES = HEAVY_VIDEO_BYTES + 40_000_000
SIZE_LIMIT_EXIT = 6
WORKER_ERRORS = {2: 'unavailable', 3: 'restricted', 4: 'limit', 5: 'network', SIZE_LIMIT_EXIT: 'limit'}

_HOSTS = {
    'instagram': {'instagram.com', 'www.instagram.com'},
    'tiktok': {'tiktok.com', 'www.tiktok.com', 'm.tiktok.com', 'vm.tiktok.com', 'vt.tiktok.com'},
    'facebook': {'facebook.com', 'www.facebook.com', 'm.facebook.com', 'fb.watch', 'fb.com', 'www.fb.com'},
    'youtube': {'youtube.com', 'www.youtube.com', 'm.youtube.com', 'youtu.be'},
    'twitter': {'x.com', 'www.x.com', 'twitter.com', 'www.twitter.com', 'mobile.twitter.com'},
}
SOCIAL_NETWORKS = {
    'instagram': 'Instagram',
    'youtube': 'YouTube',
    'tiktok': 'TikTok',
    'facebook': 'Facebook',
    'twitter': 'X (Twitter)',
}
ALL_SOCIAL_NETWORKS = frozenset(SOCIAL_NETWORKS)
_CANONICAL_HOST = {platform: f'www.{platform}.com' for platform in _HOSTS} | {'twitter': 'x.com'}
_SHORT_ID = r'[\w-]{1,100}'
_VIDEO_ID = r'[A-Za-z0-9_-]{11}'


@dataclass(frozen=True)
class SocialLink:
    platform: str
    kind: str
    url: str

    @property
    def cache_urls(self) -> tuple[str, ...]:
        if self.platform != 'youtube':
            return (self.url,)

        parts = urlsplit(self.url)
        video_id = parts.query.removeprefix('v=') if parts.path == '/watch' else parts.path.rsplit('/', 1)[-1]
        return (
            f'https://www.youtube.com/watch?v={video_id}',
            f'https://youtu.be/{video_id}',
            f'https://www.youtube.com/shorts/{video_id}',
        )


def parse_social_link(value: str) -> SocialLink | None:
    # Keep only the host, resource path and the query keys that identify a post.
    if len(value) > 2048 or not value.isascii() or re.search(r'[\s\\\x00-\x1f\x7f]', value):
        return None
    try:
        parts = urlsplit(value if '://' in value else f'https://{value}')
    except ValueError:
        return None
    host = parts.netloc.lower()
    if parts.scheme not in {'http', 'https'}:
        return None
    path = parts.path.rstrip('/')
    query = parse_qs(parts.query)
    for platform, hosts in _HOSTS.items():
        if host in hosts:
            break
    else:
        return None

    kind = None
    keys = ()
    if platform == 'instagram':
        if re.fullmatch(rf'/p/{_SHORT_ID}', path):
            kind = 'gallery'
        elif re.fullmatch(rf'/(?:reel|reels|tv)/{_SHORT_ID}', path):
            kind = 'video'
        elif re.fullmatch(rf'/share/(?:(?:p|reel|reels)/)?{_SHORT_ID}', path):
            kind = 'redirect'
    elif platform == 'tiktok':
        match = re.fullmatch(r'/@[\w.-]+/(video|photo)/\d+', path)
        if match:
            kind = 'gallery' if match[1] == 'photo' else 'video'
        elif re.fullmatch(rf'/t/{_SHORT_ID}', path) or (
            host in {'vm.tiktok.com', 'vt.tiktok.com'} and re.fullmatch(rf'/{_SHORT_ID}', path)
        ):
            kind = 'redirect'
    elif platform == 'facebook':
        if re.fullmatch(rf'/share/(?:r/|v/|p/)?{_SHORT_ID}', path) or (
            host == 'fb.watch' and re.fullmatch(rf'/{_SHORT_ID}', path)
        ):
            kind = 'redirect'
        elif re.fullmatch(r'/(?:reel/\d+|[\w.]+/videos/\d+)', path):
            kind = 'video'
        elif path == '/watch' and re.fullmatch(r'\d+', query.get('v', [''])[0]):
            kind, keys = 'video', ('v',)
        elif path in {'/photo', '/photo.php'} and re.fullmatch(r'\d+', query.get('fbid', [''])[0]):
            kind, keys = 'gallery', ('fbid',)
        elif path == '/media/set' and re.fullmatch(r'[\w.]+', query.get('set', [''])[0]):
            kind, keys = 'gallery', ('set',)
        elif re.fullmatch(rf'/(?:groups/)?[\w.]+/(?:posts|permalink)/{_SHORT_ID}', path):
            kind = 'gallery'
    elif platform == 'twitter':
        match = re.fullmatch(r'/(\w{1,20}|i/web)/status/(\d{1,20})(?:/(?:photo|video)/[1-4])?', path)
        if match:
            path, kind = f'/{match[1]}/status/{match[2]}', 'gallery'
    elif host == 'youtu.be':
        if re.fullmatch(rf'/{_VIDEO_ID}', path):
            kind = 'video'
    elif re.fullmatch(rf'/shorts/{_VIDEO_ID}', path):
        kind = 'video'
    elif path == '/watch' and re.fullmatch(_VIDEO_ID, query.get('v', [''])[0]):
        kind, keys = 'video', ('v',)

    if kind is None:
        return None
    if kind != 'redirect' and host != 'youtu.be':
        host = _CANONICAL_HOST[platform]
    resource_query = urlencode({key: query[key][0] for key in keys})
    return SocialLink(platform, kind, urlunsplit(('https', host, path, resource_query, '')))
