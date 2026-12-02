"""Intelekt TV for Kodi Kodi 19+ video plugin. Uses dynamic create_link on play."""
import json
import os
import re
import sys
import time
from datetime import date
from urllib.parse import parse_qs, urlencode, urlsplit

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

ADDON = xbmcaddon.Addon()
LIBDIR = os.path.join(os.path.dirname(__file__), 'resources', 'lib')
if LIBDIR not in sys.path:
    sys.path.insert(0, LIBDIR)
from intelekt_client import IntelektClient, PortalError  # noqa: E402
from library import Library, account_scope, channel_id, channel_metadata, sorted_channels  # noqa: E402
from guide import archive_command, archive_identity, guide_days, guide_page, next_archive_program, resolve_archive_program, valid_day, valid_id  # noqa: E402
from archive_autoplay import NEXT_ARCHIVE_URL, PENDING_PROPERTY, stream_key  # noqa: E402


def tr(number, fallback):
    return ADDON.getLocalizedString(number) or fallback


def settings_client():
    cfg = {k: ADDON.getSetting(k).strip() for k in ('portal', 'login', 'password', 'mac', 'dev_id')}
    client = IntelektClient(cfg['portal'], cfg['login'], cfg['password'],
                            cfg['mac'], cfg['dev_id'])
    client.check_transport(ADDON.getSetting('allow_http') == 'true')
    return client


def plugin_url(base, **params):
    return base + '?' + urlencode(params)


def add_dir(handle, base, name, action, **params):
    li = xbmcgui.ListItem(label=name)
    li.setArt({'icon': 'DefaultFolder.png'})
    return xbmcplugin.addDirectoryItem(handle, plugin_url(base, action=action, **params),
                                       li, isFolder=True)


ERROR_MESSAGES = {
    'missing_credentials': (32020, 'Заповни налаштування Intelekt TV'),
    'http_consent_required': (32021, 'Підтвердь ризик незашифрованого HTTP у налаштуваннях'),
    'invalid_device': (32022, 'Некоректний MAC або dev_id'),
    'invalid_portal': (32023, 'Некоректна адреса порталу'),
    'auth_failed': (32024, 'Авторизацію не підтверджено'),
    'handshake_failed': (32025, 'Handshake не пройдено'),
    'connection_failure': (32026, 'Немає з’єднання з порталом'),
    'invalid_catalog': (32027, 'Сервер повернув некоректний каталог'),
    'invalid_link': (32028, 'Посилання на відео недоступне'),
    'provider_rejected': (32029, 'Сервер відхилив запит'),
    'unexpected_error': (32030, 'Не вдалося виконати дію'),
    'channel_not_found': (32031, 'Канал не знайдено'),
    'invalid_guide': (32033, 'Телепрограма недоступна'),
    'archive_unavailable': (32034, 'Ця передача вже недоступна в архіві'),
    'device_rejected': (32058, 'Провайдер відхилив ідентифікатор пристрою. Звір MAC і dev_id.'),
    'redirect_blocked': (32059, 'Портал перенаправляє запит. Уточни його адресу в провайдера.'),
    'tls_validation_failed': (32060, 'Сертифікат HTTPS порталу не пройшов перевірку.'),
    'rate_limited': (32061, 'Провайдер обмежив частоту запитів. Повтори пізніше.'),
    'provider_unavailable': (32062, 'Сервер провайдера тимчасово недоступний.'),
    'empty_catalog': (32063, 'Вхід успішний, але каталог порожній. Уточни пакет у провайдера.'),
    'invalid_response': (32064, 'Сервер повернув некоректну відповідь.'),
    'empty_response': (32065, 'Сервер повернув порожню відповідь.'),
    'http_failure': (32026, 'Немає з’єднання з порталом'),
}


def error_message(reason):
    return tr(*ERROR_MESSAGES.get(reason, ERROR_MESSAGES['unexpected_error']))


def show_error(handle, reason, playing=False):
    xbmcgui.Dialog().notification('Intelekt TV for Kodi', error_message(reason), xbmcgui.NOTIFICATION_ERROR, 6000)
    if playing:
        xbmcplugin.setResolvedUrl(handle, False, xbmcgui.ListItem())
    else:
        xbmcplugin.endOfDirectory(handle, succeeded=False)


def safe_label(value):
    text = str(value or '')
    return ' '.join(''.join(c if c.isprintable() else ' ' for c in text).split())[:110]


def resolved_item(url, title, channel, program_id=''):
    """Attach safe playback metadata without exposing the media URL in tags."""
    name = safe_label(title) or safe_label(channel.get('name')) or 'Intelekt TV for Kodi'
    cid = channel['id']
    item = xbmcgui.ListItem(label=name, path=url)
    item.setProperty('IsPlayable', 'true')
    item.setProperty('intelekttv.channel_id', cid)
    item.setContentLookup(False)
    logo = channel.get('logo') or 'DefaultVideo.png'
    item.setArt({'icon': logo, 'thumb': logo})
    tag = item.getVideoInfoTag()
    if hasattr(tag, 'setTitle'):
        tag.setTitle(name)
        if program_id and channel.get('name') and hasattr(tag, 'setTvShowTitle'):
            tag.setTvShowTitle(channel['name'])
        if hasattr(tag, 'setUniqueID'):
            identity = 'program:' + program_id if program_id else 'channel:' + cid
            tag.setUniqueID(identity, 'intelekttv')
    else:
        # Kodi 19 has getVideoInfoTag(), but its setters arrived in Kodi 20.
        legacy = {'title': name}
        if program_id and channel.get('name'):
            legacy['tvshowtitle'] = channel['name']
        item.setInfo('video', legacy)
    return item


def cached_channel(channel_id):
    catalog = configured_library().catalog()
    if catalog:
        for row in catalog['channels']:
            if row['id'] == channel_id:
                return row
    return {'id': channel_id, 'name': '', 'logo': ''}


def valid_page(value):
    if not str(value).isdigit() or not 1 <= int(value) <= 99:
        raise PortalError('invalid_guide')
    return int(value)


def configure_live_pause(item, url):
    if ADDON.getSetting('live_pause') != 'true':
        return
    if not xbmc.getCondVisibility('System.AddonIsEnabled(inputstream.ffmpegdirect)'):
        xbmcgui.Dialog().notification('Intelekt TV for Kodi',
            tr(32053, 'Для паузи ефіру увімкни InputStream FFmpeg Direct'),
            xbmcgui.NOTIFICATION_INFO, 5000)
        return
    path = urlsplit(url).path.lower()
    if path.endswith('.m3u8'):
        item.setMimeType('application/x-mpegURL')
        item.setProperty('inputstream.ffmpegdirect.manifest_type', 'hls')
    elif path.endswith('.mpd'):
        return
    else:
        # The owner's Intelekt stream has an extensionless URL but was
        # confirmed to carry MPEG-TS frames (two 188-byte sync intervals).
        item.setMimeType('video/mp2t')
    item.setProperty('inputstream', 'inputstream.ffmpegdirect')
    item.setProperty('inputstream.ffmpegdirect.is_realtime_stream', 'true')
    item.setProperty('inputstream.ffmpegdirect.stream_mode', 'timeshift')


def render_root(handle, base):
    add_dir(handle, base, tr(32010, 'Усі канали'), 'channels', genre='*')
    add_dir(handle, base, tr(32011, 'Категорії'), 'genres')
    add_dir(handle, base, tr(32013, 'Обране'), 'favorites')
    add_dir(handle, base, tr(32014, 'Оновити список каналів'), 'refresh')
    add_dir(handle, base, tr(32012, 'Налаштування'), 'settings')
    add_dir(handle, base, tr(32056, 'Перевірити підключення'), 'check_connection')
    xbmcplugin.endOfDirectory(handle)


def authorized_client():
    client = settings_client()
    client.authenticate()
    return client


def check_connection(handle):
    """Probe login and catalog on demand, reporting only static codes and version numbers."""
    phase, transport = 'settings', 'unknown'
    try:
        client = settings_client()
        transport = client.transport
        phase = 'auth'
        client.authenticate()
        phase = 'catalog'
        if not any(channel_id(row.get('id')) for row in client.channels()):
            raise PortalError('empty_catalog')
        status = 'ok'
    except PortalError as exc:
        status = str(exc)
        if status not in ERROR_MESSAGES:
            status = 'unexpected_error'
        if status == 'http_consent_required':
            transport = 'http'
    except Exception:
        status = 'unexpected_error'

    def version(value):
        match = re.match(r'[0-9]{1,3}(?:\.[0-9]{1,3}){1,2}', value)
        return match[0] if match else 'unknown'

    addon_version = version(ADDON.getAddonInfo('version'))
    kodi_version = version(xbmc.getInfoLabel('System.BuildVersion'))
    summary = error_message(status) if status != 'ok' else tr(32057, 'Авторизація пройшла, список каналів отримано.')
    report = (f'{summary}\n\nIntelekt TV for Kodi {addon_version}\nKodi {kodi_version}\n'
              f'phase={phase}\nstatus={status}\ntransport={transport}')
    xbmcgui.Dialog().textviewer(tr(32056, 'Перевірити підключення'), report)
    xbmcplugin.endOfDirectory(handle, succeeded=False)


def configured_library():
    client = settings_client()  # Validates settings, but makes no network request.
    profile = xbmcvfs.translatePath(ADDON.getAddonInfo('profile'))
    return Library(profile, account_scope(client.portal, client.login, client.mac, client.dev_id),
                   client.portal)


def cache_minutes():
    return {'0': 5, '1': 15, '2': 60, '3': 240}.get(ADDON.getSetting('cache_ttl'), 15)


def load_catalog(force=False):
    library = configured_library()
    cached = library.catalog()
    age = time.time() - cached['updated'] if cached else None
    if cached and not force and 0 <= age < cache_minutes() * 60:
        return cached
    try:
        client = authorized_client()
        channels = client.channels()
        genres = client.genres()
        try:
            return library.save_catalog(channels, genres)
        except OSError:
            # A read-only/full Kodi profile must not hide a valid live catalog.
            from library import channel_metadata, genre_metadata
            return {'channels': channel_metadata(channels, client.portal),
                    'genres': genre_metadata(genres), 'updated': time.time()}
    except PortalError:
        if cached:
            xbmcgui.Dialog().notification('Intelekt TV for Kodi',
                tr(32032, 'Не вдалося оновити — показано збережений список'),
                xbmcgui.NOTIFICATION_INFO, 5000)
            return cached
        raise


def render_genres(handle, base):
    catalog = load_catalog()
    add_dir(handle, base, tr(32010, 'Усі канали'), 'channels', genre='*')
    for genre in catalog['genres']:
        gid = str(genre.get('id') or '')
        if gid and gid != '*':
            add_dir(handle, base, safe_label(genre.get('title')), 'channels', genre=gid)
    xbmcplugin.endOfDirectory(handle)


def render_channels(handle, base, genre, favorites=False):
    catalog = load_catalog()
    library = configured_library()
    favorite_ids = set(library.favorites())
    sort_mode = {'1': 'number', '2': 'name'}.get(ADDON.getSetting('sort_mode'), 'provider')
    xbmcplugin.setContent(handle, 'videos')
    for row in sorted_channels(catalog['channels'], sort_mode):
        cid = row['id']
        if favorites and cid not in favorite_ids:
            continue
        if genre not in ('*', '') and str(row.get('tv_genre_id')) != genre:
            continue
        li = xbmcgui.ListItem(label=safe_label(row.get('name')))
        li.setProperty('IsPlayable', 'true')
        art = row.get('logo') if ADDON.getSetting('show_logos') != 'false' else ''
        li.setArt({'icon': art or 'DefaultVideo.png', 'thumb': art or 'DefaultVideo.png'})
        label = tr(32016, 'Вилучити з обраного') if cid in favorite_ids else tr(32015, 'Додати до обраного')
        li.addContextMenuItems([(label, 'RunPlugin({})'.format(
            plugin_url(base, action='favorite_toggle', channel_id=cid))),
            (tr(32035, 'Телепрограма й архів'), 'Container.Update({})'.format(
                plugin_url(base, action='guide', channel_id=cid)))])
        # Do NOT place provider cmd, credentials or stream token into plugin:// URLs.
        url = plugin_url(base, action='play', channel_id=str(cid))
        xbmcplugin.addDirectoryItem(handle, url, li, isFolder=False)
    xbmcplugin.addSortMethod(handle, xbmcplugin.SORT_METHOD_UNSORTED)
    xbmcplugin.endOfDirectory(handle)


def play_channel(handle, channel_id, *, client=None):
    if client is None:
        client = authorized_client()
    # The catalog is refreshed on play; only a channel ID travels in Kodi URLs.
    candidates = [row for row in client.channels()
                  if str(row.get('id')) == channel_id]
    if len(candidates) != 1:
        raise PortalError('channel_not_found')
    metadata = channel_metadata(candidates, getattr(client, 'portal', ''))
    if len(metadata) != 1:
        raise PortalError('channel_not_found')
    channel = metadata[0]
    url = client.play_url(candidates[0])
    li = resolved_item(url, channel['name'], channel)
    configure_live_pause(li, url)
    xbmcplugin.setResolvedUrl(handle, True, li)


def render_guide_days(handle, base, channel_id):
    cid = valid_id(channel_id)
    client = authorized_client()
    days = guide_days(client.guide_days())
    today = date.today().isoformat()
    # Today first, then recent archive days, then future schedule.
    days = sorted((day for day in days if day <= today), reverse=True) + \
           sorted(day for day in days if day > today)
    for day in days:
        label = day[8:10] + '.' + day[5:7] + '.' + day[:4]
        if day == today:
            label = tr(32036, 'Сьогодні') + ' · ' + label
        add_dir(handle, base, label, 'guide_day', channel_id=cid, day=day, page=1)
    xbmcplugin.endOfDirectory(handle)


def render_guide_page(handle, base, channel_id, day, page):
    cid, day = valid_id(channel_id), valid_day(day)
    page = valid_page(page)
    client = authorized_client()
    items, has_next = guide_page(client.guide_page(cid, day, page), cid, page)
    xbmcplugin.setContent(handle, 'videos')
    if page > 1:
        add_dir(handle, base, tr(32037, 'Попередня сторінка'), 'guide_day',
                channel_id=cid, day=day, page=page - 1)
    for program in items:
        label = ('▶ ' if program['playable'] else '') + \
                program['start_time'] + '  ' + program['title']
        li = xbmcgui.ListItem(label=label)
        li.setArt({'icon': 'DefaultVideo.png'})
        action = 'archive_play' if program['playable'] else 'program_unavailable'
        if program['playable']:
            li.setProperty('IsPlayable', 'true')
        params = {'action': action, 'channel_id': cid, 'day': day,
                  'page': page, 'program_id': program['id']}
        identity = archive_identity(program['title'], program['start'])
        if identity:
            params.update(start=identity[0], name_hash=identity[1])
        url = plugin_url(base, **params)
        xbmcplugin.addDirectoryItem(handle, url, li, isFolder=False)
    if has_next and page < 99:
        add_dir(handle, base, tr(32038, 'Наступна сторінка'), 'guide_day',
                channel_id=cid, day=day, page=page + 1)
    xbmcplugin.endOfDirectory(handle)


def play_archive(handle, channel_id, day, page, program_id, start=None, name_hash=None):
    cid, day, pid = valid_id(channel_id), valid_day(day), valid_id(program_id)
    page = valid_page(page)
    client = authorized_client()
    # Recheck the provider's archive mark at playback time. Neither a media
    # command nor a short-lived playback URL travels in plugin:// links.
    row, page = resolve_archive_program(client, cid, day, page, pid, start, name_hash)
    open_archive(handle, client, cid, day, page, row)


def open_archive(handle, client, cid, day, page, row):
    current_id = valid_id(row.get('id'))
    command = archive_command(row, cid, current_id)
    url = client.archive_url(command)
    channel = cached_channel(cid)
    li = resolved_item(url, row.get('name'), channel, program_id=current_id)
    if ADDON.getSetting('archive_autoplay') == 'true':
        try:
            stop = int(row.get('stop_timestamp', 0))
            if 946684800 <= stop <= 4102444800:
                next_url = NEXT_ARCHIVE_URL + '&' + urlencode({
                    'channel_id': cid, 'day': day, 'page': page,
                    'program_id': current_id, 'stop': stop})
                marker = {'stream': stream_key(url), 'next': next_url,
                          'created': time.monotonic()}
                xbmcgui.Window(10000).setProperty(PENDING_PROPERTY, json.dumps(marker))
        except (TypeError, ValueError, OverflowError, RuntimeError):
            # Playback still works if information for autoplay is unavailable.
            pass
    xbmcplugin.setResolvedUrl(handle, True, li)


def play_next_archive(handle, channel_id, day, page, program_id, stop):
    if ADDON.getSetting('archive_autoplay') != 'true':
        xbmcplugin.setResolvedUrl(handle, False, xbmcgui.ListItem())
        return
    cid, day, pid = valid_id(channel_id), valid_day(day), valid_id(program_id)
    page = valid_page(page)
    client = authorized_client()
    following = next_archive_program(client, cid, day, page, pid, stop)
    if following is None:
        play_channel(handle, cid, client=client)
    else:
        row, next_day, next_page = following
        open_archive(handle, client, cid, next_day, next_page, row)


def toggle_favorite(channel):
    library = configured_library()
    if not channel_id(channel):
        raise PortalError('channel_not_found')
    library.toggle_favorite(channel)
    xbmc.executebuiltin('Container.Refresh')


def main(argv=None):
    argv = sys.argv if argv is None else argv
    base = argv[0]
    handle = int(argv[1])
    params = parse_qs(argv[2].lstrip('?')) if len(argv) > 2 else {}
    action = params.get('action', ['root'])[0]
    playing = action in ('play', 'archive_play', 'archive_next')
    try:
        if action == 'root':
            render_root(handle, base)
        elif action == 'settings':
            ADDON.openSettings()
            xbmcplugin.endOfDirectory(handle, succeeded=False)
        elif action == 'check_connection':
            check_connection(handle)
        elif action == 'genres':
            render_genres(handle, base)
        elif action == 'channels':
            render_channels(handle, base, params.get('genre', ['*'])[0])
        elif action == 'favorites':
            render_channels(handle, base, '*', favorites=True)
        elif action == 'favorite_toggle':
            toggle_favorite(params.get('channel_id', [''])[0])
        elif action == 'refresh':
            load_catalog(force=True)
            render_root(handle, base)
        elif action == 'guide':
            render_guide_days(handle, base, params.get('channel_id', [''])[0])
        elif action == 'guide_day':
            render_guide_page(handle, base, params.get('channel_id', [''])[0],
                              params.get('day', [''])[0], params.get('page', ['1'])[0])
        elif action == 'archive_play':
            play_archive(handle, params.get('channel_id', [''])[0],
                         params.get('day', [''])[0], params.get('page', ['1'])[0],
                         params.get('program_id', [''])[0],
                         params.get('start', [None])[0], params.get('name_hash', [None])[0])
        elif action == 'archive_next':
            play_next_archive(handle, params.get('channel_id', [''])[0],
                              params.get('day', [''])[0], params.get('page', ['1'])[0],
                              params.get('program_id', [''])[0], params.get('stop', [''])[0])
        elif action == 'program_unavailable':
            xbmcgui.Dialog().notification('Intelekt TV for Kodi',
                tr(32039, 'Передачу поки не можна відтворити'),
                xbmcgui.NOTIFICATION_INFO, 4000)
            xbmcplugin.endOfDirectory(handle, succeeded=False)
        elif action == 'play':
            play_channel(handle, params.get('channel_id', [''])[0])
        else:
            raise PortalError('unknown_action')
    except PortalError as exc:
        show_error(handle, str(exc), playing=playing)
    except Exception:
        # Do not expose network exception details, tokenized URLs or credentials
        # in Kodi dialogs/logs even for unexpected errors.
        show_error(handle, 'unexpected_error', playing=playing)


if __name__ == '__main__':
    main()
