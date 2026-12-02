import importlib.util
import sys
import types
import unittest
import tempfile
import time
from pathlib import Path
from unittest import mock
from test_intelekt_client import FakeOpener

ROOT = Path(__file__).resolve().parent.parent / 'plugin.video.intelekttv'


def load_plugin():
    addon_settings = {'portal': 'http://ott.intelekt.cv.ua/stalker_portal/server/load.php',
                      'login': 'demo', 'password': 'demo',
                      'mac': 'AA:BB:CC:DD:EE:FF', 'dev_id': '11:22:33:44:55:66',
                      'allow_http': 'true'}
    calls = []
    addon = types.SimpleNamespace(getLocalizedString=lambda n: '',
                                  getAddonInfo=lambda key: '0.4.0' if key == 'version' else '/tmp/intelekt-test',
                                  getSetting=lambda key: addon_settings.get(key, ''),
                                  openSettings=lambda: calls.append(('settings',)))
    xbmcgui = types.SimpleNamespace()

    class ListItem:
        def __init__(self, label='', path=''):
            self.label, self.path, self.props, self.context = label, path, {}, []
            self.tag = types.SimpleNamespace()
            self.tag.setTitle = lambda title: setattr(self.tag, 'title', title)
            self.tag.setTvShowTitle = lambda title: setattr(self.tag, 'tvshowtitle', title)
            self.tag.setUniqueID = lambda uid, kind: setattr(self.tag, 'uniqueid', (kind, uid))
        def setArt(self, value): self.art = value
        def setProperty(self, key, value): self.props[key] = value
        def setContentLookup(self, enabled): pass
        def setMimeType(self, value): self.mime = value
        def addContextMenuItems(self, items): self.context.extend(items)
        def getVideoInfoTag(self): return self.tag

    xbmcgui.ListItem = ListItem
    xbmcgui.NOTIFICATION_ERROR = 0
    xbmcgui.NOTIFICATION_INFO = 1
    xbmcgui.Dialog = lambda: types.SimpleNamespace(
        notification=lambda *a: calls.append(('error', a)),
        textviewer=lambda *a: calls.append(('report', a)))
    xbmcplugin = types.SimpleNamespace(
        addDirectoryItem=lambda h, u, li, isFolder=False: calls.append(('add', u, li, isFolder)),
        endOfDirectory=lambda h, succeeded=True: calls.append(('end', succeeded)),
        setResolvedUrl=lambda h, success, li: calls.append(('resolved', success, li)),
        addSortMethod=lambda *args: None, setContent=lambda *args: None,
        SORT_METHOD_UNSORTED=0)
    modules = {'xbmc': types.SimpleNamespace(executebuiltin=lambda s: calls.append(('builtin', s)),
               getInfoLabel=lambda key: '21.3 (21.3.0) Git:local-build',
               getCondVisibility=lambda condition: addon_settings.get('ffmpegdirect_available') == 'true'),
               'xbmcaddon': types.SimpleNamespace(Addon=lambda: addon),
               'xbmcgui': xbmcgui, 'xbmcplugin': xbmcplugin,
               'xbmcvfs': types.SimpleNamespace(translatePath=lambda s: s)}
    with mock.patch.dict(sys.modules, modules):
        spec = importlib.util.spec_from_file_location('intelekt_default_test', ROOT / 'default.py')
        plugin = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(plugin)
    return plugin, calls, addon_settings


class NavigationTest(unittest.TestCase):
    def test_root_and_settings_without_network(self):
        plugin, calls, settings = load_plugin()
        plugin.main(['plugin://plugin.video.intelekttv/', '7', '?action=root'])
        self.assertEqual(len([x for x in calls if x[0] == 'add']), 6)
        self.assertIn('action=channels', calls[0][1])
        self.assertIn('action=genres', calls[1][1])
        self.assertIn('action=favorites', calls[2][1])
        self.assertIn('action=settings', calls[4][1])
        self.assertIn('action=check_connection', calls[5][1])

    def test_connection_report_uses_catalog_without_opening_a_stream(self):
        plugin, calls, _ = load_plugin()
        opener = FakeOpener()
        client_type = plugin.IntelektClient
        with mock.patch.object(plugin, 'IntelektClient',
                               side_effect=lambda *a: client_type(*a, opener=opener)):
            plugin.main(['plugin://plugin.video.intelekttv/', '7', '?action=check_connection'])
        report = next(args[1] for action, args in calls if action == 'report')
        self.assertIn('status=ok', report)
        self.assertIn('phase=catalog', report)
        self.assertIn('transport=http', report)
        self.assertEqual(len(opener.requests), 3)
        self.assertIn('action=handshake', opener.requests[0].full_url)
        self.assertIn(b'action=do_auth', opener.requests[1].data)
        self.assertIn('action=get_all_channels', opener.requests[2].full_url)
        for private in ('demo', 'ott.intelekt', 'AA:BB', 'Noviy', 'private-token', 'local-build'):
            self.assertNotIn(private, report)

    def test_connection_report_discards_unknown_error_details(self):
        plugin, calls, _ = load_plugin()
        client = types.SimpleNamespace(transport='https', authenticate=mock.Mock(
            side_effect=plugin.PortalError('private-url?token=secret')))
        with mock.patch.object(plugin, 'settings_client', return_value=client):
            plugin.check_connection(7)
        report = calls[0][1][1]
        self.assertIn('phase=auth', report)
        self.assertIn('status=unexpected_error', report)
        self.assertNotIn('token', report)
        self.assertNotIn('secret', report)

    def test_channels_only_expose_id_and_not_cmd(self):
        plugin, calls, settings = load_plugin()

        rows = [{'id': '506', 'name': 'Новий канал', 'logo': '', 'tv_genre_id': '5'}]
        library = types.SimpleNamespace(favorites=lambda: [])
        with mock.patch.object(plugin, 'load_catalog', return_value={'channels': rows}), \
             mock.patch.object(plugin, 'configured_library', return_value=library):
            plugin.render_channels(7, 'plugin://plugin.video.intelekttv/', '*')
        listed = [x for x in calls if x[0] == 'add']
        self.assertEqual(len(listed), 1)
        self.assertIn('channel_id=506', listed[0][1])
        self.assertNotIn('SECRET', listed[0][1])
        self.assertTrue(listed[0][2].props['IsPlayable'] == 'true')
        self.assertIn('favorite_toggle', listed[0][2].context[0][1])
        self.assertIn('action=guide', listed[0][2].context[1][1])
        self.assertIn('channel_id=506', listed[0][2].context[1][1])

    def test_favorites_filter_and_logo(self):
        plugin, calls, settings = load_plugin()
        rows = [{'id': '506', 'name': 'One', 'logo': 'https://example.org/one.png', 'tv_genre_id': '5'},
                {'id': '507', 'name': 'Two', 'logo': '', 'tv_genre_id': '5'}]
        with mock.patch.object(plugin, 'load_catalog', return_value={'channels': rows}), \
             mock.patch.object(plugin, 'configured_library', return_value=types.SimpleNamespace(favorites=lambda: ['506'])):
            plugin.render_channels(7, 'plugin://plugin.video.intelekttv/', '*', favorites=True)
        listed = [x for x in calls if x[0] == 'add']
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0][2].art['thumb'], 'https://example.org/one.png')

    def test_cache_avoids_network_until_expired_and_falls_back_offline(self):
        plugin, calls, settings = load_plugin()
        with tempfile.TemporaryDirectory() as folder:
            library = plugin.Library(folder, 'demo-scope')
            library.save_catalog([{'id': 506, 'name': 'One', 'tv_genre_id': 5}],
                                 [{'id': 5, 'title': 'News'}])
            with mock.patch.object(plugin, 'configured_library', return_value=library), \
                 mock.patch.object(plugin, 'authorized_client') as network:
                self.assertEqual(plugin.load_catalog()['channels'][0]['id'], '506')
                network.assert_not_called()
                network.side_effect = plugin.PortalError('connection_failure')
                self.assertEqual(plugin.load_catalog(force=True)['channels'][0]['id'], '506')
                self.assertEqual(network.call_count, 1)

    def test_toggle_favorite_refreshes_container_without_network(self):
        plugin, calls, settings = load_plugin()
        with tempfile.TemporaryDirectory() as folder:
            library = plugin.Library(folder, 'demo-scope')
            with mock.patch.object(plugin, 'configured_library', return_value=library), \
                 mock.patch.object(plugin, 'authorized_client') as network:
                plugin.toggle_favorite('506')
                self.assertEqual(library.favorites(), ['506'])
                self.assertIn(('builtin', 'Container.Refresh'), calls)
                network.assert_not_called()

    def test_dynamic_play_resolves_fresh_url(self):
        plugin, calls, settings = load_plugin()
        class FakeClient:
            def channels(self):
                return [{'id': '506', 'name': 'Новий канал', 'logo': 'https://example.org/logo.png',
                         'cmd': 'ffmpeg fake'}]
            def play_url(self, row):
                return 'https://stream.invalid/live?play_token=SECRET'
        with mock.patch.object(plugin, 'authorized_client', return_value=FakeClient()):
            plugin.play_channel(7, '506')
        self.assertEqual(calls[-1][0], 'resolved')
        self.assertTrue(calls[-1][1])
        self.assertIn('play_token=SECRET', calls[-1][2].path)
        self.assertEqual(calls[-1][2].label, 'Новий канал')
        self.assertEqual(calls[-1][2].tag.title, 'Новий канал')
        self.assertEqual(calls[-1][2].tag.uniqueid, ('intelekttv', 'channel:506'))
        self.assertEqual(calls[-1][2].props['intelekttv.channel_id'], '506')
        self.assertEqual(calls[-1][2].art['thumb'], 'https://example.org/logo.png')
        self.assertNotIn('inputstream', calls[-1][2].props)

    def test_kodi_19_metadata_fallback(self):
        plugin, calls, settings = load_plugin()
        item = plugin.xbmcgui.ListItem(path='https://stream.invalid/live')
        item.tag = types.SimpleNamespace()
        item.setInfo = lambda kind, values: setattr(item, 'legacy_info', (kind, values))
        with mock.patch.object(plugin.xbmcgui, 'ListItem', return_value=item):
            result = plugin.resolved_item(item.path, 'Channel', {'id': '506', 'name': 'Channel'})
        self.assertIs(result, item)
        self.assertEqual(item.legacy_info, ('video', {'title': 'Channel'}))

    def test_live_pause_opt_in_uses_ts_buffer_only_when_available(self):
        plugin, calls, settings = load_plugin()
        settings['live_pause'] = 'true'
        settings['ffmpegdirect_available'] = 'true'
        class FakeClient:
            def channels(self): return [{'id': '506', 'name': 'Новий канал', 'cmd': 'ffmpeg fake'}]
            def play_url(self, row): return 'https://stream.invalid/extensionless?token=SECRET'
        with mock.patch.object(plugin, 'authorized_client', return_value=FakeClient()):
            plugin.play_channel(7, '506')
        item = calls[-1][2]
        self.assertEqual(item.mime, 'video/mp2t')
        self.assertEqual(item.props['inputstream'], 'inputstream.ffmpegdirect')
        self.assertEqual(item.props['inputstream.ffmpegdirect.stream_mode'], 'timeshift')
        self.assertNotIn('SECRET', str(item.props))

    def test_live_pause_missing_dependency_keeps_normal_playback(self):
        plugin, calls, settings = load_plugin()
        settings['live_pause'] = 'true'
        settings['ffmpegdirect_available'] = 'false'
        item = plugin.xbmcgui.ListItem(path='https://stream.invalid/live')
        plugin.configure_live_pause(item, item.path)
        self.assertNotIn('inputstream', item.props)

    def test_guide_pages_and_archive_fresh_recheck(self):
        plugin, calls, settings = load_plugin()
        row = {'id': '12345', 'ch_id': '506', 'name': 'Film', 't_time': '19:30',
               'mark_archive': 1}
        class FakeClient:
            def guide_days(self): return [{'f_mysql': '2026-11-26'}]
            def guide_page(self, channel, day, page):
                return {'data': [row], 'total_items': 1, 'max_page_items': 10}
            def archive_url(self, command):
                self.command = command
                return 'https://stream.invalid/archive?token=SECRET'
        client = FakeClient()
        with mock.patch.object(plugin, 'authorized_client', return_value=client):
            plugin.render_guide_days(7, 'plugin://plugin.video.intelekttv/', '506')
            plugin.render_guide_page(7, 'plugin://plugin.video.intelekttv/',
                                     '506', '2026-11-26', '1')
            with mock.patch.object(plugin, 'cached_channel', return_value={
                'id': '506', 'name': 'Новий канал', 'logo': 'https://example.org/logo.png'}):
                plugin.play_archive(7, '506', '2026-11-26', '1', '12345')
        links = [call[1] for call in calls if call[0] == 'add']
        self.assertTrue(any('action=guide_day' in link for link in links))
        self.assertTrue(any('action=archive_play' in link for link in links))
        self.assertFalse(any('SECRET' in link or '/media/' in link for link in links))
        self.assertEqual(client.command, 'auto /media/12345.mpg')
        self.assertIn('token=SECRET', calls[-1][2].path)
        self.assertEqual(calls[-1][2].label, 'Film')
        self.assertEqual(calls[-1][2].tag.title, 'Film')
        self.assertEqual(calls[-1][2].tag.tvshowtitle, 'Новий канал')
        self.assertEqual(calls[-1][2].tag.uniqueid, ('intelekttv', 'program:12345'))
        self.assertEqual(calls[-1][2].props['intelekttv.channel_id'], '506')

    def test_current_program_is_playable_from_guide(self):
        plugin, calls, settings = load_plugin()
        now = int(time.time())
        row = {'id': '12345', 'ch_id': '506', 'name': 'Current film',
               't_time': '18:00', 'mark_archive': 0,
               'start_timestamp': now - 300, 'stop_timestamp': now + 300}
        class FakeClient:
            def guide_page(self, channel, day, page):
                return {'data': [row], 'total_items': 1, 'max_page_items': 10}
            def archive_url(self, command):
                self.command = command
                return 'https://stream.invalid/startover?token=SECRET'
        client = FakeClient()
        with mock.patch.object(plugin, 'authorized_client', return_value=client):
            plugin.render_guide_page(7, 'plugin://plugin.video.intelekttv/',
                                     '506', '2026-11-29', '1')
            plugin.play_archive(7, '506', '2026-11-29', '1', '12345')
        self.assertIn('action=archive_play', calls[0][1])
        self.assertEqual(client.command, 'auto /media/12345.mpg')
        self.assertEqual(calls[-1][2].tag.title, 'Current film')

    def test_archive_mark_must_still_be_valid_on_play(self):
        plugin, calls, settings = load_plugin()
        class FakeClient:
            def guide_page(self, channel, day, page):
                return {'data': [{'id': '12345', 'ch_id': '506', 'mark_archive': 0}]}
            def archive_url(self, command): raise AssertionError('must not request link')
        with mock.patch.object(plugin, 'authorized_client', return_value=FakeClient()):
            with self.assertRaises(plugin.PortalError):
                plugin.play_archive(7, '506', '2026-11-26', '1', '12345')

    def test_no_http_without_consent(self):
        plugin, calls, settings = load_plugin()
        settings['allow_http'] = 'false'
        settings['portal'] = settings['portal'].replace('http:', 'HTTP:')
        with self.assertRaises(plugin.PortalError) as ctx:
            plugin.settings_client()
        self.assertEqual(str(ctx.exception), 'http_consent_required')
        plugin.check_connection(7)
        self.assertIn('status=http_consent_required', calls[0][1][1])


if __name__ == '__main__':
    unittest.main()
