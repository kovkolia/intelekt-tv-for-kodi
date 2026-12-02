"""Offline validation of provider EPG and archive identifiers."""
import sys
import unittest
from pathlib import Path

LIB = Path(__file__).resolve().parents[1] / 'plugin.video.intelekttv' / 'resources' / 'lib'
sys.path.insert(0, str(LIB))
from guide import archive_command, archive_identity, guide_days, guide_page, is_startover_available, resolve_archive_program, valid_day, valid_id  # noqa: E402
from intelekt_client import PortalError  # noqa: E402


class GuideTest(unittest.TestCase):
    def test_days_are_validated_and_deduplicated(self):
        rows = [{'f_mysql': '2026-11-26'}, {'f_mysql': '2026-11-26'},
                {'f_mysql': '2026-02-30'}, {'f_mysql': 'https://invalid'}]
        self.assertEqual(guide_days(rows), ['2026-11-26'])
        with self.assertRaises(PortalError):
            valid_day('2026-02-30')
        with self.assertRaises(PortalError):
            valid_id('506&token=secret')

    def test_page_and_archive_mark(self):
        row = {'id': '12345', 'ch_id': '506', 'name': 'Film', 'descr': 'Story',
               't_time': '19:30', 't_time_to': '20:30', 'mark_archive': 1,
               'start_timestamp': '1795739400', 'stop_timestamp': '1795743000'}
        rows, has_next = guide_page({'data': [row], 'total_items': 11,
                                      'max_page_items': 10}, '506', 1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['start_time'], '19:30')
        self.assertTrue(rows[0]['archived'])
        self.assertTrue(has_next)
        self.assertEqual(archive_command(row, '506', '12345'), 'auto /media/12345.mpg')

    def test_archive_requires_current_provider_mark_and_matching_ids(self):
        row = {'id': '12345', 'ch_id': '506', 'mark_archive': 0}
        for candidate, channel, program in ((row, '506', '12345'),
                                             (dict(row, mark_archive=1), '507', '12345'),
                                             (dict(row, mark_archive=1), '506', '12346')):
            with self.subTest(candidate=candidate, channel=channel, program=program):
                with self.assertRaises(PortalError):
                    archive_command(candidate, channel, program)

    def test_current_program_can_start_over_before_archive_flag(self):
        row = {'id': '12345', 'ch_id': '506', 'mark_archive': 0,
               'start_timestamp': 1_800_000_000, 'stop_timestamp': 1_800_010_000}
        self.assertFalse(is_startover_available(row, 1_799_999_999))
        self.assertTrue(is_startover_available(row, 1_800_000_001))
        self.assertFalse(is_startover_available(row, 1_800_010_000))
        self.assertEqual(archive_command(row, '506', '12345', 1_800_000_001),
                         'auto /media/12345.mpg')
        with self.assertRaises(PortalError):
            archive_command(row, '506', '12345', 1_800_010_000)
        with self.assertRaises(PortalError):
            archive_command(row, '507', '12345', 1_800_000_001)

    def test_archive_ignores_untrusted_command(self):
        row = {'id': '12345', 'ch_id': '506', 'mark_archive': '1',
               'cmd': 'auto /media/12345.mpg\nX-Header: secret'}
        self.assertEqual(archive_command(row, '506', '12345'), 'auto /media/12345.mpg')

    def test_saved_programme_recovers_after_provider_renumbers_id(self):
        start = 1795968000
        old_id = '100001'
        new_id = '100002'
        title = 'Х/ф "Тестовий фільм".'
        row = {'id': new_id, 'ch_id': '506', 'name': title,
               'start_timestamp': start, 'stop_timestamp': start + 7200,
               'mark_archive': 1}

        class Client:
            calls = []

            def guide_page(self, channel, day, page):
                self.calls.append((channel, day, page))
                return {'data': [row] if page == 2 else []}

        client = Client()
        saved_start, name_hash = archive_identity(title, start)
        found, page = resolve_archive_program(client, '506', '2026-11-29', 2,
                                              old_id, saved_start, name_hash, lambda _: None)
        self.assertEqual(found['id'], new_id)
        self.assertEqual(page, 2)
        self.assertEqual(archive_command(found, '506', found['id']),
                         'auto /media/' + new_id + '.mpg')
        self.assertEqual(client.calls, [('506', '2026-11-29', 2)])

    def test_archive_lookup_is_bounded_and_never_plays_different_title(self):
        start = 1795968000
        saved_start, name_hash = archive_identity('Тестовий фільм', start)

        class Client:
            calls = []

            def guide_page(self, channel, day, page):
                self.calls.append(page)
                return {'data': [{'id': '100002', 'ch_id': channel,
                                  'name': 'Інший фільм', 'start_timestamp': start,
                                  'mark_archive': 1}]}

        client = Client()
        with self.assertRaises(PortalError):
            resolve_archive_program(client, '506', '2026-11-29', 2,
                                    '100001', saved_start, name_hash, lambda _: None)
        self.assertEqual(client.calls, [2, 1, 3, 4, 5])


if __name__ == '__main__':
    unittest.main()
