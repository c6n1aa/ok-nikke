from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from enum import Enum, auto

from src.game_time import day_reset_time

logger = logging.getLogger(__name__)

CALENDAR_URL = "https://api.blablalink.com/api/ugc/direct/standalonesite/Dynamics/GetCalendarDetail"
CDN_BASE = "https://sg-tools-cdn.blablalink.com"
USER_AGENT = "ok-nikke/1.0"
EVENT_CATEGORY = "version_event"
EVENT_TYPES = ("StoryEvent", "FieldHubEvent")
STATUS_CATEGORIES = ("version_event", "raid", "arena")
SNAPSHOT_NAME = "calendar.json"
EXPIRE_NOTIFY_SECONDS = 24 * 3600
FRESH_TTL_SECONDS = 30 * 60
BANNER_KEY_PREFIX = "EVENT_BANNER_"
ATTEMPTS = 3
RETRY_DELAY = 0.8
BUNDLED_DIR = os.path.join("assets", "event_banner")
CACHE_DIR = os.path.join("cache", "event_banner")
LARGE_PRIMES = (224737, 1000639, 2654435761, 2654435769, 1000621, 4294967291)


@dataclass(frozen=True)
class CalendarEvent:
    key: str
    name: str
    category: str
    event_type: str
    start_time: int
    end_time: int
    url: str

    @property
    def display_name(self):
        return strip_banner_prefix(self.key)


class WindowState(Enum):
    UNKNOWN = auto()
    OPEN = auto()
    LATER_TODAY = auto()
    CLOSED = auto()


@dataclass(frozen=True)
class CalendarSnapshot:
    """fetched_at 为 0 时仅有离线数据，不能据此判定活动已结束。"""

    fetched_at: int
    events: tuple
    status: dict

    def is_fresh(self, ttl_seconds=FRESH_TTL_SECONDS, now=None):
        if not self.fetched_at:
            return False
        now = time.time() if now is None else now
        return self.fetched_at >= day_reset_time(now) and (now - self.fetched_at) < ttl_seconds

    def is_current_game_day(self, now=None):
        if not self.fetched_at:
            return False
        now = time.time() if now is None else now
        return self.fetched_at >= day_reset_time(now)

    def status_of(self, category):
        return list(self.status.get(category) or [])

    def _status_periods(self, event_type, *, prefix=False):
        for items in self.status.values():
            if not isinstance(items, (list, tuple)):
                continue
            for item in items:
                if not isinstance(item, dict):
                    continue
                kind = str(item.get("type") or "")
                if not (kind.startswith(event_type) if prefix else kind == event_type):
                    continue
                try:
                    start, end = int(item["start_time"]), int(item["end_time"])
                except (KeyError, TypeError, ValueError, OverflowError):
                    yield kind, None
                    continue
                yield kind, (start, end) if start <= end else None

    def status_window(self, event_type):
        return next((period for _, period in self._status_periods(event_type) if period), None)

    def status_windows(self, event_type_prefix):
        return [period for _, period in self._status_periods(event_type_prefix, prefix=True) if period]

    def status_window_type(self, event_type_prefix, now=None):
        now = time.time() if now is None else now
        for kind, period in self._status_periods(event_type_prefix, prefix=True):
            if period and period[0] <= now <= period[1]:
                return kind
        return None

    def window_state(self, event_type, *, prefix=False, now=None) -> WindowState:
        now = time.time() if now is None else now
        reset = day_reset_time(now) + 24 * 3600
        state = WindowState.CLOSED
        for _, period in self._status_periods(event_type, prefix=prefix):
            if period is None:
                if state == WindowState.CLOSED:
                    state = WindowState.UNKNOWN
                continue
            start, end = period
            if start <= now <= end:
                return WindowState.OPEN
            if now < start < reset:
                state = WindowState.LATER_TODAY
        return state

    def pick_events(self, count=1, now=None, *, started_only=False):
        now = time.time() if now is None else now
        ordered = sorted((event for event in self.events
                          if (not event.end_time or event.end_time > now)
                          and (not started_only or event.start_time <= now)),
                         key=lambda event: -event.start_time)
        return ordered if count is None else ordered[:max(0, count)]


def _djb2_signed(text, seed):
    value = seed
    for char in text:
        value = (value * 33 + ord(char)) & 0xFFFFFFFF
    if value >= 0x80000000:
        value -= 0x100000000
    return value


def _two_letter(text, mod):
    result = _djb2_signed(text, mod) % mod
    return chr(97 + (result // 26) % 26) + chr(97 + result % 26)


def _two_number(text, mod):
    result = _djb2_signed(text, mod) % mod % 99
    return f"{result:02d}"


def obfuscate_path(path):
    segments = [s for s in path.split('/') if s]
    out = []
    for index, segment in enumerate(segments):
        if index == len(segments) - 1:
            _, _, extension = segment.rpartition('.')
            out.append(hashlib.md5(path.encode()).hexdigest() + '.' + extension)
        else:
            out.append(f"{_two_letter(path, LARGE_PRIMES[index])}-{_two_number(path, LARGE_PRIMES[index])}")
    return '/'.join(out)


def banner_url(key, event_type='', extension='png'):
    if event_type == 'SeasonPass':
        sub_path = f"icon/Logo/pass/{key}.{extension}"
    else:
        sub_path = f"schedule/banner/{key}.{extension}"
    return f"{CDN_BASE}/{obfuscate_path(sub_path)}"


def fetch_calendar(timeout=10.0, attempts=1):
    last_error = None
    for attempt in range(1, max(1, int(attempts)) + 1):
        request = urllib.request.Request(
            CALENDAR_URL,
            data=b"{}",
            headers={"Content-Type": "application/json", "User-Agent": USER_AGENT,
                     "Origin": "https://www.blablalink.com"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            if 400 <= error.code < 500:
                logger.warning(f'日历接口返回 HTTP {error.code}，不再重试')
                raise
            last_error = error
        except Exception as error:
            last_error = error
        if attempt < attempts:
            time.sleep(RETRY_DELAY)
    raise last_error if last_error is not None else RuntimeError('日历接口请求失败')


def strip_banner_prefix(key):
    text = str(key or '')
    return text[len(BANNER_KEY_PREFIX):] if text.upper().startswith(BANNER_KEY_PREFIX) else text


def parse_events(calendar):
    events = []
    seen = set()
    node = ((calendar or {}).get("data") or {}).get(EVENT_CATEGORY)
    if not isinstance(node, dict):
        return events
    for item in node.get("items") or []:
        event_type = item.get("type") or ""
        if event_type not in EVENT_TYPES:
            continue
        key = (item.get("banner") or "").strip()
        if not key or key in seen:
            continue
        seen.add(key)
        events.append(CalendarEvent(
            key=key,
            name=item.get("name") or key,
            category=EVENT_CATEGORY,
            event_type=event_type,
            start_time=int(item.get("start_time") or 0),
            end_time=int(item.get("end_time") or 0),
            url=banner_url(key, event_type),
        ))
    return events


def download_banner(url, path, timeout=20.0, attempts=1):
    for attempt in range(1, max(1, int(attempts)) + 1):
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                data = response.read()
            if data[:8] != b"\x89PNG\r\n\x1a\n":
                return False
            with open(path, "wb") as file:
                file.write(data)
            return True
        except urllib.error.HTTPError as error:
            if 400 <= error.code < 500:
                logger.warning(f'CDN 返回 HTTP {error.code}，不再重试：{url}')
                return False
            if attempt < attempts:
                time.sleep(RETRY_DELAY)
        except Exception:
            if attempt < attempts:
                time.sleep(RETRY_DELAY)
    return False


def cache_path(url, cache_dir=CACHE_DIR):
    return os.path.join(cache_dir, hashlib.md5(url.encode()).hexdigest() + '.png')


def local_banner_path(key='', url='', cache_dir=CACHE_DIR, bundled_dir=BUNDLED_DIR):
    """供任务匹配时读取本地素材，联网更新由 refresh() 负责。"""
    if url:
        cached = cache_path(url, cache_dir)
        if os.path.exists(cached):
            return cached
    if key:
        bundled = os.path.join(bundled_dir, key + '.png')
        if os.path.exists(bundled):
            return bundled
    return None


def bundled_keys(bundled_dir=BUNDLED_DIR):
    if not os.path.isdir(bundled_dir):
        return []
    return sorted(name[:-4] for name in os.listdir(bundled_dir) if name.lower().endswith('.png'))


def prune_expired_events(events, now=None):
    if now is None:
        now = time.time()
    return [event for event in events if not event.end_time or event.end_time > now]


def expiring_events(events, within_seconds=EXPIRE_NOTIFY_SECONDS, now=None):
    if now is None:
        now = time.time()
    deadline = now + max(0, within_seconds)
    return [event for event in events
            if event.end_time and event.end_time > now and event.end_time <= deadline]


def _remove_quiet(path):
    try:
        os.remove(path)
    except OSError:
        pass


_CACHE_PNG_PATTERN = re.compile(r"^[0-9a-f]{32}\.png$", re.IGNORECASE)


def _is_cache_banner(name):
    return bool(_CACHE_PNG_PATTERN.match(name))


def prune_cache(keep_urls, cache_dir=CACHE_DIR):
    if not os.path.isdir(cache_dir):
        return []
    keep = {os.path.basename(cache_path(url, cache_dir)) for url in keep_urls}
    removed = []
    for name in sorted(os.listdir(cache_dir)):
        if not _is_cache_banner(name) or name in keep:
            continue
        path = os.path.join(cache_dir, name)
        if os.path.isfile(path):
            _remove_quiet(path)
            removed.append(name)
    return removed


def ensure_cached(event_or_url, cache_dir=CACHE_DIR, bundled_dir=BUNDLED_DIR, timeout=20.0, attempts=1):
    is_event = isinstance(event_or_url, CalendarEvent)
    url = event_or_url.url if is_event else str(event_or_url)
    key = event_or_url.key if is_event else ''
    path = local_banner_path(key, url, cache_dir, bundled_dir)
    if path:
        return path
    os.makedirs(cache_dir, exist_ok=True)
    path = cache_path(url, cache_dir)
    if download_banner(url, path, timeout=timeout, attempts=attempts):
        return path
    if os.path.exists(path):
        os.remove(path)
    return None


def parse_status(calendar):
    status = {}
    data = (calendar or {}).get("data") or {}
    for category in STATUS_CATEGORIES:
        node = data.get(category)
        if not isinstance(node, dict):
            continue
        items = []
        for item in node.get("items") or []:
            if not isinstance(item, dict):
                continue
            items.append({key: value for key, value in item.items()
                          if value is None or isinstance(value, (str, int, float, bool))})
        if items:
            status[category] = items
    return status


def snapshot_to_dict(snapshot):
    return {
        "fetched_at": snapshot.fetched_at,
        "events": [asdict(event) for event in snapshot.events],
        "status": snapshot.status,
    }


def snapshot_from_dict(data):
    if not isinstance(data, dict):
        return None
    events = []
    for item in data.get("events") or []:
        if not isinstance(item, dict) or not item.get("key"):
            continue
        events.append(CalendarEvent(
            key=str(item["key"]),
            name=str(item.get("name") or item["key"]),
            category=str(item.get("category") or ""),
            event_type=str(item.get("event_type") or ""),
            start_time=int(item.get("start_time") or 0),
            end_time=int(item.get("end_time") or 0),
            url=str(item.get("url") or ""),
        ))
    raw_status = data.get("status")
    status = raw_status if isinstance(raw_status, dict) else {}
    return CalendarSnapshot(fetched_at=int(data.get("fetched_at") or 0), events=tuple(events), status=status)


def snapshot_path(cache_dir=CACHE_DIR):
    return os.path.join(cache_dir, SNAPSHOT_NAME)


def save_snapshot(snapshot, cache_dir=CACHE_DIR):
    path = snapshot_path(cache_dir)
    os.makedirs(cache_dir, exist_ok=True)
    temp_path = path + ".tmp"
    with open(temp_path, "w", encoding="utf-8") as file:
        json.dump(snapshot_to_dict(snapshot), file, ensure_ascii=False, indent=2)
    os.replace(temp_path, path)
    return path


def load_snapshot(cache_dir=CACHE_DIR):
    try:
        with open(snapshot_path(cache_dir), encoding="utf-8") as file:
            return snapshot_from_dict(json.load(file))
    except Exception:
        return None


def refresh(timeout=5.0, download_timeout=10.0, attempts=ATTEMPTS,
            cache_dir=CACHE_DIR, bundled_dir=BUNDLED_DIR):
    try:
        calendar = fetch_calendar(timeout=timeout, attempts=attempts)
    except Exception:
        calendar = None
    parsed = parse_events(calendar) if calendar else []
    events = prune_expired_events(parsed)
    if calendar and len(events) < len(parsed):
        logger.debug(f'剔除已过期活动 {len(parsed) - len(events)} 个，不下载其活动图')
    ready = []
    for event in events:
        if ensure_cached(event, cache_dir=cache_dir, bundled_dir=bundled_dir,
                         timeout=download_timeout, attempts=attempts):
            ready.append(event)
    if not calendar:
        for key in bundled_keys(bundled_dir):
            ready.append(CalendarEvent(key=key, name=key, category='bundled', event_type='',
                                       start_time=0, end_time=0, url=''))
    snapshot = CalendarSnapshot(fetched_at=int(time.time()) if calendar else 0,
                                events=tuple(ready), status=parse_status(calendar) if calendar else {})
    if calendar:
        save_snapshot(snapshot, cache_dir)
        removed = prune_cache([event.url for event in events], cache_dir)
        if removed:
            logger.debug(f'清理非当期/已过期活动图 {len(removed)} 张：{", ".join(removed)}')
    return snapshot


def prepare(timeout=5.0, download_timeout=10.0, attempts=ATTEMPTS,
            cache_dir=CACHE_DIR, bundled_dir=BUNDLED_DIR):
    snapshot = refresh(timeout=timeout, download_timeout=download_timeout, attempts=attempts,
                       cache_dir=cache_dir, bundled_dir=bundled_dir)
    return list(snapshot.events)
