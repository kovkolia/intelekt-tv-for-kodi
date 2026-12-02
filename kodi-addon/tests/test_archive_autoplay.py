import importlib.util
import json
import sys
import time
import types
import unittest
from urllib.parse import urlsplit
from unittest import mock

from test_kodi_navigation import ROOT, load_plugin


DAY = '2026-12-02'
TOMORROW = '2026-12-03'
CHANNEL = '506'
STREAM = 'https://stream.invalid/archive?token=TEST'


def programme(pid, start, end, *, archived=1, channel=CHANNEL):
    return {'ch_id': channel, 'id': pid, 'name': 'Programme ' + pid,
            'start_timestamp': start, 'stop_timestamp': end, 'mark_archive': archived}


class GuideClient:
    def __init__(self, pages):
        self.pages = pages
        self.requests = []

    def guide_page(self, channel, day, page):
        self.requests.append((channel, day, page))
        return self.pages[(day, page)]

    def archive_url(self, command):
        self.requests.append(command)
        return STREAM + command.rsplit('/', 1)[-1]

    def channels(self):
        self.requests.append('channels')
        return [{'id': CHANNEL, 'name': 'Channel', 'cmd': 'live'}]

    def play_url(self, row):
        self.requests.append('live')
        return 'https://stream.invalid/live'


def load_service(window, settings):
    class Player:
        file = None

        def __init__(self):
            self.played = []

        def isPlaying(self):
            return self.file is not None

        isPlayingVideo = isPlaying

        def getPlayingFile(self):
            return self.file

        def play(self, url):
            self.played.append(url)

    modules = {
        'xbmc': types.SimpleNamespace(Player=Player),
        'xbmcaddon': types.SimpleNamespace(Addon=lambda: types.SimpleNamespace(
            getSettingBool=lambda key: settings.get(key) == 'true')),
        'xbmcgui': types.SimpleNamespace(Window=lambda _: window),
    }
    with mock.patch.dict(sys.modules, modules):
        spec = importlib.util.spec_from_file_location('intelekt_archive_service', ROOT / 'service.py')
        service = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(service)
    return service, service.ArchivePlayer()


class ArchiveAutoplayTest(unittest.TestCase):
    def setUp(self):
        self.plugin, self.calls, self.settings = load_plugin()
        self.settings['archive_autoplay'] = 'true'
        self.properties = {}
        self.window = types.SimpleNamespace(
            getProperty=lambda key: self.properties.get(key, ''),
            setProperty=self.properties.__setitem__,
            clearProperty=lambda key: self.properties.pop(key, None))
        self.plugin.xbmcgui.Window = lambda _: self.window
        self.service, self.player = load_service(self.window, self.settings)
        self.now = int(time.time())
        self.first = programme('123', self.now - 6000, self.now - 3000)
        self.following = programme('124', self.now - 3000, self.now - 1000)

    def start_archive(self, client):
        with mock.patch.object(self.plugin, 'authorized_client', return_value=client):
            self.plugin.play_archive(7, CHANNEL, DAY, '1', '123')
        item = self.calls[-1][2]
        self.player.file = item.path + '|User-Agent=Kodi'
        self.player.onAVStarted()

    def finish_and_tick(self):
        self.player.file = None
        self.player.onPlayBackEnded()
        self.tick()

    def tick(self):
        with mock.patch.object(self.service.time, 'monotonic', return_value=time.monotonic() + 2):
            self.player.continue_if_idle()

    def invoke_next(self, client):
        uri = self.player.played[-1]
        with mock.patch.object(self.plugin, 'authorized_client', return_value=client) as auth:
            self.plugin.main([uri.split('?', 1)[0], '7', '?' + urlsplit(uri).query])
        auth.assert_called_once()

    def test_eof_advances_to_next_programme_with_a_fresh_link(self):
        client = GuideClient({(DAY, 1): {'data': [self.following, self.first]}})
        self.start_archive(client)
        self.assertEqual(self.properties, {})
        self.finish_and_tick()
        self.assertEqual(len(self.player.played), 1)
        self.assertNotIn('TEST', self.player.played[0])
        self.invoke_next(client)
        self.assertEqual(self.calls[-1][2].label, self.following['name'])
        self.assertEqual(client.requests[-1], 'auto /media/124.mpg')
        marker = json.loads(self.properties[self.plugin.PENDING_PROPERTY])
        self.assertIn('program_id=124', marker['next'])
        self.assertNotIn('TEST', json.dumps(marker))
        self.tick()
        self.assertEqual(len(self.player.played), 1)

    def test_when_archive_catches_up_it_switches_to_live_on_the_same_channel(self):
        upcoming = programme('124', self.now + 900, self.now + 1800, archived=0)
        client = GuideClient({(DAY, 1): {'data': [self.first, upcoming]}})
        self.start_archive(client)
        self.finish_and_tick()
        self.invoke_next(client)
        self.assertEqual(self.calls[-1][2].path, 'https://stream.invalid/live')
        self.assertEqual(client.requests[-2:], ['channels', 'live'])
        self.assertEqual(self.properties, {})

    def test_stop_error_or_new_playback_cancels_the_transition(self):
        for callback in ('onPlayBackStopped', 'onPlayBackError', 'onPlayBackStarted'):
            with self.subTest(callback=callback):
                client = GuideClient({(DAY, 1): {'data': [self.first]}})
                self.start_archive(client)
                self.player.file = None
                self.player.onPlayBackEnded()
                getattr(self.player, callback)()
                self.tick()
                self.assertEqual(self.player.played, [])

    def test_unrelated_playback_does_not_claim_archive(self):
        client = GuideClient({(DAY, 1): {'data': [self.first]}})
        with mock.patch.object(self.plugin, 'authorized_client', return_value=client):
            self.plugin.play_archive(7, CHANNEL, DAY, '1', '123')
        self.assertTrue(self.properties)
        self.player.file = 'https://stream.invalid/unrelated'
        self.player.onAVStarted()
        self.finish_and_tick()
        self.assertEqual(self.player.played, [])

    def test_disabled_option_does_not_arm_or_contact_provider_on_next_route(self):
        self.settings['archive_autoplay'] = 'false'
        client = GuideClient({(DAY, 1): {'data': [self.first]}})
        self.start_archive(client)
        self.finish_and_tick()
        self.assertEqual(self.properties, {})
        self.assertEqual(self.player.played, [])
        with mock.patch.object(self.plugin, 'authorized_client') as auth:
            self.plugin.play_next_archive(7, CHANNEL, DAY, 1, '123', self.now)
        auth.assert_not_called()
        self.assertEqual(self.calls[-1][:2], ('resolved', False))

    def test_finds_next_programme_on_the_following_day(self):
        stop = self.first['stop_timestamp']
        client = GuideClient({
            (DAY, 2): {'data': [self.first]},
            (TOMORROW, 1): {'data': [programme('999', stop, stop + 60, channel='507'),
                                     self.following]},
        })
        next_row = self.plugin.next_archive_program(
            client, CHANNEL, DAY, 2, '123', stop, now=self.now, sleep_fn=lambda _: None)
        self.assertEqual(next_row, (self.following, TOMORROW, 1))
        self.assertEqual(client.requests, [(CHANNEL, DAY, 2), (CHANNEL, TOMORROW, 1)])

    def test_missing_archive_does_not_skip_a_programme_or_repeat_requests(self):
        stop = self.first['stop_timestamp']
        client = GuideClient({(DAY, 1): {
            'data': [self.first, dict(self.following, mark_archive=0),
                     programme('125', stop + 2000, stop + 2500)]}})
        with self.assertRaisesRegex(self.plugin.PortalError, '^archive_unavailable$'):
            self.plugin.next_archive_program(client, CHANNEL, DAY, 1, '123', stop, now=self.now)
        self.assertEqual(client.requests, [(CHANNEL, DAY, 1)])


if __name__ == '__main__':
    unittest.main()
