import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] /
                       'plugin.video.intelekttv' / 'resources' / 'lib'))
from library import Library, account_scope, channel_metadata, logo_url, sorted_channels


class LibraryTest(unittest.TestCase):
    def test_scope_favorites_and_persistence(self):
        with tempfile.TemporaryDirectory() as folder:
            scope = account_scope('http://example.org/server/load.php', 'alice',
                                  'AA:BB:CC:DD:EE:FF', '11:22:33:44:55:66')
            library = Library(folder, scope)
            self.assertTrue(library.toggle_favorite('506'))
            self.assertEqual(Library(folder, scope).favorites(), ['506'])
            self.assertEqual(Library(folder, 'other-account').favorites(), [])
            self.assertFalse(library.toggle_favorite('506'))
            self.assertEqual(library.favorites(), [])

    def test_cache_keeps_only_metadata_and_rejects_tokenized_logos(self):
        with tempfile.TemporaryDirectory() as folder:
            library = Library(folder, 'account')
            rows = [{'id': 506, 'name': 'News', 'tv_genre_id': 5, 'number': '12',
                     'cmd': 'ffmpeg https://stream.invalid/?token=SECRET',
                     'logo': 'https://image.invalid/logo.png?token=SECRET'}]
            library.save_catalog(rows, [{'id': 5, 'title': 'News'}])
            raw = Path(library.cache_path).read_text(encoding='utf-8')
            self.assertNotIn('SECRET', raw)
            self.assertNotIn('cmd', raw)
            self.assertEqual(library.catalog()['channels'][0]['logo'], '')
            self.assertEqual(Library(folder, 'different').catalog(), None)

    def test_corrupt_cache_and_sorting(self):
        with tempfile.TemporaryDirectory() as folder:
            library = Library(folder, 'account')
            Path(library.cache_path).write_text('{broken', encoding='utf-8')
            self.assertIsNone(library.catalog())
        rows = channel_metadata([{'id': 1, 'name': 'Zulu', 'number': '20'},
                                 {'id': 2, 'name': 'Alpha', 'number': '3'}])
        self.assertEqual([r['id'] for r in sorted_channels(rows, 'number')], ['2', '1'])
        self.assertEqual([r['id'] for r in sorted_channels(rows, 'name')], ['2', '1'])
        self.assertEqual([r['id'] for r in sorted_channels(rows, 'provider')], ['1', '2'])

    def test_logo_validation(self):
        portal = 'http://example.org/stalker_portal/server/load.php'
        self.assertEqual(logo_url('https://example.org/logo.png'), 'https://example.org/logo.png')
        self.assertEqual(logo_url('506.png', portal),
                         'http://example.org/stalker_portal/misc/logos/320/506.png')
        self.assertEqual(logo_url('ABC_2.JPEG', portal),
                         'http://example.org/stalker_portal/misc/logos/320/ABC_2.JPEG')
        self.assertEqual(logo_url('506.png'), '')
        self.assertEqual(logo_url('../506.png', portal), '')
        self.assertEqual(logo_url('506.png?token=SECRET', portal), '')
        self.assertEqual(logo_url('506.png', 'http://user:pass@example.org/server/load.php'), '')
        self.assertEqual(channel_metadata([{'id': '506', 'name': 'News', 'logo': '506.png'}],
                                          portal)[0]['logo'],
                         'http://example.org/stalker_portal/misc/logos/320/506.png')
        self.assertEqual(logo_url('https://example.org/logo.png?key=secret'), '')
        self.assertEqual(logo_url('file:///tmp/private'), '')
        self.assertEqual(logo_url('https://[invalid/logo.png'), '')


if __name__ == '__main__':
    unittest.main()
