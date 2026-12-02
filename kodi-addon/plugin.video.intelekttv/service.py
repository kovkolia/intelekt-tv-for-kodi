"""Continue opted-in archives after Kodi reports playback end."""
import json
import os
import sys
import time

import xbmc
import xbmcaddon
import xbmcgui

sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'resources', 'lib'))
from archive_autoplay import NEXT_ARCHIVE_URL, PENDING_PROPERTY, START_TIMEOUT, stream_key  # noqa: E402


class ArchivePlayer(xbmc.Player):
    def __init__(self):
        super().__init__()
        self.addon = xbmcaddon.Addon()
        self.home = xbmcgui.Window(10000)
        self.current = None
        self.pending = None

    def onPlayBackStarted(self):
        self.current = None
        self.pending = None

    def onAVStarted(self):
        self.onPlayBackStarted()
        if not self.addon.getSettingBool('archive_autoplay') or not self.isPlayingVideo():
            return
        try:
            record = json.loads(self.home.getProperty(PENDING_PROPERTY))
            if (0 <= time.monotonic() - record['created'] <= START_TIMEOUT
                    and record['next'].startswith(NEXT_ARCHIVE_URL + '&')
                    and record['stream'] == stream_key(self.getPlayingFile())):
                self.current = record['next']
                self.home.clearProperty(PENDING_PROPERTY)
        except (ValueError, KeyError, AttributeError, TypeError, RuntimeError):
            # Kodi may have stopped playback between the two player calls.
            return

    def onPlayBackEnded(self):
        if self.current:
            # Give Kodi's own queue and a manual channel change priority.
            self.pending = (time.monotonic() + 1, self.current)
            self.current = None

    def onPlayBackStopped(self):
        self.current = None
        self.pending = None

    def onPlayBackError(self):
        self.onPlayBackStopped()

    def continue_if_idle(self):
        if not self.pending or time.monotonic() < self.pending[0]:
            return
        _, url = self.pending
        self.pending = None
        if self.addon.getSettingBool('archive_autoplay') and not self.isPlaying():
            self.play(url)


if __name__ == '__main__':
    player = ArchivePlayer()
    monitor = xbmc.Monitor()
    while not monitor.waitForAbort(0.5):
        player.continue_if_idle()
