# pyright: reportOptionalMemberAccess=false
import datetime
import hashlib
import os
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from ok.test.TaskTestCase import TaskTestCase

from scripts import build_event_assets
from src import event_banner, event_calendar, game_time, resolution
from src import globals as app_globals
from src.tasks.HarvestTask import HarvestTask
from tests.support.offline import config

EVENT_LIST = 'tests/images/event_list.png'
BANNER = 'tests/images/event_banner_great_villain_union.png'
NOT_IN_LIST = 'tests/images/tribe_tower.png'
ROW_AT_1440 = (1355, 879)
ROW_AT_720 = (677, 440)
PANEL_AT_1440 = (881, 286, 799, 1038)
TOLERANCE = 2


class TestEventCalendarPureFunctions(unittest.TestCase):
    @staticmethod
    def _banner():
        image = cv2.imread(BANNER)
        assert image is not None, f'banner fixture missing: {BANNER}'
        return image

    def test_row_width_scales_with_resolution(self):
        self.assertAlmostEqual(749.0, event_banner.row_width(2560, 1440), places=3)
        self.assertAlmostEqual(374.5, event_banner.row_width(1280, 720), places=3)

    def test_row_width_is_zero_without_resolution(self):
        self.assertEqual(0, resolution.screen_scale(0, 0))
        self.assertEqual(0, resolution.screen_scale(None, None))

    def test_build_row_template_size_and_linear_scaling(self):
        banner = self._banner()
        template = event_banner.build_row_template(banner, 749)
        self.assertEqual((175, 262), template.shape[:2])
        doubled = event_banner.build_row_template(banner, 1498)
        self.assertEqual((349, 525), doubled.shape[:2])

    def test_subject_height_fits_last_row_visible_part(self):
        self.assertLessEqual(event_banner.SUBJECT[3], 0.70)

    def test_build_row_template_keeps_bgr_channels(self):
        self.assertEqual(3, event_banner.build_row_template(self._banner(), 749).shape[2])

    def test_build_row_template_rejects_invalid_input(self):
        with self.assertRaises(ValueError):
            event_banner.build_row_template(None, 749)
        with self.assertRaises(ValueError):
            event_banner.build_row_template(np.zeros((10, 10), dtype=np.uint8), 749)

    def test_parse_events_keeps_only_big_version_events(self):
        calendar = {'data': {
            'version_event': {'items': [
                {'banner': 'EVENT_BANNER_STORY', 'name': '剧情活动', 'type': 'StoryEvent',
                 'start_time': '1690000000', 'end_time': '1700000000'},
                {'banner': 'EVENT_BANNER_LOGIN', 'name': '登录活动', 'type': 'LoginEvent'},
                {'banner': 'EVENT_BANNER_STORY', 'name': '重复的同图条目', 'type': 'StoryEvent'},
                {'name': '没有活动图的条目', 'type': 'StoryEvent'},
                {'banner': 'EVENT_BANNER_FIELDHUB', 'name': 'FIELD HUB 版大活动', 'type': 'FieldHubEvent',
                 'start_time': '1690000100', 'end_time': '1700000100'},
            ]},
            'character_gacha': {'items': [
                {'banner': 'EVENT_BANNER_GACHA', 'name': '招募', 'type': 'PickupGachaEvent'},
            ]},
        }}
        events = event_calendar.parse_events(calendar)
        self.assertEqual(['EVENT_BANNER_STORY', 'EVENT_BANNER_FIELDHUB'], [e.key for e in events])
        self.assertEqual('version_event', events[0].category)
        self.assertEqual('StoryEvent', events[0].event_type)
        self.assertEqual(1690000000, events[0].start_time)
        self.assertEqual(1700000000, events[0].end_time)
        self.assertEqual('剧情活动', events[0].name)
        self.assertEqual('STORY', events[0].display_name)
        self.assertEqual('FieldHubEvent', events[1].event_type)
        self.assertEqual('FIELDHUB', events[1].display_name)
        self.assertEqual(event_calendar.banner_url('EVENT_BANNER_STORY', 'StoryEvent'), events[0].url)
        self.assertEqual(event_calendar.banner_url('EVENT_BANNER_FIELDHUB', 'FieldHubEvent'), events[1].url)

    def test_parse_events_tolerates_empty_payload(self):
        self.assertEqual([], event_calendar.parse_events(None))
        self.assertEqual([], event_calendar.parse_events({}))
        self.assertEqual([], event_calendar.parse_events({'data': {'version_event': None}}))
        self.assertEqual([], event_calendar.parse_events({'data': {'version_event': {'items': []}}}))

    def test_strip_banner_prefix(self):
        self.assertEqual('GREATVILLAINUNION', event_calendar.strip_banner_prefix('EVENT_BANNER_GREATVILLAINUNION'))
        self.assertEqual('greatvillainunion', event_calendar.strip_banner_prefix('event_banner_greatvillainunion'))
        self.assertEqual('', event_calendar.strip_banner_prefix('EVENT_BANNER_'))
        self.assertEqual('EVENT_BANNER', event_calendar.strip_banner_prefix('EVENT_BANNER'))
        self.assertEqual('OTHER_KEY', event_calendar.strip_banner_prefix('OTHER_KEY'))
        self.assertEqual('', event_calendar.strip_banner_prefix(''))

    def test_fetch_calendar_does_not_retry_on_4xx(self):
        error = urllib.error.HTTPError(event_calendar.CALENDAR_URL, 403, 'Forbidden', None, None)
        with patch.object(event_calendar.urllib.request, 'urlopen', side_effect=error) as opener, \
                patch.object(event_calendar, 'RETRY_DELAY', 0):
            with self.assertRaises(urllib.error.HTTPError):
                event_calendar.fetch_calendar(attempts=3)
        self.assertEqual(1, opener.call_count)

    def test_fetch_calendar_retries_on_5xx(self):
        error = urllib.error.HTTPError(event_calendar.CALENDAR_URL, 502, 'Bad Gateway', None, None)
        with patch.object(event_calendar.urllib.request, 'urlopen', side_effect=error) as opener, \
                patch.object(event_calendar, 'RETRY_DELAY', 0):
            with self.assertRaises(urllib.error.HTTPError):
                event_calendar.fetch_calendar(attempts=3)
        self.assertEqual(3, opener.call_count)

    def test_fetch_calendar_retries_then_raises(self):
        with patch.object(event_calendar.urllib.request, 'urlopen', side_effect=OSError('模拟断网')) as opener, \
                patch.object(event_calendar, 'RETRY_DELAY', 0):
            with self.assertRaises(OSError):
                event_calendar.fetch_calendar(attempts=3)
        self.assertEqual(3, opener.call_count)

    def test_download_banner_does_not_retry_on_4xx(self):
        url = 'https://sg-tools-cdn.invalid/a.png'
        error = urllib.error.HTTPError(url, 404, 'Not Found', None, None)
        with patch.object(event_calendar.urllib.request, 'urlopen', side_effect=error) as opener, \
                patch.object(event_calendar, 'RETRY_DELAY', 0):
            with tempfile.TemporaryDirectory() as tmp:
                result = event_calendar.download_banner(url, os.path.join(tmp, 'a.png'), attempts=3)
        self.assertFalse(result)
        self.assertEqual(1, opener.call_count)

    def test_download_banner_retries_on_5xx(self):
        url = 'https://sg-tools-cdn.invalid/a.png'
        error = urllib.error.HTTPError(url, 503, 'Service Unavailable', None, None)
        with patch.object(event_calendar.urllib.request, 'urlopen', side_effect=error) as opener, \
                patch.object(event_calendar, 'RETRY_DELAY', 0):
            with tempfile.TemporaryDirectory() as tmp:
                result = event_calendar.download_banner(url, os.path.join(tmp, 'a.png'), attempts=3)
        self.assertFalse(result)
        self.assertEqual(3, opener.call_count)

    def test_download_banner_retries_then_fails(self):
        with patch.object(event_calendar.urllib.request, 'urlopen', side_effect=OSError('模拟断网')) as opener, \
                patch.object(event_calendar, 'RETRY_DELAY', 0):
            with tempfile.TemporaryDirectory() as tmp:
                result = event_calendar.download_banner('https://example.invalid/a.png',
                                                      os.path.join(tmp, 'a.png'), attempts=3)
        self.assertFalse(result)
        self.assertEqual(3, opener.call_count)

    def test_banner_url_is_deterministic_and_path_shaped(self):
        base = len(event_calendar.CDN_BASE) + 1
        url = event_calendar.banner_url('EVENT_BANNER_X')
        self.assertTrue(url.startswith(event_calendar.CDN_BASE + '/'))
        self.assertTrue(url.endswith('.png'))
        self.assertEqual(url, event_calendar.banner_url('EVENT_BANNER_X'))
        self.assertNotEqual(url, event_calendar.banner_url('EVENT_BANNER_Y'))
        self.assertEqual(3, len(url[base:].split('/')))
        pass_url = event_calendar.banner_url('EVENT_BANNER_X', 'SeasonPass')
        self.assertEqual(4, len(pass_url[base:].split('/')))

    def test_ensure_cached_returns_existing_file_without_download(self):
        with tempfile.TemporaryDirectory() as cache_dir:
            url = 'https://example.invalid/event.png'
            path = os.path.join(cache_dir, hashlib.md5(url.encode()).hexdigest() + '.png')
            with open(path, 'wb') as file:
                file.write(b'cached')
            with patch.object(event_calendar, 'download_banner') as download:
                self.assertEqual(path, event_calendar.ensure_cached(url, cache_dir=cache_dir))
            download.assert_not_called()

    def test_ensure_cached_accepts_calendar_event(self):
        event = event_calendar.CalendarEvent(key='K', name='N', category='version_event', event_type='',
                                           start_time=0, end_time=0, url='https://example.invalid/k.png')
        with tempfile.TemporaryDirectory() as cache_dir:
            with patch.object(event_calendar, 'download_banner', return_value=False) as download:
                self.assertIsNone(event_calendar.ensure_cached(event, cache_dir=cache_dir))
            download.assert_called_once()

    def test_ensure_cached_discards_partial_file_on_failure(self):
        with tempfile.TemporaryDirectory() as cache_dir:
            def fake_download(url, path, timeout=0, attempts=1):
                with open(path, 'wb') as file:
                    file.write(b'partial')
                return False

            with patch.object(event_calendar, 'download_banner', side_effect=fake_download):
                self.assertIsNone(event_calendar.ensure_cached('https://example.invalid/x.png', cache_dir=cache_dir))
            self.assertEqual([], os.listdir(cache_dir))

    def test_ensure_cached_returns_path_after_successful_download(self):
        with tempfile.TemporaryDirectory() as cache_dir:
            def fake_download(url, path, timeout=0, attempts=1):
                with open(path, 'wb') as file:
                    file.write(b'\x89PNG\r\n\x1a\n')
                return True

            with patch.object(event_calendar, 'download_banner', side_effect=fake_download) as download:
                path = event_calendar.ensure_cached('https://example.invalid/y.png', cache_dir=cache_dir)
            download.assert_called_once()
            self.assertTrue(os.path.exists(path))


class TestEventCalendarOfflineFallback(unittest.TestCase):
    @staticmethod
    def _touch(path):
        with open(path, 'wb') as file:
            file.write(b'x')
        return path

    @staticmethod
    def _event(key='EVENT_BANNER_X'):
        return event_calendar.CalendarEvent(key=key, name=key, category='version_event', event_type='',
                                          start_time=0, end_time=0,
                                          url=f'https://example.invalid/{key}.png')

    def test_local_banner_path_prefers_cache_over_bundled(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = os.path.join(tmp, 'cache')
            bundled_dir = os.path.join(tmp, 'bundled')
            os.makedirs(cache_dir)
            os.makedirs(bundled_dir)
            url = 'https://example.invalid/event.png'
            cached = self._touch(os.path.join(cache_dir, hashlib.md5(url.encode()).hexdigest() + '.png'))
            bundled = self._touch(os.path.join(bundled_dir, 'EVENT_BANNER_X.png'))
            self.assertEqual(cached, event_calendar.local_banner_path('EVENT_BANNER_X', url, cache_dir, bundled_dir))
            os.remove(cached)
            self.assertEqual(bundled, event_calendar.local_banner_path('EVENT_BANNER_X', url, cache_dir, bundled_dir))
            self.assertIsNone(event_calendar.local_banner_path('', url, cache_dir, bundled_dir))

    def test_bundled_keys_lists_png_stems_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual([], event_calendar.bundled_keys(tmp))
            self.assertEqual([], event_calendar.bundled_keys(os.path.join(tmp, 'nope')))
            for name in ('B.png', 'a.png', 'note.txt'):
                self._touch(os.path.join(tmp, name))
            self.assertEqual(['B', 'a'], event_calendar.bundled_keys(tmp))

    def test_ensure_cached_uses_bundled_pack_without_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundled_dir = os.path.join(tmp, 'bundled')
            os.makedirs(bundled_dir)
            bundled = self._touch(os.path.join(bundled_dir, 'EVENT_BANNER_X.png'))
            with patch.object(event_calendar, 'download_banner') as download:
                path = event_calendar.ensure_cached(self._event(), cache_dir=os.path.join(tmp, 'cache'),
                                                  bundled_dir=bundled_dir)
            self.assertEqual(bundled, path)
            download.assert_not_called()

    def test_prepare_falls_back_to_bundled_pack_when_calendar_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundled_dir = os.path.join(tmp, 'bundled')
            os.makedirs(bundled_dir)
            for key in ('EVENT_BANNER_X', 'EVENT_BANNER_Y'):
                self._touch(os.path.join(bundled_dir, key + '.png'))
            with patch.object(event_calendar, 'fetch_calendar', side_effect=OSError('模拟接口不可达')):
                events = event_calendar.prepare(cache_dir=os.path.join(tmp, 'cache'), bundled_dir=bundled_dir,
                                              attempts=1)
        self.assertEqual(['EVENT_BANNER_X', 'EVENT_BANNER_Y'], [e.key for e in events])
        self.assertTrue(all(e.category == 'bundled' for e in events))

    def test_prepare_online_drops_bundled_only_events(self):
        calendar = {'data': {'version_event': {'items': [
            {'banner': 'EVENT_BANNER_X', 'name': '线上活动名', 'type': 'StoryEvent'}]}}}
        with tempfile.TemporaryDirectory() as tmp:
            bundled_dir = os.path.join(tmp, 'bundled')
            os.makedirs(bundled_dir)
            for key in ('EVENT_BANNER_X', 'EVENT_BANNER_Y'):
                self._touch(os.path.join(bundled_dir, key + '.png'))
            with patch.object(event_calendar, 'fetch_calendar', return_value=calendar):
                events = event_calendar.prepare(cache_dir=os.path.join(tmp, 'cache'), bundled_dir=bundled_dir)
        self.assertEqual(['EVENT_BANNER_X'], [e.key for e in events])
        self.assertEqual('线上活动名', events[0].name)
        self.assertEqual('X', events[0].display_name)
        self.assertEqual('version_event', events[0].category)

    def test_prepare_drops_events_whose_image_is_unavailable(self):
        calendar = {'data': {'version_event': {'items': [
            {'banner': 'EVENT_BANNER_MISSING', 'name': 'M', 'type': 'StoryEvent'}]}}}
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(event_calendar, 'fetch_calendar', return_value=calendar), \
                    patch.object(event_calendar, 'download_banner', return_value=False):
                events = event_calendar.prepare(cache_dir=os.path.join(tmp, 'cache'),
                                              bundled_dir=os.path.join(tmp, 'bundled'), attempts=1)
        self.assertEqual([], events)

    def test_prepare_ignores_non_story_events(self):
        calendar = {'data': {
            'version_event': {'items': [{'banner': 'EVENT_BANNER_LOGIN', 'name': '登录', 'type': 'LoginEvent'}]},
            'character_gacha': {'items': [{'banner': 'EVENT_BANNER_GACHA', 'name': '招募'}]},
        }}
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(event_calendar, 'fetch_calendar', return_value=calendar), \
                    patch.object(event_calendar, 'download_banner') as download:
                events = event_calendar.prepare(cache_dir=os.path.join(tmp, 'cache'),
                                              bundled_dir=os.path.join(tmp, 'bundled'), attempts=1)
        self.assertEqual([], events)
        download.assert_not_called()


class TestEventCalendarSnapshot(unittest.TestCase):
    @staticmethod
    def _calendar():
        return {'data': {
            'version_event': {'items': [
                {'banner': 'EVENT_BANNER_STORY', 'name': 'No Caller ID', 'type': 'StoryEvent',
                 'start_time': '1788404400', 'end_time': '1789588799', 'rewards': [{'name': 'x'}]},
                {'banner': 'EVENT_BANNER_DAILY_LOGIN_52', 'name': 'Daily Login Event', 'type': 'LoginEvent'},
            ]},
            'raid': {'items': [{'name': 'Coordinated Operation', 'type': 'CooperationEvent',
                                'start_time': '1789095600', 'end_time': '1789311599'}]},
            'arena': {'items': [{'name': 'Champion Arena', 'type': 'ArenaChampionSeason',
                                 'start_time': '1789005600', 'end_time': '1789743599',
                                 'next_start_time': '1790215200', 'next_end_time': '1790953199'}]},
        }}

    @staticmethod
    def _fake_download(size=(100, 300)):
        def fake(url, path, timeout=0, attempts=1):
            cv2.imwrite(path, np.zeros((size[0], size[1], 3), np.uint8))
            return True
        return fake

    @staticmethod
    def _event(key='EVENT_BANNER_STORY', start_time=0, end_time=0):
        return event_calendar.CalendarEvent(key=key, name=key, category='version_event',
                                            event_type='StoryEvent', start_time=start_time, end_time=end_time,
                                            url=f'https://example.invalid/{key}.png')

    def test_parse_status_keeps_scalars_and_drops_rewards(self):
        status = event_calendar.parse_status(self._calendar())
        self.assertEqual(['version_event', 'raid', 'arena'], list(status.keys()))
        story = status['version_event'][0]
        self.assertEqual('No Caller ID', story['name'])
        self.assertEqual('StoryEvent', story['type'])
        self.assertNotIn('rewards', story)
        self.assertEqual(2, len(status['version_event']))
        self.assertEqual('1790215200', status['arena'][0]['next_start_time'])

    def test_parse_status_skips_missing_categories(self):
        self.assertEqual({}, event_calendar.parse_status(None))
        self.assertEqual({}, event_calendar.parse_status({'data': {'raid': None}}))
        self.assertEqual({'raid': [{'name': 'Coop'}]},
                         event_calendar.parse_status({'data': {'raid': {'items': [{'name': 'Coop'}]}}}))

    def test_snapshot_roundtrip_and_helpers(self):
        event = self._event('EVENT_BANNER_STORY')
        snapshot = event_calendar.CalendarSnapshot(fetched_at=int(time.time()),
                                                 events=(event,),
                                                 status={'raid': [{'name': 'Coop'}]})
        with tempfile.TemporaryDirectory() as cache_dir:
            path = event_calendar.save_snapshot(snapshot, cache_dir)
            self.assertEqual(event_calendar.snapshot_path(cache_dir), path)
            loaded = event_calendar.load_snapshot(cache_dir)
        self.assertEqual(snapshot.events, loaded.events)
        self.assertEqual(snapshot.status, loaded.status)
        self.assertTrue(loaded.is_fresh(60, now=loaded.fetched_at))
        self.assertFalse(loaded.is_fresh(0, now=loaded.fetched_at))
        self.assertEqual([{'name': 'Coop'}], loaded.status_of('raid'))
        self.assertEqual([], loaded.status_of('arena'))

    def test_window_state_uses_game_day_and_all_matching_periods(self):
        reset = event_calendar.day_reset_time(1798286400)
        now = reset + 18 * 3600
        tomorrow = reset + 24 * 3600
        state = event_calendar.WindowState

        def item(start, end, kind='SoloRaid'):
            return {'type': kind, 'start_time': start, 'end_time': end}

        closed = item(now - 60, now - 1)
        later = item(tomorrow - 10, tomorrow + 50)
        for expected, entries in (
            (state.CLOSED, [closed, item(tomorrow, tomorrow + 60)]),
            (state.CLOSED, [item(now, now + 60, 'SoloRaidOther')]),
            (state.UNKNOWN, [item('bad', now), item(now + 1, now)]),
            (state.LATER_TODAY, [closed, later]),
            (state.OPEN, [later, closed, item(now, now + 10)]),
            (state.OPEN, [item(None, now), item(now - 10, now), later]),
        ):
            with self.subTest(entries=entries):
                snapshot = event_calendar.CalendarSnapshot(now, (), {'raid': entries})
                self.assertEqual(snapshot.window_state('SoloRaid', now=now), expected)

    def test_status_window_reads_string_times(self):
        snapshot = event_calendar.CalendarSnapshot(fetched_at=1, events=(), status={'raid': [
            {'name': 'Solo Raid', 'type': 'SoloRaid', 'start_time': '100', 'end_time': '200'},
            {'name': 'Coordinated Operation', 'type': 'CooperationEvent', 'start_time': '300', 'end_time': '400'}]})
        self.assertEqual((100, 200), snapshot.status_window('SoloRaid'))
        self.assertEqual((300, 400), snapshot.status_window('CooperationEvent'))

    def test_status_window_returns_none_when_unusable(self):
        snapshot = event_calendar.CalendarSnapshot(fetched_at=1, events=(), status={'raid': [
            {'type': 'SoloRaid', 'start_time': '100'},
            {'type': 'CooperationEvent', 'start_time': 'x', 'end_time': '200'}]})
        self.assertIsNone(snapshot.status_window('SoloRaid'))
        self.assertIsNone(snapshot.status_window('CooperationEvent'))
        self.assertIsNone(snapshot.status_window('ArenaChampionSeason'))
        empty = event_calendar.CalendarSnapshot(fetched_at=1, events=(), status={})
        self.assertIsNone(empty.status_window('SoloRaid'))
        broken = event_calendar.CalendarSnapshot(fetched_at=1, events=(), status={'raid': 'x'})
        self.assertIsNone(broken.status_window('SoloRaid'))

    def test_status_windows_matches_type_prefix(self):
        snapshot = event_calendar.CalendarSnapshot(fetched_at=1, events=(), status={'arena': [
            {'type': 'ArenaChampionSeason', 'start_time': '1', 'end_time': '2'},
            {'type': 'ArenaChampionBetting64', 'start_time': '100', 'end_time': '200'},
            {'type': 'ArenaChampionBetting32', 'start_time': '300', 'end_time': '400'},
            {'type': 'ArenaChampionBattle32', 'start_time': '500', 'end_time': '600'}]})
        self.assertEqual([(100, 200), (300, 400)], snapshot.status_windows('ArenaChampionBetting'))

    def test_status_windows_skips_unusable_items(self):
        snapshot = event_calendar.CalendarSnapshot(fetched_at=1, events=(), status={'arena': [
            {'type': 'ArenaChampionBetting64', 'start_time': '100'},
            {'type': 'ArenaChampionBetting32', 'start_time': 'x', 'end_time': '200'},
            'ArenaChampionBetting16',
            {'type': 'ArenaChampionBetting8', 'start_time': '300', 'end_time': '400'}]})
        self.assertEqual([(300, 400)], snapshot.status_windows('ArenaChampionBetting'))
        self.assertEqual([], snapshot.status_windows('ArenaChampionBattle'))
        self.assertEqual([], event_calendar.CalendarSnapshot(fetched_at=1, events=(), status={})
                         .status_windows('ArenaChampionBetting'))
        self.assertEqual([], event_calendar.CalendarSnapshot(fetched_at=1, events=(), status={'arena': 'x'})
                         .status_windows('ArenaChampionBetting'))

    def test_status_window_type_returns_type_containing_now(self):
        snapshot = event_calendar.CalendarSnapshot(fetched_at=1, events=(), status={'arena': [
            {'type': 'ArenaChampionBetting64', 'start_time': '100', 'end_time': '200'},
            {'type': 'ArenaChampionBetting32', 'start_time': '300', 'end_time': '400'}]})
        self.assertEqual('ArenaChampionBetting64', snapshot.status_window_type('ArenaChampionBetting', now=150))
        self.assertEqual('ArenaChampionBetting32', snapshot.status_window_type('ArenaChampionBetting', now=400))
        self.assertIsNone(snapshot.status_window_type('ArenaChampionBetting', now=250))
        self.assertIsNone(snapshot.status_window_type('ArenaChampionBattle', now=150))

    def test_status_window_type_skips_unusable_items(self):
        snapshot = event_calendar.CalendarSnapshot(fetched_at=1, events=(), status={'arena': [
            {'type': 'ArenaChampionBetting64', 'start_time': '100'},
            {'type': 'ArenaChampionBetting32', 'start_time': 'x', 'end_time': '400'},
            'ArenaChampionBetting16',
            {'type': 'ArenaChampionBetting8', 'start_time': '300', 'end_time': '400'}]})
        self.assertEqual('ArenaChampionBetting8', snapshot.status_window_type('ArenaChampionBetting', now=350))
        self.assertIsNone(event_calendar.CalendarSnapshot(fetched_at=1, events=(), status={})
                          .status_window_type('ArenaChampionBetting', now=350))
        self.assertIsNone(event_calendar.CalendarSnapshot(fetched_at=1, events=(), status={'arena': 'x'})
                          .status_window_type('ArenaChampionBetting', now=350))

    def test_load_snapshot_returns_none_when_missing_or_broken(self):
        with tempfile.TemporaryDirectory() as cache_dir:
            self.assertIsNone(event_calendar.load_snapshot(cache_dir))
            with open(event_calendar.snapshot_path(cache_dir), 'w', encoding='utf-8') as file:
                file.write('{ 这不是 JSON')
            self.assertIsNone(event_calendar.load_snapshot(cache_dir))
            self.assertIsNone(event_calendar.snapshot_from_dict(['不是 dict']))

    def test_refresh_writes_snapshot_and_caches_banner(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = os.path.join(tmp, 'cache')
            bundled_dir = os.path.join(tmp, 'bundled')
            with patch.object(event_calendar, 'fetch_calendar', return_value=self._calendar()), \
                    patch.object(event_calendar, 'download_banner', side_effect=self._fake_download()), \
                    patch.object(event_calendar.time, 'time', return_value=1789000000):
                snapshot = event_calendar.refresh(cache_dir=cache_dir, bundled_dir=bundled_dir)
                self.assertEqual(['EVENT_BANNER_STORY'], [event.key for event in snapshot.events])
                self.assertTrue(snapshot.is_fresh(60))
                self.assertTrue(os.path.exists(event_calendar.cache_path(snapshot.events[0].url, cache_dir)))
                self.assertEqual('No Caller ID', snapshot.events[0].name)
                self.assertEqual('STORY', snapshot.events[0].display_name)
            loaded = event_calendar.load_snapshot(cache_dir)
        self.assertEqual(['EVENT_BANNER_STORY'], [event.key for event in loaded.events])
        self.assertEqual('Champion Arena', loaded.status_of('arena')[0]['name'])
        self.assertEqual('Coordinated Operation', loaded.status_of('raid')[0]['name'])

    def test_refresh_downloads_field_hub_event_banner(self):
        calendar = {'data': {'version_event': {'items': [
            {'banner': 'EVENT_BANNER_FIELDHUB', 'name': 'FIELD HUB 版大活动', 'type': 'FieldHubEvent',
             'start_time': '1', 'end_time': '9999999999'},
        ]}}}
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = os.path.join(tmp, 'cache')
            with patch.object(event_calendar, 'fetch_calendar', return_value=calendar), \
                    patch.object(event_calendar, 'download_banner', side_effect=self._fake_download()) as dl:
                snapshot = event_calendar.refresh(cache_dir=cache_dir, bundled_dir=os.path.join(tmp, 'bundled'))
        self.assertEqual(['EVENT_BANNER_FIELDHUB'], [event.key for event in snapshot.events])
        self.assertEqual('FieldHubEvent', snapshot.events[0].event_type)
        dl.assert_called_once()

    def test_refresh_online_excludes_bundled_events_absent_from_api(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundled_dir = os.path.join(tmp, 'bundled')
            os.makedirs(bundled_dir)
            with open(os.path.join(bundled_dir, 'EVENT_BANNER_STALE.png'), 'w', encoding='utf-8') as file:
                file.write('x')
            with patch.object(event_calendar, 'fetch_calendar', return_value=self._calendar()), \
                    patch.object(event_calendar, 'download_banner', side_effect=self._fake_download()), \
                    patch.object(event_calendar.time, 'time', return_value=1789000000):
                snapshot = event_calendar.refresh(cache_dir=os.path.join(tmp, 'cache'), bundled_dir=bundled_dir)
        self.assertEqual(['EVENT_BANNER_STORY'], [event.key for event in snapshot.events])

    def test_refresh_degrades_silently_and_keeps_previous_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = os.path.join(tmp, 'cache')
            os.makedirs(cache_dir)
            previous = event_calendar.CalendarSnapshot(fetched_at=1700000000, events=(), status={'raid': [{'name': 'old'}]})
            event_calendar.save_snapshot(previous, cache_dir)
            path = Path(event_calendar.snapshot_path(cache_dir))
            before = path.read_bytes()
            with patch.object(event_calendar, 'fetch_calendar', side_effect=OSError('模拟断网')), \
                    patch.object(event_calendar, 'download_banner'):
                snapshot = event_calendar.refresh(cache_dir=cache_dir, bundled_dir=os.path.join(tmp, 'bundled'),
                                                attempts=1)
            after = path.read_bytes()
        self.assertEqual(0, snapshot.fetched_at)
        self.assertEqual((), snapshot.events)
        self.assertEqual(before, after)

    def test_pick_events_orders_newest_first(self):
        events = tuple(self._event(key, start) for key, start in (('A', 100), ('B', 300), ('C', 200)))
        snapshot = event_calendar.CalendarSnapshot(fetched_at=1, events=events, status={})
        self.assertEqual(['B'], [event.key for event in snapshot.pick_events()])
        self.assertEqual(['B', 'C'], [event.key for event in snapshot.pick_events(2)])
        self.assertEqual(['B', 'C', 'A'], [event.key for event in snapshot.pick_events(None)])
        self.assertEqual([], snapshot.pick_events(0))
        self.assertEqual(['B', 'C', 'A'], [event.key for event in snapshot.pick_events(9)])

    def test_pick_events_keeps_api_order_on_ties_and_puts_missing_time_last(self):
        events = (self._event('BUNDLED', 0),
                  self._event('FIRST', 500),
                  self._event('SECOND', 500))
        snapshot = event_calendar.CalendarSnapshot(fetched_at=1, events=events, status={})
        self.assertEqual(['FIRST', 'SECOND'], [event.key for event in snapshot.pick_events(2)])
        self.assertEqual('BUNDLED', snapshot.pick_events(None)[-1].key)

    def test_pick_events_filters_expired_and_keeps_unknown(self):
        now = 1000
        events = tuple(self._event(key, start, end) for key, start, end in (
            ('NEW', 900, 2000),
            ('OLD', 300, 500),
            ('UNKNOWN', 0, 0),
        ))
        snapshot = event_calendar.CalendarSnapshot(fetched_at=1, events=events, status={})
        self.assertEqual(['NEW'], [event.key for event in snapshot.pick_events(1, now=now)])
        self.assertEqual(['NEW', 'UNKNOWN'], [event.key for event in snapshot.pick_events(None, now=now)])

    def test_expiring_events_picks_ending_within_window(self):
        now = 100000
        within = event_calendar.EXPIRE_NOTIFY_SECONDS
        events = tuple(self._event(key, 0, end) for key, end in (
            ('SOON', now + 3600),
            ('EDGE', now + within),
            ('LATER', now + within + 1),
            ('GONE', now - 1),
            ('UNKNOWN', 0),
        ))
        self.assertEqual(['SOON', 'EDGE'],
                         [event.key for event in event_calendar.expiring_events(events, now=now)])
        self.assertEqual([], event_calendar.expiring_events([], now=now))
        self.assertEqual([], event_calendar.expiring_events(events, within_seconds=0, now=now))

    def test_expiring_events_keeps_input_order(self):
        now = 100000
        events = (self._event('B', 0, now + 60), self._event('A', 0, now + 30))
        self.assertEqual(['B', 'A'],
                         [event.key for event in event_calendar.expiring_events(events, now=now)])

    def test_prune_cache_never_touches_non_banner_files(self):
        with tempfile.TemporaryDirectory() as cache_dir:
            keep_name = os.path.basename(event_calendar.cache_path('https://example.invalid/keep.png', cache_dir))
            kept_paths = []
            for name in (keep_name, 'manual_copy.png', 'banner.jpg', 'notes.txt', 'calendar.json'):
                path = os.path.join(cache_dir, name)
                with open(path, 'w', encoding='utf-8') as file:
                    file.write('x')
                kept_paths.append(path)
            dir_name = hashlib.md5(b'https://example.invalid/dir.png').hexdigest() + '.png'
            dir_path = os.path.join(cache_dir, dir_name)
            os.makedirs(dir_path)
            kept_paths.append(dir_path)
            removed = event_calendar.prune_cache(['https://example.invalid/keep.png'], cache_dir)
            self.assertEqual([], removed)
            for path in kept_paths:
                self.assertTrue(os.path.exists(path))

    def test_prune_cache_survives_failed_removal(self):
        with tempfile.TemporaryDirectory() as cache_dir:
            name = os.path.basename(event_calendar.cache_path('https://example.invalid/keep.png', cache_dir))
            with open(os.path.join(cache_dir, name), 'w', encoding='utf-8') as file:
                file.write('x')
            with patch.object(os, 'remove', side_effect=OSError('删除失败不应抛')):
                removed = event_calendar.prune_cache([], cache_dir)
            self.assertEqual([name], removed)

    def test_prune_cache_keeps_only_given_urls(self):
        with tempfile.TemporaryDirectory() as cache_dir:
            keep_name = os.path.basename(event_calendar.cache_path('https://example.invalid/keep.png', cache_dir))
            stale_names = sorted(
                os.path.basename(event_calendar.cache_path(f'https://example.invalid/stale{i}.png', cache_dir))
                for i in (1, 2))
            for name in (keep_name, *stale_names, 'calendar.json'):
                with open(os.path.join(cache_dir, name), 'w', encoding='utf-8') as file:
                    file.write('x')
            removed = event_calendar.prune_cache(['https://example.invalid/keep.png'], cache_dir)
            self.assertEqual(stale_names, removed)
            self.assertEqual(sorted([keep_name, 'calendar.json']), sorted(os.listdir(cache_dir)))

    def test_prune_cache_on_missing_dir_is_noop(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual([], event_calendar.prune_cache([], os.path.join(tmp, 'nope')))

    def test_refresh_prunes_previous_events_images(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = os.path.join(tmp, 'cache')
            os.makedirs(cache_dir)
            stale = event_calendar.cache_path('https://example.invalid/stale.png', cache_dir)
            with open(stale, 'w', encoding='utf-8') as file:
                file.write('x')
            with patch.object(event_calendar, 'fetch_calendar', return_value=self._calendar()), \
                    patch.object(event_calendar, 'download_banner', side_effect=self._fake_download()), \
                    patch.object(event_calendar.time, 'time', return_value=1789000000):
                snapshot = event_calendar.refresh(cache_dir=cache_dir, bundled_dir=os.path.join(tmp, 'bundled'))
            self.assertFalse(os.path.exists(stale))
            self.assertTrue(os.path.exists(event_calendar.cache_path(snapshot.events[0].url, cache_dir)))
            self.assertTrue(os.path.exists(event_calendar.snapshot_path(cache_dir)))

    def test_refresh_prunes_expired_cache_when_calendar_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = os.path.join(tmp, 'cache')
            os.makedirs(cache_dir)
            stale = event_calendar.cache_path('https://example.invalid/expired.png', cache_dir)
            with open(stale, 'w', encoding='utf-8') as file:
                file.write('x')
            calendar = {'data': {'version_event': {'items': [
                {'banner': 'EVENT_BANNER_STORY', 'name': 'No Caller ID', 'type': 'StoryEvent',
                 'start_time': '1788404400', 'end_time': '1789588799', 'rewards': [{'name': 'x'}]},
                {'banner': 'EVENT_BANNER_EXPIRED', 'name': 'Expired Story', 'type': 'StoryEvent',
                 'start_time': '1788404400', 'end_time': '1', 'rewards': [{'name': 'x'}]},
            ]}}}
            with patch.object(event_calendar, 'fetch_calendar', return_value=calendar), \
                    patch.object(event_calendar, 'download_banner', side_effect=self._fake_download()) as dl_mock, \
                    patch.object(event_calendar.time, 'time', return_value=2000):
                snapshot = event_calendar.refresh(cache_dir=cache_dir, bundled_dir=os.path.join(tmp, 'bundled'))
            self.assertEqual(['EVENT_BANNER_STORY'], [event.key for event in snapshot.events])
            self.assertFalse(os.path.exists(stale))
            for call in dl_mock.call_args_list:
                self.assertNotIn('EVENT_BANNER_EXPIRED', str(call.args))

    def test_refresh_keeps_cache_when_calendar_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = os.path.join(tmp, 'cache')
            os.makedirs(cache_dir)
            old = os.path.join(cache_dir, 'deadbeef.png')
            with open(old, 'w', encoding='utf-8') as file:
                file.write('x')
            with patch.object(event_calendar, 'fetch_calendar', side_effect=OSError('模拟断网')), \
                    patch.object(event_calendar, 'download_banner'), \
                    patch.object(event_calendar, 'RETRY_DELAY', 0):
                event_calendar.refresh(cache_dir=cache_dir, bundled_dir=os.path.join(tmp, 'bundled'), attempts=1)
            self.assertTrue(os.path.exists(old))

    def test_prepare_returns_refresh_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = os.path.join(tmp, 'cache')
            with patch.object(event_calendar, 'fetch_calendar', return_value=self._calendar()), \
                    patch.object(event_calendar, 'download_banner', side_effect=self._fake_download()), \
                    patch.object(event_calendar.time, 'time', return_value=1789000000):
                events = event_calendar.prepare(cache_dir=cache_dir, bundled_dir=os.path.join(tmp, 'bundled'))
        self.assertEqual(['EVENT_BANNER_STORY'], [event.key for event in events])


class TestSnapshotFreshness(unittest.TestCase):
    @staticmethod
    def _game(day, hour, minute=0):
        return int(datetime.datetime(2026, 9, day, hour, minute, tzinfo=game_time.GAME_TZ).timestamp())

    @staticmethod
    def _snapshot(fetched_at):
        return event_calendar.CalendarSnapshot(fetched_at=fetched_at, events=(), status={})

    def test_is_fresh_ttl_defaults_to_30_minutes(self):
        now = self._game(27, 12)
        self.assertTrue(self._snapshot(now - 1799).is_fresh(now=now))
        self.assertFalse(self._snapshot(now - 1800).is_fresh(now=now))

    def test_is_fresh_expires_across_daily_reset(self):
        now = self._game(27, 5, 10)
        self.assertFalse(self._snapshot(self._game(27, 4, 50)).is_fresh(now=now))
        self.assertTrue(self._snapshot(self._game(27, 5, 5)).is_fresh(now=now))

    def test_is_fresh_before_reset_only_checks_ttl(self):
        now = self._game(27, 4, 50)
        self.assertTrue(self._snapshot(self._game(27, 4, 45)).is_fresh(now=now))

    def test_is_fresh_false_without_online_data(self):
        self.assertFalse(self._snapshot(0).is_fresh(now=self._game(27, 12)))

    def test_is_current_game_day_accepts_stale_same_day_snapshot(self):
        now = self._game(27, 12)
        self.assertTrue(self._snapshot(self._game(27, 9)).is_current_game_day(now=now))

    def test_is_current_game_day_rejects_previous_game_day_snapshot(self):
        now = self._game(27, 5, 10)
        self.assertFalse(self._snapshot(self._game(27, 4, 50)).is_current_game_day(now=now))
        self.assertTrue(self._snapshot(self._game(27, 5, 5)).is_current_game_day(now=now))

    def test_is_current_game_day_false_without_online_data(self):
        self.assertFalse(self._snapshot(0).is_current_game_day(now=self._game(27, 12)))


class TestGlobalsStartupRefresh(unittest.TestCase):
    def _run_hook(self, exit_event, is_test=True):
        created = []
        real_thread_class = threading.Thread

        class _JoinableThread:
            def __init__(self, *args, **kwargs):
                self.thread = real_thread_class(*args, **kwargs)
                created.append(self)

            def start(self):
                self.thread.start()

            def join(self, timeout=None):
                self.thread.join(timeout)

        with patch.object(event_calendar, 'refresh') as refresh_mock, \
                patch.object(event_calendar, 'load_snapshot', return_value=None), \
                patch.object(app_globals.threading, 'Thread', _JoinableThread), \
                patch.object(app_globals, '_is_test_runner', return_value=is_test):
            app_globals._start_event_refresh(exit_event)
            for wrapper in created:
                wrapper.join(timeout=2)
        return refresh_mock

    def test_is_test_runner_detected_in_test_process(self):
        self.assertTrue(app_globals._is_test_runner())

    def test_skips_in_test_runner(self):
        self._run_hook(threading.Event(), is_test=True).assert_not_called()

    def test_starts_background_refresh(self):
        self._run_hook(threading.Event(), is_test=False).assert_called_once()

    def test_skips_when_app_is_exiting(self):
        exit_event = threading.Event()
        exit_event.set()
        self._run_hook(exit_event, is_test=False).assert_not_called()


class TestExpireNotifyOption(unittest.TestCase):
    def test_option_registered_visible_and_default_on(self):
        from ok.util.GlobalConfig import create_notification_options

        from src.patches import notification_tab
        options = create_notification_options()
        self.assertTrue(options.default_config[notification_tab.EXPIRE_NOTIFY_ENABLED_KEY])
        self.assertFalse(
            options.config_type.get(notification_tab.EXPIRE_NOTIFY_ENABLED_KEY, {}).get('hidden'))
        self.assertIn(notification_tab.EXPIRE_NOTIFY_ENABLED_KEY, options.config_description)
        self.assertFalse(options.show_at_tab)


class TestExpiringEventNotifier(unittest.TestCase):
    @staticmethod
    def _event(key='SOON', name=None, end_time=0):
        return event_calendar.CalendarEvent(key=key, name=name or key, category='version_event',
                                            event_type='StoryEvent', start_time=0, end_time=end_time,
                                            url=f'https://example.invalid/{key}.png')

    def test_message_shapes(self):
        soon = self._event('EVENT_BANNER_SOON', name='接口原文')
        other = self._event('EVENT_BANNER_OTHER', name='接口原文2')
        self.assertEqual('活动「SOON」即将结束（24小时内）', app_globals.expire_message([soon]))
        self.assertEqual('以下活动即将结束（24小时内）：SOON、OTHER',
                         app_globals.expire_message([soon, other]))

    def test_no_emit_when_nothing_expiring(self):
        notifier = app_globals.ExpiringEventNotifier(exit_event=threading.Event())
        with patch.object(notifier, '_emit_info') as emit:
            notifier.notify_expiring([self._event('LATER', end_time=int(time.time()) + 999999)])
            notifier.notify_expiring([self._event('UNKNOWN', end_time=0)])
        emit.assert_not_called()

    def test_skips_emit_when_switch_disabled(self):
        og = app_globals.og
        og.main_window = 'window'
        try:
            notifier = app_globals.ExpiringEventNotifier(exit_event=threading.Event())
            with patch.object(app_globals, 'expire_notify_enabled', return_value=False), \
                    patch.object(notifier, '_emit_info') as emit:
                notifier.notify_expiring(
                    [self._event('SOON', end_time=int(time.time()) + 3600)], now=time.time())
            emit.assert_not_called()
            self.assertIsNone(notifier._pending)
        finally:
            og.main_window = None

    def test_expire_notify_enabled_reads_config(self):
        key = '活动结束提醒'
        with patch('src.globals.og') as og_mock:
            og_mock.global_config.get_config.return_value = {key: False}
            self.assertFalse(app_globals.expire_notify_enabled())
            og_mock.global_config.get_config.return_value = {key: True}
            self.assertTrue(app_globals.expire_notify_enabled())
            og_mock.global_config.get_config.return_value = {}
            self.assertTrue(app_globals.expire_notify_enabled())
            og_mock.global_config.get_config.side_effect = RuntimeError('config unavailable')
            self.assertTrue(app_globals.expire_notify_enabled())

    def test_emit_with_window_ready(self):
        og = app_globals.og
        og.main_window = 'window'
        try:
            notifier = app_globals.ExpiringEventNotifier(exit_event=threading.Event())
            with patch('ok.ui.qt.Communicate.communicate') as communicate:
                notifier.notify_expiring(
                    [self._event('EVENT_BANNER_SOON', name='接口原文', end_time=int(time.time()) + 3600)],
                    now=time.time())
            communicate.notification.emit.assert_called_once_with(
                '活动「SOON」即将结束（24小时内）', 'ok-nikke', False, False, None, None, None)
            self.assertIsNone(notifier._pending)
        finally:
            og.main_window = None

    def test_globals_forwards_window_hook_to_notifier(self):
        app = app_globals.Globals(exit_event=threading.Event())
        with patch.object(app.notifier, 'on_show_main_window') as forwarded:
            app.on_show_main_window('window')
        forwarded.assert_called_once_with('window')

    def test_pending_emitted_on_window_hook(self):
        og = app_globals.og
        og.main_window = None
        try:
            notifier = app_globals.ExpiringEventNotifier(exit_event=threading.Event())
            with patch('ok.ui.qt.Communicate.communicate') as communicate, \
                    patch.object(og, 'handler', create=True) as handler:
                notifier.notify_expiring(
                    [self._event('EVENT_BANNER_SOON', name='接口原文', end_time=int(time.time()) + 3600)],
                    now=time.time())
                communicate.notification.emit.assert_not_called()
                self.assertIsNotNone(notifier._pending)
                og.main_window = 'window'
                notifier.on_show_main_window('window')
                communicate.notification.emit.assert_not_called()
                handler.post.assert_called_once()
                task = handler.post.call_args.args[0]
                self.assertAlmostEqual(app_globals.EXPIRE_NOTIFY_DELAY_MS / 1000.0,
                                       handler.post.call_args.kwargs['delay'])
                task()
                communicate.notification.emit.assert_called_once_with(
                    '活动「SOON」即将结束（24小时内）', 'ok-nikke', False, False, None, None, None)
            self.assertIsNone(notifier._pending)
            with patch('ok.ui.qt.Communicate.communicate') as communicate:
                notifier.on_show_main_window('window')
                communicate.notification.emit.assert_not_called()
        finally:
            og.main_window = None

    def test_pending_emitted_immediately_without_handler(self):
        og = app_globals.og
        og.main_window = None
        try:
            notifier = app_globals.ExpiringEventNotifier(exit_event=threading.Event())
            with patch('ok.ui.qt.Communicate.communicate') as communicate, \
                    patch.object(og, 'handler', None):
                notifier.notify_expiring(
                    [self._event('EVENT_BANNER_SOON', name='接口原文', end_time=int(time.time()) + 3600)],
                    now=time.time())
                self.assertIsNotNone(notifier._pending)
                og.main_window = 'window'
                notifier.on_show_main_window('window')
                communicate.notification.emit.assert_called_once_with(
                    '活动「SOON」即将结束（24小时内）', 'ok-nikke', False, False, None, None, None)
        finally:
            og.main_window = None

    def test_no_pending_when_app_exiting(self):
        og = app_globals.og
        og.main_window = None
        exit_event = threading.Event()
        exit_event.set()
        try:
            notifier = app_globals.ExpiringEventNotifier(exit_event=exit_event)
            with patch.object(notifier, '_emit_info') as emit:
                notifier.notify_expiring(
                    [self._event('SOON', end_time=int(time.time()) + 3600)], now=time.time())
            emit.assert_not_called()
            self.assertIsNone(notifier._pending)
            notifier.on_show_main_window('window')
            emit.assert_not_called()
        finally:
            og.main_window = None

    def test_refresh_notifies_expiring_on_success(self):
        exit_event = threading.Event()
        notifier = app_globals.ExpiringEventNotifier(exit_event=exit_event)
        now = int(time.time())
        snapshot = event_calendar.CalendarSnapshot(
            fetched_at=now, events=(), status={})
        with patch.object(app_globals.event_calendar, 'load_snapshot', return_value=None), \
                patch.object(app_globals.event_calendar, 'refresh', return_value=snapshot), \
                patch.object(notifier, 'notify_expiring') as notify:
            app_globals._refresh_event_calendar(exit_event, notifier)
        notify.assert_called_once_with(snapshot.events)

    def test_refresh_does_not_notify_on_failure(self):
        notifier = app_globals.ExpiringEventNotifier(exit_event=threading.Event())
        snapshot = event_calendar.CalendarSnapshot(fetched_at=0, events=(), status={})
        with patch.object(app_globals.event_calendar, 'load_snapshot', return_value=None), \
                patch.object(app_globals.event_calendar, 'refresh', return_value=snapshot), \
                patch.object(notifier, 'notify_expiring') as notify:
            app_globals._refresh_event_calendar(threading.Event(), notifier)
        notify.assert_not_called()

    def test_refresh_skips_when_snapshot_fresh(self):
        notifier = app_globals.ExpiringEventNotifier(exit_event=threading.Event())
        snapshot = event_calendar.CalendarSnapshot(fetched_at=int(time.time()), events=(), status={})
        with patch.object(app_globals.event_calendar, 'load_snapshot', return_value=snapshot), \
                patch.object(app_globals.event_calendar, 'refresh') as refresh, \
                patch.object(notifier, 'notify_expiring') as notify:
            app_globals._refresh_event_calendar(threading.Event(), notifier)
        refresh.assert_not_called()
        notify.assert_not_called()


class TestEventRowMatch(TaskTestCase):
    task_class = HarvestTask
    task: HarvestTask

    config = config

    def test_miss_logs_base_score_without_repeating_match(self):
        from ok.feature.Box import Box

        self.set_image(EVENT_LIST)
        score = Box(1, 2, 33, 22, confidence=0.7999)
        with patch.object(self.task, "find_one", side_effect=[score] + [None] * len(event_banner.FALLBACK_SCALES)) as find, \
                patch.object(self.task, "log_debug") as debug:
            self.assertIsNone(self.task.find_event_row("negative", BANNER))
        self.assertEqual(1 + len(event_banner.FALLBACK_SCALES), find.call_count)
        self.assertTrue(any("最高匹配分" in c.args[0] for c in debug.call_args_list))
        for invocation in find.call_args_list[1:]:
            self.assertEqual(0.8, invocation.kwargs["threshold"])

    def test_base_threshold_and_fallback_preserve_hit_order(self):
        from ok.feature.Box import Box

        self.set_image(EVENT_LIST)
        exact = Box(1, 2, 33, 22, confidence=0.8)
        below = Box(2, 3, 30, 20, confidence=0.79)
        for results in ([exact], [below, exact], [None, None, exact]):
            with self.subTest(expected_calls=len(results)), patch.object(self.task, "find_one", side_effect=results) as find:
                self.assertIs(exact, self.task.find_event_row("positive", BANNER))
                self.assertEqual(len(results), find.call_count)

    def test_special_limits_do_not_lower_match_threshold(self):
        self.set_image(EVENT_LIST)
        for threshold, limit in ((0, 1), (0.8, 2), (0.8, 0)):
            with self.subTest(threshold=threshold, limit=limit), patch.object(self.task, "find_one") as find:
                self.assertIs(find.return_value, self.task.find_event_row("test", BANNER, threshold=threshold, limit=limit))
                self.assertEqual(threshold, find.call_args.kwargs["threshold"])
                self.assertEqual(limit, find.call_args.kwargs["limit"])

    def test_matches_row_at_2560x1440(self):
        self.set_image(EVENT_LIST)
        found = self.task.find_event_row('GREAT VILLAIN UNION', BANNER)
        self.assertIsNotNone(found)
        self.assertAlmostEqual(ROW_AT_1440[0], found.x, delta=TOLERANCE)
        self.assertAlmostEqual(ROW_AT_1440[1], found.y, delta=TOLERANCE)
        self.assertGreater(found.confidence, 0.9)

    def test_matches_same_row_after_downscale_to_720p(self):
        original = cv2.imread(EVENT_LIST)
        assert original is not None
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'event_list_720p.png')
            cv2.imwrite(path, cv2.resize(original, (1280, 720), interpolation=cv2.INTER_AREA))
            self.set_image(path)
            found = self.task.find_event_row('GREAT VILLAIN UNION', BANNER)
            self.assertIsNotNone(found)
            self.assertAlmostEqual(ROW_AT_720[0], found.x, delta=TOLERANCE)
            self.assertAlmostEqual(ROW_AT_720[1], found.y, delta=TOLERANCE)

    def test_restricts_search_to_given_box(self):
        self.set_image(EVENT_LIST)
        from ok.feature.Box import Box
        self.assertIsNone(self.task.find_event_row('GREAT VILLAIN UNION', BANNER, box=Box(0, 0, 800, 1440)))

    def test_returns_none_when_banner_not_in_list(self):
        self.set_image(EVENT_LIST)
        self.assertIsNone(self.task.find_event_row('不在列表里的画面', NOT_IN_LIST))

    def test_raises_for_missing_banner_file(self):
        self.set_image(EVENT_LIST)
        with self.assertRaises(FileNotFoundError):
            self.task.find_event_row('missing', 'tests/images/not_exists.png')

    def test_default_search_box_is_panel_and_fits_template(self):
        self.set_image(EVENT_LIST)
        panel = self.task.get_box_by_name(event_banner.SEARCH_BOX)
        self.assertEqual(PANEL_AT_1440, (panel.x, panel.y, panel.width, panel.height))
        template = event_banner.build_row_template(cv2.imread(BANNER), event_banner.row_width(2560, 1440))
        self.assertLess(template.shape[1], panel.width)
        self.assertLess(template.shape[0], panel.height)

    def test_default_search_box_scales_with_resolution(self):
        original = cv2.imread(EVENT_LIST)
        assert original is not None
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'event_list_720p.png')
            cv2.imwrite(path, cv2.resize(original, (1280, 720), interpolation=cv2.INTER_AREA))
            self.set_image(path)
            panel = self.task.get_box_by_name(event_banner.SEARCH_BOX)
        self.assertAlmostEqual(PANEL_AT_1440[0] / 2, panel.x, delta=2)
        self.assertAlmostEqual(PANEL_AT_1440[1] / 2, panel.y, delta=2)
        self.assertAlmostEqual(PANEL_AT_1440[3] / 2, panel.height, delta=2)

    def test_matches_with_bundled_pack_format(self):
        original = cv2.imread(BANNER)
        assert original is not None
        packed = cv2.resize(original, (original.shape[1] // 2, original.shape[0] // 2),
                            interpolation=cv2.INTER_AREA)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'EVENT_BANNER_GREATVILLAINUNION.png')
            cv2.imwrite(path, packed)
            self.set_image(EVENT_LIST)
            found = self.task.find_event_row('GREAT VILLAIN UNION', path)
            self.assertIsNotNone(found)
            self.assertAlmostEqual(ROW_AT_1440[0], found.x, delta=TOLERANCE)
            self.assertAlmostEqual(ROW_AT_1440[1], found.y, delta=TOLERANCE)
            self.assertGreater(found.confidence, 0.9)


class TestBuildEventBannersScript(unittest.TestCase):
    @staticmethod
    def _event(key='K'):
        return event_calendar.CalendarEvent(key=key, name=key, category='version_event', event_type='StoryEvent',
                                          start_time=0, end_time=0,
                                          url=f'https://example.invalid/{key}.png')

    @staticmethod
    def _fake_download(size=(100, 300)):
        def fake(url, path, timeout=0, attempts=1):
            cv2.imwrite(path, np.zeros((size[0], size[1], 3), np.uint8))
            return True
        return fake

    def test_build_one_downloads_scales_and_writes_pack(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = os.path.join(tmp, 'out')
            with patch.object(event_calendar, 'download_banner', side_effect=self._fake_download()):
                result = build_event_assets.build_one(self._event(), 0.5, out_dir, timeout=5.0)
            self.assertEqual(os.path.join(out_dir, 'K.png'), result)
            assert result is not None
            packed = cv2.imread(result)
            assert packed is not None
            self.assertEqual((50, 150), packed.shape[:2])
            self.assertEqual(['K.png'], os.listdir(out_dir))

    def test_build_one_propagates_attempts_to_download(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(event_calendar, 'download_banner', side_effect=self._fake_download()) as download:
                build_event_assets.build_one(self._event(), 0.5, os.path.join(tmp, 'out'),
                                              timeout=5.0, attempts=5)
            self.assertEqual(5, download.call_args.kwargs['attempts'])

    def test_build_one_skips_when_download_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = os.path.join(tmp, 'out')
            with patch.object(event_calendar, 'download_banner', return_value=False):
                result = build_event_assets.build_one(self._event(), 0.5, out_dir, timeout=5.0)
            self.assertIsNone(result)
            self.assertFalse(os.path.exists(out_dir))

    def test_build_one_dry_run_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = os.path.join(tmp, 'out')
            with patch.object(event_calendar, 'download_banner', side_effect=self._fake_download()) as download:
                result = build_event_assets.build_one(self._event(), 0.5, out_dir, dry_run=True)
            self.assertIsNone(result)
            download.assert_not_called()
            self.assertFalse(os.path.exists(out_dir))

    def test_prune_removes_only_stale_png(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ('CURRENT.png', 'stale.png', 'note.txt'):
                with open(os.path.join(tmp, name), 'wb') as file:
                    file.write(b'x')
            removed = build_event_assets.prune(['CURRENT'], dry_run=False, out_dir=tmp)
            self.assertEqual(['stale.png'], removed)
            self.assertEqual(['CURRENT.png', 'note.txt'], sorted(os.listdir(tmp)))

    def test_prune_dry_run_keeps_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, 'stale.png'), 'wb') as file:
                file.write(b'x')
            self.assertEqual(['stale.png'], build_event_assets.prune(['CURRENT'], dry_run=True, out_dir=tmp))
            self.assertEqual(['stale.png'], os.listdir(tmp))

    def test_prune_on_missing_dir_is_noop(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual([], build_event_assets.prune(['CURRENT'], dry_run=False,
                                                           out_dir=os.path.join(tmp, 'nope')))


if __name__ == '__main__':
    unittest.main()
