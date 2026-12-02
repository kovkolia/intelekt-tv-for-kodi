# Intelekt TV for Kodi v0.4.0

[Українська інструкція](README.uk.md)

Intelekt TV for Kodi is an independent Kodi video add-on for Intelekt TV subscribers. It started as a project for personal use. Use portal credentials and device identifiers issued or confirmed by the provider.

## What is Kodi and where can I install it?

Kodi is a free, open-source media center. Intelekt TV for Kodi runs inside Kodi as a video add-on.

- **Computer.** Kodi is available for Windows, macOS, and Linux. [Download Kodi](https://kodi.tv/download/)
- **TV or streaming box.** Install Kodi directly on a compatible Android TV or Google TV device. [Kodi for Android](https://kodi.tv/download/android/)
- **Raspberry Pi.** LibreELEC includes Kodi. You can connect the Pi to a TV over HDMI. [LibreELEC for Raspberry Pi](https://libreelec.tv/downloads/raspberry/)

The add-on targets Kodi 19 or later. An earlier build was tested on a Raspberry Pi 3B with LibreELEC 12.2.1 and Kodi 21.3. Version 0.4.0 was tested offline. Compatibility with other devices still needs verification.

## Features

- **Channels and guide.** Browse genres and favorites. Open a channel’s context menu for the schedule, archive and current-programme startover. Playback rechecks the current schedule and requests a fresh stream URL.
- **Live pause.** Enable and configure a local buffer in **InputStream FFmpeg Direct**, then enable the live pause option in Intelekt TV for Kodi. The buffer starts when the channel opens.
- **Archive autoplay:** enable **Archive → Automatically play the next programme** in the add-on settings. When an archive finishes, Kodi opens the next programme on the same channel. When the archive reaches the live broadcast, Kodi opens live TV. Stopping playback or a player error cancels the automatic transition. The option is off by default.

## Install and check the connection

1. Download `plugin.video.intelekttv-0.4.0.zip` from [Releases](https://github.com/kovkolia/intelekt-tv-for-kodi/releases). In Kodi, open **Settings → Add-ons → Install from zip file** and select the downloaded ZIP. The add-on appears under **Video add-ons**. [Kodi installation guide](https://kodi.wiki/view/HOW-TO:Install_an_Add-on_from_a_zip_file)
2. Open Intelekt TV for Kodi settings and enter the portal address, portal login and password, MAC and `dev_id`. Prefer a provider-confirmed HTTPS address. The default portal uses HTTP, which sends credentials without transport encryption and requires explicit opt-in.
3. Select **Check connection** in the add-on menu. It signs in and fetches the channel list. To test playback, separately open a live channel and an archived programme.
4. For upgrades, keep a private backup of the installed add-on directory and profile. Install the new ZIP over the old version. Keep the last working ZIP and use the directory backup if Kodi refuses a downgrade.

For support, share the result of **Check connection**. It contains the add-on and Kodi versions, the connection stage, a status code and the portal transport. Credentials remain in the local Kodi profile. Keep that profile, raw Kodi logs and stream URLs private.

## Status and contributions

The source and install ZIP are offered as-is. Version 0.4.0 passed offline tests. Use the steps above to check compatibility with your device and subscription.

You can fork the project, propose changes or redistribute it under GPL-3.0-or-later. Questions in the repository are welcome and answered as time permits.

## Development credits

**OpenAI Codex** assisted with implementation, tests, and documentation.

## Development

```sh
cd kodi-addon
python3 -m unittest discover -s tests -v
python3 build_zip.py
python3 build_zip.py --check
```

The ZIP includes the add-on source and its GPL-3.0-or-later license. Release files are listed explicitly in `build_zip.py`.
