"""Intelekt Stalker API adapter. Pure Python, usable without Kodi for tests.

Never log requests, auth data, media commands, responses, tokens or final URLs.
Only handles services obtained under the user's own provider subscription.
"""
import hashlib
import json
import re
from ssl import SSLCertVerificationError
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import (HTTPHandler, HTTPSHandler, ProxyHandler,
                            HTTPRedirectHandler, Request, build_opener)

DEFAULT_PORTAL = 'http://ott.intelekt.cv.ua/stalker_portal/server/load.php'
MAG_USER_AGENT = ('Mozilla/5.0 (QtEmbedded; U; Linux; C) '
                  'AppleWebKit/533.3 (KHTML, like Gecko) '
                  'MAG200 stbapp ver: 2 rev: 250 Safari/533.3')
MAC_PATTERN = re.compile(r'^(?:[0-9A-F]{2}:){5}[0-9A-F]{2}$')


class PortalError(Exception):
    """A safe reason to display; never contains raw HTTP response data."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


def stream_url(js):
    """Only return a direct HTTP(S) URL; never dereference single-use tokens."""
    if not isinstance(js, dict):
        raise PortalError('invalid_link')
    raw = js.get('cmd')
    if not isinstance(raw, str):
        raise PortalError('invalid_link')
    raw = raw.strip()
    for prefix in ('ffmpeg ', 'ffrt '):
        if raw.startswith(prefix):
            raw = raw[len(prefix):].strip()
            break
    if any(ord(c) < 32 for c in raw):
        raise PortalError('invalid_link')
    parts = urlsplit(raw)
    if parts.scheme not in ('http', 'https') or not parts.hostname:
        raise PortalError('invalid_link')
    return raw


class IntelektClient:
    def __init__(self, portal, login, password, mac, dev_id, *, opener=None):
        address = (portal or DEFAULT_PORTAL).strip()
        try:
            parts = urlsplit(address)
            port = parts.port
        except ValueError:
            raise PortalError('invalid_portal') from None
        if (parts.scheme not in ('http', 'https') or not parts.hostname
                or parts.username is not None or parts.password is not None
                or parts.query or parts.fragment or port == 0
                or any(ch.isspace() or ord(ch) < 32 for ch in address)
                or not parts.path.endswith('/server/load.php')):
            raise PortalError('invalid_portal')
        self.portal = parts.geturl()
        self.transport = parts.scheme
        self.mac = mac.strip().upper()
        self.dev_id = dev_id.strip().upper()
        if not login or not password or not self.mac or not self.dev_id:
            raise PortalError('missing_credentials')
        if not MAC_PATTERN.fullmatch(self.mac) or not MAC_PATTERN.fullmatch(self.dev_id):
            raise PortalError('invalid_device')
        self.login = login
        self.password = password
        self.device_id = hashlib.sha256(self.mac.encode('ascii')).hexdigest().upper()
        self.bearer = ''
        self.referer = self.portal.rsplit('/server/load.php', 1)[0] + '/c/'
        # No proxies and no redirect to protect credentials and Bearer from forwarding.
        self.opener = opener or build_opener(ProxyHandler({}), HTTPHandler(), HTTPSHandler(), NoRedirect())

    def check_transport(self, allow_http):
        if self.transport == 'http' and not allow_http:
            raise PortalError('http_consent_required')

    def call(self, kind, action, *, post=False, **extra):
        params = {'type': kind, 'action': action, 'JsHttpRequest': '1-xml'}
        params.update(extra)
        body = urlencode(params).encode('utf-8')
        endpoint = self.portal if post else self.portal + '?' + body.decode('ascii')
        headers = {
            'User-Agent': MAG_USER_AGENT,
            'X-User-Agent': 'Model: MAG250; Link: WiFi',
            'Referer': self.referer,
            'Cookie': 'mac={}; stb_lang=en'.format(self.mac),
        }
        if self.bearer:
            headers['Authorization'] = 'Bearer ' + self.bearer
        if post:
            headers['Content-Type'] = 'application/x-www-form-urlencoded'
        request = Request(endpoint, data=body if post else None, headers=headers,
                          method='POST' if post else 'GET')
        try:
            with self.opener.open(request, timeout=15) as response:
                if response.getcode() != 200:
                    raise PortalError('http_failure')
                raw = response.read(2_000_000)
        except HTTPError as exc:
            if 300 <= exc.code < 400:
                raise PortalError('redirect_blocked') from None
            if exc.code == 429:
                raise PortalError('rate_limited') from None
            if 500 <= exc.code < 600:
                raise PortalError('provider_unavailable') from None
            raise PortalError('provider_rejected') from None
        except URLError as exc:
            if isinstance(exc.reason, SSLCertVerificationError):
                raise PortalError('tls_validation_failed') from None
            raise PortalError('connection_failure') from None
        except OSError:
            # URL and exception details can contain tokens or account data.
            raise PortalError('connection_failure') from None
        try:
            payload = json.loads(raw.decode('utf-8'))
            if not isinstance(payload, dict) or 'js' not in payload:
                raise ValueError('invalid envelope')
            result = payload['js']
        except (ValueError, UnicodeError):
            raise PortalError('invalid_response') from None
        if result is None:
            raise PortalError('empty_response')
        if isinstance(result, dict):
            message = str(result.get('msg') or '').lower()
            if any(term in message for term in ('invalid mac', 'not valid mac', 'invalid dev_id')):
                raise PortalError('device_rejected')
            if 'wrong password' in message:
                raise PortalError('auth_failed')
            if result.get('status') == 1:
                raise PortalError('provider_rejected')
        return result

    def authenticate(self):
        handshake = self.call('stb', 'handshake', token='')
        if not isinstance(handshake, dict) or not handshake.get('token'):
            raise PortalError('handshake_failed')
        self.bearer = handshake['token']
        auth = self.call('stb', 'do_auth', post=True, login=self.login,
                         password=self.password, dev_id=self.dev_id,
                         device_id=self.device_id, device_id2=self.device_id)
        if auth is not True and not (isinstance(auth, dict) and auth.get('status') == 0):
            raise PortalError('auth_failed')
        # Intelekt's get_profile currently returns 'Not valid MAC' despite
        # successful catalog & real channel playback, so do not call it.

    def genres(self):
        result = self.call('itv', 'get_genres')
        if not isinstance(result, list):
            raise PortalError('invalid_catalog')
        return [item for item in result if isinstance(item, dict)]

    def channels(self):
        result = self.call('itv', 'get_all_channels')
        if not isinstance(result, dict) or not isinstance(result.get('data'), list):
            raise PortalError('invalid_catalog')
        return [row for row in result['data'] if isinstance(row, dict)]

    def play_url(self, channel):
        cmd = channel.get('cmd')
        if not isinstance(cmd, str) or not cmd:
            raise PortalError('missing_channel_command')
        reply = self.call('itv', 'create_link', cmd=cmd, series='',
                          forced_storage='undefined', disable_ad='0', download='0')
        return stream_url(reply)

    def guide_days(self):
        # The provider's own day list covers past and future dates. This path
        # deliberately does not call get_profile.
        return self.call('epg', 'get_week')

    def guide_page(self, channel_id, day, page):
        return self.call('epg', 'get_simple_data_table', ch_id=channel_id,
                         date=day, p=page)

    def archive_url(self, command):
        reply = self.call('tv_archive', 'create_link', cmd=command, series='',
                          forced_storage='undefined', disable_ad='0', download='0')
        return stream_url(reply)
