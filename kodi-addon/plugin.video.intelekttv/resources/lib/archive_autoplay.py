"""Identify a resolved archive in Kodi without keeping its stream URL."""
import hashlib


PENDING_PROPERTY = 'plugin.video.intelekttv.archive_autoplay'
NEXT_ARCHIVE_URL = 'plugin://plugin.video.intelekttv/?action=archive_next'
START_TIMEOUT = 90


def stream_key(url):
    # Kodi may append transport headers after a pipe.
    return hashlib.sha256(url.partition('|')[0].encode('utf-8')).hexdigest()
