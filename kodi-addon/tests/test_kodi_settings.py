"""Guard against accidentally hiding blank credentials fields in Kodi's v1 settings format."""
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / 'plugin.video.intelekttv'


class SettingsTest(unittest.TestCase):
    def test_empty_credentials_are_editable(self):
        root = ET.parse(ROOT / 'resources/settings.xml').getroot()
        for setting_id in ('login', 'password', 'mac', 'dev_id'):
            with self.subTest(setting=setting_id):
                setting = root.find(f'.//setting[@id="{setting_id}"]')
                self.assertIsNotNone(setting)
                self.assertEqual(setting.get('type'), 'string')
                self.assertIsNotNone(setting.find('default'))
                self.assertEqual(setting.findtext('constraints/allowempty'), 'true')
                self.assertEqual(setting.find('control').get('type'), 'edit')
                self.assertTrue(setting.findtext('control/heading'))

    def test_password_masked(self):
        root = ET.parse(ROOT / 'resources/settings.xml').getroot()
        self.assertEqual(root.findtext('.//setting[@id="password"]/control/hidden'), 'true')

    def test_addon_version(self):
        root = ET.parse(ROOT / 'addon.xml').getroot()
        self.assertEqual(root.attrib['version'], '0.4.0')
        service = root.find('.//extension[@point="xbmc.service"]')
        self.assertEqual(service.get('library'), 'service.py')

    def test_archive_autoplay_is_opt_in(self):
        root = ET.parse(ROOT / 'resources/settings.xml').getroot()
        self.assertEqual(root.findtext('.//setting[@id="archive_autoplay"]/default'), 'false')


if __name__ == '__main__':
    unittest.main()
