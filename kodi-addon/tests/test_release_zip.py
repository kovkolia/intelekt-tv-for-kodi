import importlib.util
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('intelekt_release_zip', ROOT / 'build_zip.py')
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


class ReleaseZipTest(unittest.TestCase):
    def test_build_ignores_private_files_and_normalizes_line_endings(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            addon = root / release.ADDON.name
            shutil.copytree(release.ADDON, addon)
            private = addon / 'resources' / 'private-config.xml'
            private.write_bytes(b'dummy-private-settings')
            manifest = addon / 'addon.xml'
            package = root / release.OUTPUT.name
            with mock.patch.object(release, 'ADDON', addon):
                release.build(package)
                first = package.read_bytes()
                manifest.write_bytes(manifest.read_bytes().replace(b'\r\n', b'\n').replace(b'\n', b'\r\n'))
                release.build(package)
                self.assertEqual(first, package.read_bytes())
                self.assertEqual(release.verify(package), len(release.RELEASE_FILES))
            with ZipFile(package) as archive:
                self.assertNotIn(f'{addon.name}/resources/{private.name}', archive.namelist())
                self.assertIn(f'{addon.name}/LICENSE.txt', archive.namelist())

    def test_verify_rejects_unlisted_files(self):
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory) / release.OUTPUT.name
            release.build(package)
            with ZipFile(package, 'a') as archive:
                archive.writestr(f'{release.ADDON.name}/test-settings.xml', 'synthetic')
            with self.assertRaisesRegex(ValueError, 'file list'):
                release.verify(package)


if __name__ == '__main__':
    unittest.main()
