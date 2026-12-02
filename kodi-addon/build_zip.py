"""Build or verify a Kodi-installable ZIP from the release file list."""
import argparse
from pathlib import Path
from tempfile import NamedTemporaryFile
import xml.etree.ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parent
ADDON = ROOT / 'plugin.video.intelekttv'
VERSION = ET.parse(ADDON / 'addon.xml').getroot().attrib['version']
OUTPUT = ROOT.parent / f'{ADDON.name}-{VERSION}.zip'
RELEASE_FILES = (
    'LICENSE.txt',
    'NOTICE',
    'addon.xml',
    'default.py',
    'resources/language/resource.language.en_gb/strings.po',
    'resources/language/resource.language.uk_ua/strings.po',
    'resources/lib/__init__.py',
    'resources/lib/archive_autoplay.py',
    'resources/lib/guide.py',
    'resources/lib/intelekt_client.py',
    'resources/lib/library.py',
    'resources/settings.xml',
    'service.py',
)


def payload():
    entries = {}
    for name in RELEASE_FILES:
        file = ADDON / name
        if file.is_symlink() or not file.resolve().is_relative_to(ADDON.resolve()):
            raise ValueError(f'Release file must be inside the add-on: {name}')
        # Release assets are all text. Make LF checkouts and CRLF checkouts equivalent.
        entries[f'{ADDON.name}/{name}'] = file.read_bytes().replace(b'\r\n', b'\n')
    return entries


def build(path=OUTPUT):
    expected = payload()
    with NamedTemporaryFile(dir=path.parent, suffix='.zip', delete=False) as temporary:
        staged = Path(temporary.name)
    try:
        with ZipFile(staged, 'w', ZIP_DEFLATED) as archive:
            for name, data in expected.items():
                info = ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
                info.compress_type = ZIP_DEFLATED
                info.create_system = 3
                info.external_attr = 0o644 << 16
                archive.writestr(info, data)
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)
    return path


def verify(path=OUTPUT):
    expected = payload()
    with ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != len(expected) or set(names) != set(expected):
            raise ValueError('Install ZIP file list differs from the release list')
        for name, data in expected.items():
            if archive.read(name) != data:
                raise ValueError(f'Install ZIP differs from source: {name}')
    return len(expected)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='Verify the existing release ZIP')
    args = parser.parse_args()
    if args.check:
        print(f'Intelekt TV for Kodi {VERSION}: {verify()} verified files')
    else:
        print(build())
