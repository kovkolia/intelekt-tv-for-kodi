import importlib.util
import io
import json
import sys
import unittest
from pathlib import Path
from ssl import SSLCertVerificationError
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from unittest import mock

LIB = Path(__file__).resolve().parent.parent / 'plugin.video.intelekttv' / 'resources' / 'lib' / 'intelekt_client.py'
spec = importlib.util.spec_from_file_location('intelekt_intelekt_client', LIB)
clientmod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(clientmod)

CFG = dict(portal=clientmod.DEFAULT_PORTAL, login='demo-user', password='demo-secret',
           mac='AA:BB:CC:DD:EE:FF', dev_id='11:22:33:44:55:66')


class FakeResponse:
    def __init__(self, value):
        self.value = value

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def getcode(self):
        return 200

    def read(self, maximum):
        return json.dumps({'js': self.value}).encode('utf-8')


class FakeOpener:
    def __init__(self, link=None, auth=True):
        self.requests = []
        self.auth = auth
        self.link = link or {'cmd': 'ffmpeg https://stream.invalid/live?play_token=SECRET'}

    def open(self, request, timeout=15):
        self.requests.append(request)
        query = request.data.decode('utf-8') if request.data is not None else urlsplit(request.full_url).query
        action = parse_qs(query)['action'][0]
        replies = {
            'handshake': {'token': 'private-token'},
            'do_auth': self.auth,
            'get_genres': [{'id': '5', 'title': 'News'}],
            'get_all_channels': {'data': [{'id': '506', 'name': 'Noviy', 'cmd': 'ffmpeg http://example.invalid/ch/506', 'tv_genre_id': '5'}]},
            'get_week': [{'f_mysql': '2026-11-26'}],
            'get_simple_data_table': {'data': [{'id': '12345', 'ch_id': '506',
                                               'mark_archive': 1}], 'total_items': 1,
                                      'max_page_items': 10},
            'create_link': self.link,
        }
        if action not in replies:
            raise AssertionError('Unexpected action: ' + action)
        return FakeResponse(replies[action])


class ProtocolTest(unittest.TestCase):
    def test_handshake_post_auth_and_catalog(self):
        fake = FakeOpener()
        client = clientmod.IntelektClient(**CFG, opener=fake)
        client.authenticate()
        self.assertEqual(len(client.genres()), 1)
        channels = client.channels()
        self.assertEqual(len(channels), 1)
        self.assertEqual(client.play_url(channels[0]), 'https://stream.invalid/live?play_token=SECRET')
        self.assertEqual(len(fake.requests), 5)
        actions = []
        for r in fake.requests:
            params = parse_qs(r.data.decode('utf-8') if r.data is not None else urlsplit(r.full_url).query)
            actions.append(params['action'][0])
            self.assertIn('mac=AA:BB:CC:DD:EE:FF', r.get_header('Cookie'))
            self.assertNotIn('timezone', r.get_header('Cookie'))
        self.assertEqual(actions, ['handshake', 'do_auth', 'get_genres', 'get_all_channels', 'create_link'])
        auth = fake.requests[1]
        self.assertEqual(auth.get_method(), 'POST')
        self.assertNotIn('demo-secret', auth.full_url)
        self.assertIn('password=demo-secret', auth.data.decode())
        self.assertIn('dev_id=11%3A22%3A33%3A44%3A55%3A66', auth.data.decode())
        self.assertEqual(fake.requests[2].get_header('Authorization'), 'Bearer private-token')
        self.assertEqual(fake.requests[-1].get_method(), 'GET')
        self.assertNotIn('get_profile', actions)

    def test_reject_wrong_auth(self):
        for reply in (False, {}, {'status': 2}):
            client = clientmod.IntelektClient(**CFG, opener=FakeOpener(auth=reply))
            with self.assertRaises(clientmod.PortalError) as ctx:
                client.authenticate()
            self.assertEqual(str(ctx.exception), 'auth_failed')

    def test_no_mac_guessing(self):
        cfg = dict(CFG, mac='AA:BB:CC:DD:EE:FF', dev_id='AA:BB:CC:DD:EE:FF')
        obj = clientmod.IntelektClient(**cfg, opener=FakeOpener())
        obj.authenticate()
        self.assertEqual(obj.mac, cfg['mac'])

    def test_guide_archive_protocol_never_calls_profile(self):
        fake = FakeOpener(link={'cmd': 'ffmpeg https://stream.invalid/archive?token=SECRET'})
        client = clientmod.IntelektClient(**CFG, opener=fake)
        client.authenticate()
        self.assertEqual(client.guide_days()[0]['f_mysql'], '2026-11-26')
        self.assertEqual(client.guide_page('506', '2026-11-26', 1)['data'][0]['id'], '12345')
        self.assertEqual(client.archive_url('auto /media/12345.mpg'),
                         'https://stream.invalid/archive?token=SECRET')
        params = [parse_qs(r.data.decode() if r.data is not None else urlsplit(r.full_url).query)
                  for r in fake.requests]
        self.assertEqual([p['action'][0] for p in params],
                         ['handshake', 'do_auth', 'get_week', 'get_simple_data_table',
                          'create_link'])
        self.assertEqual(params[-1]['type'], ['tv_archive'])
        self.assertEqual(params[-1]['cmd'], ['auto /media/12345.mpg'])
        self.assertNotIn('get_profile', [p['action'][0] for p in params])

    def test_reject_malformed_ids(self):
        for id_ in ('AA:BB:CC', 'x\r\nheader: inject', 'test'):
            with self.assertRaises(clientmod.PortalError):
                clientmod.IntelektClient(**dict(CFG, mac=id_))

    def test_stream_url_validity_and_no_probing(self):
        self.assertEqual(clientmod.stream_url({'cmd': 'ffrt http://example.invalid/live?token=x'}),
                         'http://example.invalid/live?token=x')
        for raw in ('file:///etc/passwd', 'https://example.invalid/\nX-Injection: test', 'nonsense'):
            with self.assertRaises(clientmod.PortalError):
                clientmod.stream_url({'cmd': raw})
        for js in (None, True, {}, {'status': 1, 'msg': 'Not valid MAC'}):
            with self.assertRaises(clientmod.PortalError):
                clientmod.stream_url(js)

    def test_http_consent_validates_parsed_transport(self):
        for scheme in ('http', 'HtTp', 'https'):
            fake = FakeOpener()
            portal = f'{scheme}://example.invalid/stalker_portal/server/load.php'
            client = clientmod.IntelektClient(**dict(CFG, portal=portal), opener=fake)
            if scheme == 'https':
                client.check_transport(False)
            else:
                with self.assertRaisesRegex(clientmod.PortalError, '^http_consent_required$'):
                    client.check_transport(False)
                client.check_transport(True)
            self.assertEqual(fake.requests, [])

    def test_auth_rejection_uses_safe_reason(self):
        for detail, expected in [('Not valid MAC: PRIVATE', 'device_rejected'),
                                 ('wrong password: PRIVATE', 'auth_failed')]:
            fake = FakeOpener(auth={'status': 1, 'msg': detail})
            client = clientmod.IntelektClient(**CFG, opener=fake)
            with self.assertRaisesRegex(clientmod.PortalError, f'^{expected}$'):
                client.authenticate()

    def test_http_and_tls_failures_do_not_leak_raw_diagnostics(self):
        for code, reason in ((302, 'redirect_blocked'), (429, 'rate_limited'),
                             (503, 'provider_unavailable')):
            error = HTTPError('https://example.invalid/?token=PRIVATE', code, 'PRIVATE', {}, None)
            client = clientmod.IntelektClient(**CFG, opener=mock.Mock(open=mock.Mock(side_effect=error)))
            with self.assertRaisesRegex(clientmod.PortalError, f'^{reason}$'):
                client.authenticate()
        error = URLError(SSLCertVerificationError('PRIVATE'))
        client = clientmod.IntelektClient(**CFG, opener=mock.Mock(open=mock.Mock(side_effect=error)))
        with self.assertRaisesRegex(clientmod.PortalError, '^tls_validation_failed$'):
            client.authenticate()

    def test_bad_portal_rejected(self):
        for p in ('file:///etc/passwd', 'http://x.invalid/foo', 'http://secret:pass@x.invalid/server/load.php',
                  'https://x.invalid/server/load.php?x=1', 'https://x.invalid:not-a-port/server/load.php'):
            with self.assertRaises(clientmod.PortalError):
                clientmod.IntelektClient(**dict(CFG, portal=p))


if __name__ == '__main__':
    unittest.main()
