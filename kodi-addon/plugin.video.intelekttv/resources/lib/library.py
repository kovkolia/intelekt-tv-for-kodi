"""Small, account-scoped Kodi library. Never stores auth or playback commands."""
import hashlib
import json
import os
import re
import tempfile
import time
from urllib.parse import urlsplit, urlunsplit

MAX_CHANNELS = 2000
MAX_GENRES = 100
MAX_FILE = 1_000_000
ID_RE = re.compile(r'^[A-Za-z0-9_-]{1,64}$')
LOGO_FILE_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,99}\.(?:gif|png|jpe?g)$', re.I)


def account_scope(portal, login, mac, dev_id):
    parts = (portal.strip().lower(), login.strip(), mac.strip().upper(), dev_id.strip().upper())
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode('utf-8')).hexdigest()


def channel_id(value):
    value = str(value or '')
    return value if ID_RE.fullmatch(value) else ''


def logo_url(value, portal=''):
    if not isinstance(value, str) or len(value) > 500 or any(
            ord(c) < 32 or ord(c) == 127 or c in '"<>\\' for c in value):
        return ''
    if LOGO_FILE_RE.fullmatch(value):
        try:
            base = urlsplit(portal)
        except ValueError:
            return ''
        if (base.scheme not in ('http', 'https') or not base.hostname or
                base.username or base.password or base.query or base.fragment or
                not base.path.endswith('/server/load.php')):
            return ''
        path = base.path.removesuffix('/server/load.php') + '/misc/logos/320/' + value
        return urlunsplit((base.scheme, base.netloc, path, '', ''))
    try:
        parts = urlsplit(value)
        hostname = parts.hostname
    except ValueError:
        return ''
    # Do not persist or send bearer-like query strings in Kodi image requests.
    if (parts.scheme not in ('http', 'https') or not hostname or
            parts.username or parts.password or parts.query or parts.fragment):
        return ''
    return value


def _label(value):
    return ' '.join(''.join(c if c.isprintable() else ' ' for c in str(value or '')).split())[:110]


def channel_metadata(rows, portal=''):
    result = []
    for row in rows[:MAX_CHANNELS]:
        cid = channel_id(row.get('id'))
        if not cid:
            continue
        number = str(row.get('number') or row.get('num') or '').strip()
        logo = logo_url(row.get('logo') or row.get('screenshot_uri') or row.get('icon'), portal)
        result.append({'id': cid, 'name': _label(row.get('name')),
                       'tv_genre_id': channel_id(row.get('tv_genre_id')),
                       'number': number[:12] if number.isdigit() else '',
                       'logo': logo})
    return result


def genre_metadata(rows):
    return [{'id': channel_id(row.get('id')), 'title': _label(row.get('title'))}
            for row in rows[:MAX_GENRES] if channel_id(row.get('id'))]


def sorted_channels(rows, mode):
    if mode == 'name':
        return sorted(rows, key=lambda row: (row['name'].casefold(), row['id']))
    if mode == 'number':
        return sorted(rows, key=lambda row: (int(row['number']) if row['number'] else 10**9,
                                             row['name'].casefold(), row['id']))
    return rows


def _read(path):
    try:
        if os.stat(path).st_size > MAX_FILE:
            return None
        with open(path, 'r', encoding='utf-8') as stream:
            return json.load(stream)
    except (OSError, ValueError, UnicodeError):
        return None


def _write(path, data):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.intelekt-', dir=os.path.dirname(path))
    try:
        os.chmod(temporary, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(data, stream, ensure_ascii=False, separators=(',', ':'))
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class Library:
    def __init__(self, profile, scope, portal=''):
        self.profile = profile
        self.scope = scope
        self.portal = portal
        self.cache_path = os.path.join(profile, 'catalog.json')
        self.favorites_path = os.path.join(profile, 'favorites.json')

    def catalog(self):
        data = _read(self.cache_path)
        if not isinstance(data, dict) or data.get('scope') != self.scope:
            return None
        rows, genres = data.get('channels'), data.get('genres')
        if not isinstance(rows, list) or not isinstance(genres, list):
            return None
        # Reapply the allowlist to untrusted/corrupted local JSON.
        return {'channels': channel_metadata([r for r in rows if isinstance(r, dict)], self.portal),
                'genres': genre_metadata([r for r in genres if isinstance(r, dict)]),
                'updated': data.get('updated') if isinstance(data.get('updated'), (int, float)) else 0}

    def save_catalog(self, channels, genres):
        data = {'scope': self.scope, 'updated': time.time(),
                'channels': channel_metadata(channels, self.portal), 'genres': genre_metadata(genres)}
        _write(self.cache_path, data)
        return data

    def favorites(self):
        data = _read(self.favorites_path)
        if not isinstance(data, dict) or data.get('scope') != self.scope:
            return []
        ids = data.get('ids')
        return list(dict.fromkeys(channel_id(cid) for cid in ids if channel_id(cid)))[:MAX_CHANNELS] if isinstance(ids, list) else []

    def toggle_favorite(self, cid):
        cid = channel_id(cid)
        if not cid:
            return False
        ids = self.favorites()
        if cid in ids:
            ids.remove(cid)
            added = False
        else:
            ids.append(cid)
            added = True
        _write(self.favorites_path, {'scope': self.scope, 'ids': ids})
        return added
