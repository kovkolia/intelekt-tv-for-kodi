"""Validate the provider's day-by-day EPG and archive markers without Kodi."""
from datetime import date, datetime, timedelta
import hashlib
import re
import time
import unicodedata

from intelekt_client import PortalError

DAY_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
ID_RE = re.compile(r'^[0-9]{1,15}$')
TIME_RE = re.compile(r'^([01]\d|2[0-3]):[0-5]\d$')
HASH_RE = re.compile(r'^[0-9a-f]{16}$')
MAX_ARCHIVE_SEARCH_PAGES = 5
ARCHIVE_SEARCH_INTERVAL = 0.6


def valid_day(value):
    if not isinstance(value, str) or not DAY_RE.fullmatch(value):
        raise PortalError('invalid_guide')
    try:
        date.fromisoformat(value)
    except ValueError:
        raise PortalError('invalid_guide') from None
    return value


def valid_id(value):
    value = str(value or '')
    if not ID_RE.fullmatch(value):
        raise PortalError('invalid_guide')
    return value


def guide_days(reply):
    if not isinstance(reply, list):
        raise PortalError('invalid_guide')
    days = []
    for row in reply[:40]:
        if not isinstance(row, dict):
            continue
        try:
            day = valid_day(row.get('f_mysql'))
        except PortalError:
            continue
        if day not in days:
            days.append(day)
    return days


def _label(value, limit=110):
    return ' '.join(''.join(c if c.isprintable() else ' ' for c in str(value or '')).split())[:limit]


def _timestamp(value):
    try:
        result = int(value)
        return result if 946684800 <= result <= 4102444800 else 0
    except (TypeError, ValueError, OverflowError):
        return 0


def _time(row, field, timestamp):
    value = str(row.get(field) or '')
    if TIME_RE.fullmatch(value):
        return value
    return datetime.fromtimestamp(timestamp).strftime('%H:%M') if timestamp else ''


def is_archived(row):
    return row.get('mark_archive') is True or str(row.get('mark_archive')).lower() in ('1', 'true')


def is_startover_available(row, now=None):
    """The provider offers VOD from the beginning while a programme airs.

    Its EPG archive flag stays false until the programme has finished, so a
    current programme must be checked by time. Future entries stay blocked.
    """
    if not isinstance(row, dict):
        return False
    moment = time.time() if now is None else now
    start = _timestamp(row.get('start_timestamp'))
    stop = _timestamp(row.get('stop_timestamp'))
    return bool(start and stop and start <= moment < stop)


def is_playable(row, now=None):
    return is_archived(row) or is_startover_available(row, now)


def raw_programs(reply):
    if not isinstance(reply, dict) or not isinstance(reply.get('data'), list):
        raise PortalError('invalid_guide')
    return [row for row in reply['data'][:100] if isinstance(row, dict)]


def archive_identity(title, start):
    """Identify a programme across provider ID changes without storing media URLs."""
    normalized = ''.join(char for char in unicodedata.normalize('NFKC', str(title or '')).casefold()
                         if char.isalnum())
    timestamp = _timestamp(start)
    if not normalized or not timestamp:
        return None
    return timestamp, hashlib.sha256(normalized.encode('utf-8')).hexdigest()[:16]


def resolve_archive_program(client, channel_id, day, page, program_id,
                            start=None, name_hash=None, sleep_fn=time.sleep):
    """Return the restored EPG row and the page on which it was found."""
    cid, day, pid = valid_id(channel_id), valid_day(day), valid_id(program_id)
    if not 1 <= page <= 99:
        raise PortalError('invalid_guide')
    stable = start is not None or name_hash is not None
    if stable:
        if start is None or not isinstance(name_hash, str) or not HASH_RE.fullmatch(name_hash):
            raise PortalError('invalid_guide')
        start = _timestamp(start)
        if not start:
            raise PortalError('invalid_guide')
    pages = [page]
    if stable:
        pages.extend(candidate for candidate in range(1, MAX_ARCHIVE_SEARCH_PAGES + 1)
                     if candidate != page)
        pages = pages[:MAX_ARCHIVE_SEARCH_PAGES]
    for index, candidate_page in enumerate(pages):
        if index:
            sleep_fn(ARCHIVE_SEARCH_INTERVAL)
        rows = raw_programs(client.guide_page(cid, day, candidate_page))
        matches = {}
        for row in rows:
            try:
                current_id = valid_id(row.get('id'))
                if valid_id(row.get('ch_id')) != cid:
                    continue
            except PortalError:
                continue
            if stable:
                identity = archive_identity(row.get('name'), row.get('start_timestamp'))
                if identity is None or abs(identity[0] - start) > 600 or identity[1] != name_hash:
                    continue
            elif current_id != pid:
                continue
            matches[current_id] = row
        if len(matches) > 1:
            raise PortalError('archive_unavailable')
        if matches:
            return next(iter(matches.values())), candidate_page
    raise PortalError('archive_unavailable')


def next_archive_program(client, channel_id, day, page, program_id, stop,
                         now=None, sleep_fn=time.sleep):
    """Return the next row, its day and page, or None when caught up to live."""
    cid, day, pid = valid_id(channel_id), valid_day(day), valid_id(program_id)
    stop = _timestamp(stop)
    if not stop or not 1 <= page <= 99:
        raise PortalError('invalid_guide')
    now = time.time() if now is None else now
    if now < stop:
        return None

    last_day = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
    for request in range(MAX_ARCHIVE_SEARCH_PAGES):
        if request:
            sleep_fn(ARCHIVE_SEARCH_INTERVAL)
        reply = client.guide_page(cid, day, page)
        candidates = []
        for row in raw_programs(reply):
            start, end = _timestamp(row.get('start_timestamp')), _timestamp(row.get('stop_timestamp'))
            if str(row.get('ch_id')) != cid or not stop <= start < end:
                continue
            try:
                candidate_id = valid_id(row.get('id'))
            except PortalError:
                continue
            if candidate_id != pid:
                candidates.append((start, row))
        if candidates:
            start, row = min(candidates, key=lambda item: item[0])
            if start > now:
                return None
            if is_playable(row, now):
                return row, day, page
            break
        _, has_next = guide_page(reply, cid, page)
        if has_next:
            if page == 99:
                break
            page += 1
        elif day != last_day:
            day, page = last_day, 1
        else:
            break
    raise PortalError('archive_unavailable')


def guide_page(reply, channel_id, page):
    channel_id = valid_id(channel_id)
    if not 1 <= page <= 99:
        raise PortalError('invalid_guide')
    items = []
    for row in raw_programs(reply):
        try:
            program_id = valid_id(row.get('id'))
            if valid_id(row.get('ch_id')) != channel_id:
                continue
        except PortalError:
            continue
        start, stop = _timestamp(row.get('start_timestamp')), _timestamp(row.get('stop_timestamp'))
        items.append({'id': program_id, 'title': _label(row.get('name')),
                      'description': _label(row.get('descr'), 500),
                      'start': start, 'stop': stop,
                      'start_time': _time(row, 't_time', start),
                      'stop_time': _time(row, 't_time_to', stop),
                      'archived': is_archived(row),
                      'playable': is_playable(row)})
    try:
        total = int(reply.get('total_items'))
        per_page = int(reply.get('max_page_items'))
        has_next = total > page * per_page if per_page > 0 else len(items) >= 10
    except (TypeError, ValueError, OverflowError):
        has_next = len(items) >= 10
    return items, has_next


def archive_command(row, channel_id, program_id, now=None):
    channel_id, program_id = valid_id(channel_id), valid_id(program_id)
    if not isinstance(row, dict) or not is_playable(row, now):
        raise PortalError('archive_unavailable')
    if valid_id(row.get('ch_id')) != channel_id or valid_id(row.get('id')) != program_id:
        raise PortalError('archive_unavailable')
    # A provider-supplied command could point at another programme. The
    # archive command validated against this account uses the checked ID.
    return 'auto /media/{}.mpg'.format(program_id)
