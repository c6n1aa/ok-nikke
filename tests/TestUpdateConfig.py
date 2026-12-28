# pyright: reportOptionalMemberAccess=false

import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.request
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src import update_config  # noqa: E402
from src.patches import about_update  # noqa: E402


class TestUpdateConfigIO(unittest.TestCase):
    def test_source_checkout_with_version_file_stays_in_development_mode(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(update_config, 'package_root', return_value=folder):
            self.assertTrue(update_config.is_development_build('dev'))
            self.assertFalse(update_config.is_development_build('v1.2.3'))
            self.assertFalse(update_config.is_development_build('v1.2.3-beta.1'))
            Path(folder, '.venv').mkdir()
            self.assertTrue(update_config.is_development_build('v1.2.3'))

    def test_missing_config_uses_defaults(self):
        with tempfile.TemporaryDirectory() as folder:
            config = update_config.load(folder)
        self.assertEqual(config, update_config.DEFAULT_UPDATE_CONFIG)
        self.assertEqual(config['channel'], 'auto')

    def test_save_load_roundtrip(self):
        with tempfile.TemporaryDirectory() as folder:
            config = dict(update_config.DEFAULT_UPDATE_CONFIG)
            config.update({'channel': 'cnb', 'pip_index': ' https://mirror/simple '})
            self.assertTrue(update_config.save(config, folder))
            loaded = update_config.load(folder)
        self.assertEqual(loaded['channel'], 'cnb')
        self.assertEqual(loaded['pip_index'], 'https://mirror/simple')

    def test_save_failure_preserves_previous_file(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertTrue(update_config.save({'channel': 'github'}, folder))
            with patch.object(os, 'replace', side_effect=OSError('locked')):
                self.assertFalse(update_config.save({'channel': 'cnb'}, folder))
            self.assertEqual('github', update_config.load(folder)['channel'])
            self.assertEqual(['update.json'], os.listdir(Path(folder) / 'configs'))

    def test_invalid_channel_is_normalized(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, update_config.UPDATE_CONFIG_REL)
            os.makedirs(os.path.dirname(path))
            with open(path, 'w', encoding='utf-8') as f:
                json.dump({'channel': 'not-a-channel'}, f)
            self.assertEqual(update_config.load(folder)['channel'], 'auto')
            self.assertTrue(update_config.save({'channel': 'bogus'}, folder))
            self.assertEqual(update_config.load(folder)['channel'], 'auto')

    def test_invalid_pip_index_is_normalized(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, update_config.UPDATE_CONFIG_REL)
            os.makedirs(os.path.dirname(path))
            with open(path, 'w', encoding='utf-8') as f:
                json.dump({'pip_index': ''}, f)
            self.assertEqual(update_config.load(folder)['pip_index'], 'auto')
            with open(path, 'w', encoding='utf-8') as f:
                json.dump({'pip_index': 'not-a-mirror'}, f)
            self.assertEqual(update_config.load(folder)['pip_index'], 'auto')
            self.assertTrue(update_config.save({'pip_index': 'not-a-mirror'}, folder))
            self.assertEqual(update_config.load(folder)['pip_index'], 'auto')
            with open(path, 'w', encoding='utf-8') as f:
                json.dump({'pip_index': 'https://mirror.example.com/simple'}, f)
            self.assertEqual(update_config.load(folder)['pip_index'],
                             'https://mirror.example.com/simple')

    def test_pip_index_values_match_options(self):
        self.assertEqual(set(update_config.PIP_INDEX_VALUES),
                         {value for value, _ in update_config.PIP_INDEX_OPTIONS})
        self.assertIn('auto', update_config.PIP_INDEX_VALUES)

    def test_custom_channel_is_gone_and_falls_back_to_auto(self):
        self.assertNotIn('custom', update_config.CHANNEL_VALUES)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, update_config.UPDATE_CONFIG_REL)
            os.makedirs(os.path.dirname(path))
            with open(path, 'w', encoding='utf-8') as f:
                json.dump({'channel': 'custom', 'custom_git_url': 'https://example.com/a.git'}, f)
            self.assertEqual(update_config.load(folder)['channel'], 'auto')
            self.assertTrue(update_config.save({'channel': 'custom'}, folder))
            self.assertEqual(update_config.load(folder)['channel'], 'auto')

    def test_broken_json_falls_back(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, update_config.UPDATE_CONFIG_REL)
            os.makedirs(os.path.dirname(path))
            with open(path, 'w', encoding='utf-8') as f:
                f.write('{not json')
            self.assertEqual(update_config.load(folder), update_config.DEFAULT_UPDATE_CONFIG)

    def test_config_keys_match_update_script(self):
        import update
        self.assertEqual(set(update_config.DEFAULT_UPDATE_CONFIG), set(update.DEFAULT_UPDATE_CONFIG))
        self.assertEqual(update_config.UPDATE_CONFIG_REL, update.UPDATE_CONFIG_REL)


class TestCommandsAndParsing(unittest.TestCase):
    def test_list_tags_command(self):
        command = update_config.build_list_tags_command('X:\\pkg')
        self.assertIn('--list-tags', command)
        self.assertIn('--root', command)
        self.assertIn('X:\\pkg', command)
        self.assertTrue(command[1].endswith('update.py'), command[1])

    def test_update_command_carries_target_and_wait_pid(self):
        command = update_config.build_update_command('v1.2.3', 'X:\\pkg', wait_pid=4321)
        self.assertEqual(command[1:3], ['-I', '-S'])
        self.assertTrue(command[3].endswith('update.py'))
        self.assertEqual(command[command.index('--target') + 1], 'v1.2.3')
        self.assertEqual(command[command.index('--wait-pid') + 1], '4321')
        self.assertEqual(command[command.index('--root') + 1], 'X:\\pkg')

    def test_parse_tags_tolerates_garbage(self):
        self.assertEqual(update_config.parse_tags('["v0.2.0", "v0.1.0"]'), ['v0.2.0', 'v0.1.0'])
        self.assertEqual(update_config.parse_tags(''), [])
        self.assertEqual(update_config.parse_tags('not json'), [])
        self.assertEqual(update_config.parse_tags('{"a": 1}'), [])
        self.assertEqual(update_config.parse_tags('[]'), [])

    def test_parse_tags_limits_and_stringifies(self):
        tags = update_config.parse_tags(json.dumps(list(range(100))))
        self.assertEqual(len(tags), update_config.MAX_TAGS)
        self.assertTrue(all(isinstance(tag, str) for tag in tags))

    def test_query_distinguishes_empty_list_failures_and_invalid_responses(self):
        cases = [
            (0, b'[]', b'', [], ''),
            (0, b'["v1.0.0"]', b'', ['v1.0.0'], ''),
            (1, b'[]', '未找到 Git'.encode(), [], '未找到 Git'),
            (1, b'', b'offline', [], 'offline'),
            (0, b'invalid\n[]', b'', [], '格式'),
            (0, b'', b'', [], '格式'),
            (0, b'{}', b'', [], '格式'),
            (0, b'[null]', b'', [], '格式'),
            (0, b'["\xff"]', b'', [], '格式'),
        ]
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'update.py').touch()
            for code, out, err, expected, reason in cases:
                with self.subTest(code=code, out=out), patch.object(subprocess, 'run') as run:
                    run.return_value = subprocess.CompletedProcess([], code, out, err)
                    tags, error = update_config.list_remote_tags(folder)
                    self.assertEqual(expected, tags)
                    if reason:
                        self.assertIn(reason, error)
                    else:
                        self.assertEqual('', error)


class TestUpdateSourceChanges(unittest.TestCase):
    def setUp(self):
        from src.ui.UpdateCard import NikkeUpdateCard

        self.card = MagicMock(spec=NikkeUpdateCard)
        self.card.config = dict(update_config.DEFAULT_UPDATE_CONFIG)
        self.card.tags = ['v1.2.0']
        self.card.channel_combo = MagicMock()
        self.card.pip_combo = MagicMock()
        self.card.version_combo = MagicMock()
        self.card.update_button = MagicMock()
        self.card.update_available_changed = MagicMock()
        self.card.current_version = 'v1.0.0'
        self.card.development = False
        for name in ('_channel_changed', '_pip_changed', '_save_option', '_clear_versions', '_apply_tags'):
            setattr(self.card, name, getattr(NikkeUpdateCard, name).__get__(self.card))

    def test_change_channel_requires_new_query(self):
        with patch.object(update_config, 'save', return_value=True):
            self.card._channel_changed(1)
        self.assertEqual('github', self.card.config['channel'])
        self.assertEqual([], self.card.tags)
        self.card.version_combo.clear.assert_called_once()
        self.card.update_button.setEnabled.assert_called_with(False)
        self.card.update_available_changed.emit.assert_called_once_with(False)
        self.card._set_notes.assert_called_once_with('')

    def test_save_failure_restores_options_without_discarding_versions(self):
        with patch.object(update_config, 'save', return_value=False):
            self.card._channel_changed(1)
            self.card._pip_changed(1)
        self.assertEqual(self.card.config, update_config.DEFAULT_UPDATE_CONFIG)
        self.assertEqual(['v1.2.0'], self.card.tags)
        self.card.channel_combo.setCurrentIndex.assert_called_once_with(0)
        self.card.pip_combo.setCurrentIndex.assert_called_once_with(0)
        self.assertIn('写入失败', self.card._set_status.call_args.args[0])

    def test_query_status_distinguishes_failure_empty_and_current_version(self):
        for tags, error, message in (
            ([], '网络不可达', '检查更新失败：网络不可达'),
            ([], '', '未获取到任何正式版本'),
            (['v1.2.0-beta.1'], '', '未获取到任何正式版本'),
            (['v1.0.0'], '', '已是最新版本'),
        ):
            with self.subTest(tags=tags, error=error):
                self.card._apply_tags((tags, error))
                self.card._set_status.assert_called_with(message)
                self.card.update_available_changed.emit.assert_called_with(False)


class TestVersionCompare(unittest.TestCase):
    def test_compare_and_ordering(self):
        self.assertEqual(update_config.compare('v0.2.0', 'v0.1.2'), 1)
        self.assertEqual(update_config.compare('v0.1.2', 'v0.2.0'), -1)
        self.assertEqual(update_config.compare('v0.1.2', 'v0.1.2'), 0)
        self.assertEqual(update_config.compare('v0.1.10', 'v0.1.9'), 1)

    def test_read_versions_strips_bom(self):
        with tempfile.TemporaryDirectory() as folder:
            with open(os.path.join(folder, 'version.txt'), 'w', encoding='utf-8-sig') as f:
                f.write('v0.2.0\n')
            with open(os.path.join(folder, 'version.txt.prev'), 'w', encoding='utf-8') as f:
                f.write('v0.1.2\n')
            self.assertEqual(update_config.read_versions(folder), ('v0.2.0', 'v0.1.2'))
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(update_config.read_versions(folder), ('', ''))


class TestPrereleasePolicy(unittest.TestCase):
    def test_is_prerelease(self):
        for tag in ('v0.2.0-beta.1', 'v0.2.0-alpha', 'v0.2.0-rc.2', '0.2.0-beta', 'dev', 'nightly'):
            self.assertTrue(update_config.is_prerelease(tag), tag)
        for tag in ('v0.2.0', 'v0.1.10', '1.0.0', 'v1'):
            self.assertFalse(update_config.is_prerelease(tag), tag)

    def test_stable_tags_keeps_order(self):
        tags = ['v0.2.1-beta.1', 'v0.2.0', 'v0.1.9', 'v0.2.0-alpha']
        self.assertEqual(update_config.stable_tags(tags), ['v0.2.0', 'v0.1.9'])
        self.assertEqual(update_config.stable_tags([]), [])

    def test_newest_stable_update_ignores_prerelease(self):
        self.assertIsNone(update_config.newest_stable_update(['v0.2.0-beta.1', 'v0.1.0'], 'v0.1.0'))
        self.assertEqual(update_config.newest_stable_update(['v0.3.0-alpha', 'v0.2.0'], 'v0.1.0'), 'v0.2.0')
        self.assertIsNone(update_config.newest_stable_update(['v0.1.0', 'v0.0.9'], 'v0.1.0'))

    def test_newest_prerelease_update_is_hint_only(self):
        tags = ['v0.2.0-beta.2', 'v0.2.0-beta.1', 'v0.1.0']
        self.assertEqual(update_config.newest_prerelease_update(tags, 'v0.1.0'), 'v0.2.0-beta.2')
        self.assertIsNone(update_config.newest_prerelease_update(['v0.2.0', 'v0.1.0'], 'v0.1.0'))


class TestVersionOptions(unittest.TestCase):
    def test_caps_to_recent_stable_versions(self):
        tags = [f'v0.1.{n}' for n in range(20, 0, -1)]
        options = update_config.selectable_versions(tags, 'v0.1.1')
        self.assertEqual(options, ['v0.1.20', 'v0.1.19', 'v0.1.18', 'v0.1.17', 'v0.1.16'])
        self.assertEqual(len(options), update_config.MAX_VERSION_OPTIONS)

    def test_excludes_current_version_before_capping(self):
        tags = ['v0.2.3', 'v0.2.2', 'v0.2.1', 'v0.2.0', 'v0.1.9', 'v0.1.8', 'v0.1.7']
        self.assertEqual(update_config.selectable_versions(tags, 'v0.2.1'),
                         ['v0.2.3', 'v0.2.2', 'v0.2.0', 'v0.1.9', 'v0.1.8'])

    def test_prerelease_never_listed(self):
        tags = ['v0.2.0-beta.1', 'v0.1.9', 'v0.1.8-alpha']
        self.assertEqual(update_config.selectable_versions(tags, 'v0.1.0'), ['v0.1.9'])

    def test_keeps_current_when_it_is_the_only_stable(self):
        self.assertEqual(update_config.selectable_versions(['v0.1.0'], 'v0.1.0'), ['v0.1.0'])

    def test_empty_inputs(self):
        self.assertEqual(update_config.selectable_versions([], 'v0.1.0'), [])
        self.assertEqual(update_config.selectable_versions(None, 'v0.1.0'), [])
        self.assertEqual(update_config.selectable_versions(['v0.2.0'], 'v0.1.0', limit=0), [])


class TestUpdateFailureRecord(unittest.TestCase):
    def test_missing_broken_or_reasonless_record_returns_none(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(update_config.read_update_failure(folder))
            path = os.path.join(folder, update_config.UPDATE_FAILED_REL)
            os.makedirs(os.path.dirname(path))
            with open(path, 'w', encoding='utf-8') as f:
                f.write('{not json')
            self.assertIsNone(update_config.read_update_failure(folder))
            with open(path, 'w', encoding='utf-8') as f:
                json.dump({'target': 'v1.0.0'}, f)
            self.assertIsNone(update_config.read_update_failure(folder))

    def test_reads_target_and_reason(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, update_config.UPDATE_FAILED_REL)
            os.makedirs(os.path.dirname(path))
            with open(path, 'w', encoding='utf-8') as f:
                json.dump({'target': 'v1.2.3', 'reason': '下载 v1.2.3 失败：网络不可达'}, f)
            self.assertEqual(
                update_config.read_update_failure(folder),
                {'target': 'v1.2.3', 'reason': '下载 v1.2.3 失败：网络不可达'})


class TestReleaseNotes(unittest.TestCase):
    BILINGUAL = (
        '\ufeff> 预发布版\r\n### 更新日志\r\n\r\n#### 修复\r\n\r\n- 修复清单显示。\r\n'
        '### Release Notes\r\n\r\n#### Bug fixes\r\n\r\n- Fixed **shopping lists**.\r\n'
        '### 下载说明 / Download\r\n- [下载](https://example.org)\r\n'
    )
    BODY = (
        '### 更新日志\n\n'
        '#### 新增\n'
        '- 「关于 → 应用更新」新增依赖镜像源选择（#12）。\n\n'
        '> 本次更新后首次启动会重装依赖。\n\n'
        '### 下载说明\n\n'
        '* [ok-nikke-win32-portable.zip](https://example.com/zip) 完整便携包\n\n'
        '**完整变更记录**: [v0.2.4...v0.2.5](https://example.com/compare)\n'
    )

    def test_keeps_only_the_changelog_section(self):
        text = update_config.release_notes_text(self.BODY)
        self.assertIn('【新增】', text)
        self.assertIn('• 「关于 → 应用更新」新增依赖镜像源选择（#12）。', text)
        self.assertIn('本次更新后首次启动会重装依赖。', text)
        self.assertNotIn('下载说明', text)
        self.assertNotIn('完整便携包', text)
        self.assertNotIn('**', text)

    def test_empty_or_sectionless_body(self):
        self.assertEqual(update_config.release_notes_text(''), '')
        self.assertEqual(update_config.release_notes_text(None), '')
        self.assertEqual(update_config.release_notes_text('### 更新日志\n\n'), '')
        self.assertEqual(update_config.release_notes_text('#### 修复\n- 修好了'),
                         '【修复】\n• 修好了')

    def test_picks_one_language_and_removes_release_metadata(self):
        for locale in ('zh_CN', 'zh_TW'):
            self.assertEqual(update_config.release_notes_text(self.BILINGUAL, locale), '【修复】\n• 修复清单显示。')
        for locale in ('en_US', 'ja_JP'):
            self.assertEqual(update_config.release_notes_text(self.BILINGUAL, locale),
                             'Bug fixes\n• Fixed shopping lists.')
        self.assertIn('依赖镜像源', update_config.release_notes_text(self.BODY, 'en_US'))
        self.assertEqual('• English', update_config.release_notes_text('### 更新日志\n\n### Release Notes\n- English'))
        self.assertEqual('• 中文', update_config.release_notes_text('### 更新日志\n- 中文\n### Release Notes\n', 'en'))

    def test_plain_headings_keep_spacing_between_sections_only(self):
        body = '#### New features\n\n\n- Added a list.\n\n#### Bug fixes\n\n- Fixed a typo.'
        self.assertEqual('New features\n• Added a list.\n\nBug fixes\n• Fixed a typo.',
                         update_config.release_notes_text(body, 'en_US'))

    def test_source_checkout_finds_latest_local_release_by_version(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual('', update_config.latest_local_release(root))
            notes = Path(root, update_config.LOCAL_NOTES_DIR)
            notes.mkdir()
            for tag in ('v0.4.9', 'v0.4.10', 'v0.4.10-beta.1', 'vNext', 'draft'):
                (notes / f'{tag}.md').write_text(self.BILINGUAL, encoding='utf-8')
            self.assertEqual('v0.4.10', update_config.latest_local_release(root))
            self.assertIn('Fixed shopping lists', update_config.read_release_notes('v0.4.10', root, locale='en_US'))
            (notes / 'v0.4.10.md').write_bytes(b'\xff\xff')
            self.assertEqual('', update_config.read_release_notes('v0.4.10', root))

    def test_target_preview_respects_update_source_and_never_uses_custom_urls(self):
        for channel, expected in (
            ('github', 'https://raw.githubusercontent.com/c6n1aa/ok-nikke/refs/tags'),
            ('cnb', 'https://cnb.cool/c6n1aa/ok-nikke/-/git/raw'),
        ):
            git_url = update_config.resolve_git_url({'channel': channel})
            with self.subTest(channel=channel), patch.object(urllib.request, 'urlopen',
                                                            return_value=BytesIO(self.BILINGUAL.encode())) as get:
                self.assertIn('修复清单', update_config.fetch_release_notes('v1.2.3', git_url, 'zh_TW'))
                get.assert_called_once_with(f'{expected}/v1.2.3/changelog/v1.2.3.md', timeout=8)
        with patch.object(urllib.request, 'urlopen') as get:
            self.assertEqual('', update_config.fetch_release_notes('v1.0.0', 'https://example.org', 'en'))
            for tag in ('', '../v1.0', 'v3..3', 'v1.2?token=1', 'v1.2.3\n', 'dev'):
                self.assertEqual('', update_config.fetch_release_notes(tag, git_url, 'en'))
            get.assert_not_called()

    def test_target_preview_handles_offline_and_invalid_responses(self):
        git_url = update_config.resolve_git_url({'channel': 'github'})
        for data in (b'\xff', b'<html>Login</html>', b'A\x00B', b'x' * (128 * 1024 + 1), b''):
            with patch.object(urllib.request, 'urlopen', return_value=BytesIO(data)):
                self.assertEqual('', update_config.fetch_release_notes('v1.2.3', git_url, 'en'))
        with patch.object(urllib.request, 'urlopen', side_effect=TimeoutError):
            self.assertEqual('', update_config.fetch_release_notes('v1.2.3', git_url, 'en'))

    def test_reads_handwritten_changelog(self):
        with tempfile.TemporaryDirectory() as folder:
            notes_dir = os.path.join(folder, update_config.LOCAL_NOTES_DIR)
            os.makedirs(notes_dir)
            with open(os.path.join(notes_dir, 'v0.2.5.md'), 'w', encoding='utf-8') as f:
                f.write('#### 新增\n- 更新成功后离线也能看到说明。\n')
            self.assertEqual(update_config.read_release_notes('v0.2.5', folder),
                             '【新增】\n• 更新成功后离线也能看到说明。')

    def test_reads_full_release_body_written_by_ci(self):
        with tempfile.TemporaryDirectory() as folder:
            notes_dir = os.path.join(folder, update_config.LOCAL_NOTES_DIR)
            os.makedirs(notes_dir)
            with open(os.path.join(notes_dir, 'v0.2.5.md'), 'w', encoding='utf-8') as f:
                f.write(self.BODY)
            text = update_config.read_release_notes('v0.2.5', folder)
        self.assertIn('• 「关于 → 应用更新」新增依赖镜像源选择（#12）。', text)
        self.assertNotIn('下载说明', text)

    def test_missing_file_or_unsafe_tag_returns_empty(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual('', update_config.read_release_notes('v0.2.5', folder))
            os.makedirs(os.path.join(folder, update_config.LOCAL_NOTES_DIR))
            self.assertEqual('', update_config.read_release_notes('v0.2.6', folder))
            for tag in ('', '  ', '../update.py', 'a/b', '..'):
                self.assertEqual('', update_config.read_release_notes(tag, folder), tag)


class TestStartupNotesCard(unittest.TestCase):
    CHANGE = {'action': 'update', 'from_version': 'v0.2.4', 'to_version': 'v0.2.5'}

    def test_content_is_the_local_changelog(self):
        with patch.object(about_update, 'pending_version_change', return_value=self.CHANGE), \
                patch.object(about_update.update_config, 'read_release_notes',
                             return_value='【新增】\n• 修好了') as read:
            startup = about_update._get_startup_version_change()
        read.assert_called_once_with('v0.2.5', locale='zh_CN')
        self.assertEqual('【新增】\n• 修好了', startup.content)
        self.assertEqual(('v0.2.4', 'v0.2.5'), (startup.from_version, startup.to_version))

    def test_missing_local_changelog_keeps_content_empty(self):
        with patch.object(about_update, 'pending_version_change', return_value=self.CHANGE), \
                patch.object(about_update.update_config, 'read_release_notes', return_value=''):
            startup = about_update._get_startup_version_change()
        self.assertEqual('', startup.content)

    def test_no_version_change_does_not_read_notes(self):
        with patch.object(about_update, 'pending_version_change', return_value=None), \
                patch.object(about_update.update_config, 'read_release_notes') as read:
            self.assertIsNone(about_update._get_startup_version_change())
        read.assert_not_called()


class TestStartUpdate(unittest.TestCase):
    def test_start_update_opens_a_console(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(subprocess, 'Popen') as popen, \
                patch.object(update_config._update, 'update_target_error', return_value='') as check:
            Path(folder, 'update.py').touch()
            update_config.start_update('v9.9.9', root=folder, wait_pid=1234)
            check.assert_called_once_with(folder)
        command = popen.call_args.args[0]
        self.assertEqual('v9.9.9', command[command.index('--target') + 1])
        self.assertEqual('1234', command[command.index('--wait-pid') + 1])
        self.assertEqual(update_config.CREATE_NEW_CONSOLE, popen.call_args.kwargs['creationflags'])
        self.assertEqual(folder, popen.call_args.kwargs['cwd'])

    def test_source_directory_can_check_versions_but_cannot_start_update(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'update.py').touch()
            with patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, b'["v1.0.0"]')):
                self.assertEqual((['v1.0.0'], ''), update_config.list_remote_tags(folder))
            with patch.object(subprocess, 'Popen') as popen, self.assertRaisesRegex(RuntimeError, '开发环境|版本'):
                update_config.start_update('v1.0.0', root=folder)
            popen.assert_not_called()

    def test_guard_failure_restores_ui_without_quitting(self):
        from src.ui import UpdateCard

        card = MagicMock()
        card.current_version = 'v0.9.0'
        card.development = False
        card._busy = False
        card._tasks_active.return_value = False
        card.version_combo.currentIndex.return_value = 0
        card.version_combo.currentText.return_value = 'v1.0.0'
        card._update_started.emit.side_effect = lambda target, error: (
            UpdateCard.NikkeUpdateCard._on_update_started(card, target, error))
        with patch.object(UpdateCard, 'MessageBox') as dialog, patch.object(UpdateCard, 'logger'), \
                patch.object(UpdateCard, 'communicate') as events, patch.object(UpdateCard, 'QTimer') as timer, \
                patch.object(UpdateCard.threading, 'Thread') as thread, \
                patch.object(update_config, 'start_update', side_effect=RuntimeError('检测到本地修改')) as start:
            dialog.return_value.exec.return_value = True
            UpdateCard.NikkeUpdateCard.update_to_selected_version(card)
            thread.return_value.start.assert_called_once()
            thread.call_args.kwargs['target']()
            start.assert_called_once_with('v1.0.0', wait_pid=os.getpid())
            events.quit.emit.assert_not_called()
            timer.singleShot.assert_not_called()
            card._set_busy.assert_called_with(False)
            card._selection_changed.assert_called_once()
            self.assertIn('本地修改', card._set_status.call_args.args[0])

    def test_task_start_blocks_version_switch_even_during_confirmation(self):
        from src.ui import UpdateCard

        for activity in ([True], [False, True]):
            card = MagicMock(current_version='v0.9.0', development=False, _busy=False)
            card.version_combo.currentIndex.return_value = 0
            card.version_combo.currentText.return_value = 'v1.0.0'
            card._tasks_active.side_effect = activity
            with self.subTest(activity=activity), patch.object(UpdateCard, 'MessageBox') as dialog, \
                    patch.object(UpdateCard.threading, 'Thread') as thread:
                dialog.return_value.exec.return_value = True
                UpdateCard.NikkeUpdateCard.update_to_selected_version(card)
                self.assertEqual(dialog.call_count, len(activity) - 1)
                thread.assert_not_called()

    def test_successful_start_requests_quit_for_both_directions(self):
        from src.ui import UpdateCard

        for tag, action in (('v1.2.0', '更新'), ('v1.0.0', '降级')):
            with self.subTest(tag=tag), patch.object(UpdateCard, 'communicate') as events, \
                    patch.object(UpdateCard, 'QTimer') as timer, patch.object(UpdateCard, 'logger'):
                card = MagicMock(current_version='v1.1.0')
                UpdateCard.NikkeUpdateCard._on_update_started(card, tag, '')
                events.quit.emit.assert_called_once_with()
                self.assertEqual(timer.singleShot.call_args.args[0], UpdateCard.GRACEFUL_EXIT_MS)
                self.assertIn(action, card._set_status.call_args.args[0])


class TestAboutUpdatePatch(unittest.TestCase):
    def test_apply_swaps_framework_update_ui(self):
        import ok.ui.qt.about.AboutTab as about_tab_module
        import ok.ui.qt.MainWindow as main_window_module
        from ok.ui.qt.about.UpdateCard import ChangeLogView

        from src.ui.UpdateCard import NikkeUpdateCard

        original_changelog = ChangeLogView
        with patch.object(about_update, 'pending_version_change', return_value=None):
            about_update.apply()

        self.assertIs(about_tab_module.UpdateCard, NikkeUpdateCard)
        self.assertIs(main_window_module.get_startup_version_change,
                      about_update._get_startup_version_change)
        self.assertIsNone(about_tab_module.get_startup_version_change(None))
        for attribute in ('update_available_changed', 'check_started', 'check_for_updates'):
            self.assertTrue(hasattr(NikkeUpdateCard, attribute), attribute)
        self.assertEqual(about_update.STARTUP_UPDATE_CHECK_DELAY_MS,
                         main_window_module.update_check_delay_ms())
        self.assertIs(about_tab_module.ChangeLogView, original_changelog)
        self.assertFalse(NikkeUpdateCard.NOTIFY_TRAY_BALLOON)

    def test_pending_version_change_consumed_once(self):
        with tempfile.TemporaryDirectory() as folder:
            with open(os.path.join(folder, 'version.txt'), 'w', encoding='utf-8') as f:
                f.write('v0.2.0\n')
            with open(os.path.join(folder, 'version.txt.prev'), 'w', encoding='utf-8') as f:
                f.write('v0.1.2\n')
            original = about_update._PENDING_CONSUMED
            about_update._PENDING_CONSUMED = False
            try:
                change = about_update.pending_version_change(folder)
                self.assertEqual(change,
                                 {'action': 'update', 'from_version': 'v0.1.2', 'to_version': 'v0.2.0'})
                self.assertFalse(os.path.exists(os.path.join(folder, 'version.txt.prev')))
                self.assertEqual(about_update.pending_version_change(folder), change)
            finally:
                about_update._PENDING_CONSUMED = original

    def test_pending_version_change_reports_downgrade(self):
        with tempfile.TemporaryDirectory() as folder:
            with open(os.path.join(folder, 'version.txt'), 'w', encoding='utf-8') as f:
                f.write('v0.1.0\n')
            with open(os.path.join(folder, 'version.txt.prev'), 'w', encoding='utf-8') as f:
                f.write('v0.2.0\n')
            original = about_update._PENDING_CONSUMED
            about_update._PENDING_CONSUMED = False
            try:
                change = about_update.pending_version_change(folder)
                self.assertEqual(change['action'], 'downgrade')  # pyright: ignore[reportOptionalSubscript]
            finally:
                about_update._PENDING_CONSUMED = original

    def test_pending_version_change_none_when_same(self):
        with tempfile.TemporaryDirectory() as folder:
            with open(os.path.join(folder, 'version.txt'), 'w', encoding='utf-8') as f:
                f.write('v0.1.2\n')
            with open(os.path.join(folder, 'version.txt.prev'), 'w', encoding='utf-8') as f:
                f.write('v0.1.2\n')
            original = about_update._PENDING_CONSUMED
            about_update._PENDING_CONSUMED = False
            try:
                self.assertIsNone(about_update.pending_version_change(folder))
            finally:
                about_update._PENDING_CONSUMED = original


class _FakeProjectCard:
    def __init__(self, url):
        self.url = url
        self.parent_cleared = False
        self.deleted = False

    def setParent(self, parent):
        self.parent_cleared = parent is None

    def deleteLater(self):
        self.deleted = True


class _FakeGridLayout:
    def __init__(self):
        self.removed = []
        self.added = []

    def removeWidget(self, card):
        self.removed.append(card)

    def addWidget(self, card, row, column):
        self.added.append((card, row, column))


class _FakeProjectsGroup:
    def __init__(self, grid, cards):
        self.grid = grid
        self.cards = cards

    def findChild(self, _cls):
        return self.grid

    def findChildren(self, _cls):
        return list(self.cards)


class TestAboutProjectsPrune(unittest.TestCase):
    KEPT_URL = 'https://github.com/ok-oldking/ok-script'
    TEMPLATE_URL = 'https://github.com/ok-oldking/ok-script-app'
    OTHER_URL = 'https://github.com/ok-oldking/ok-wuthering-waves'

    def _prune(self, urls):
        cards = [_FakeProjectCard(url) for url in urls]
        grid = _FakeGridLayout()
        about_update._prune_project_cards(
            SimpleNamespace(group=_FakeProjectsGroup(grid, cards)))
        return cards, grid

    def test_keeps_only_ok_script_and_template(self):
        cards, grid = self._prune([self.KEPT_URL, self.TEMPLATE_URL, self.OTHER_URL])
        self.assertEqual([(cards[0], 0, 0), (cards[1], 0, 1)], grid.added)
        self.assertTrue(cards[2].parent_cleared)
        self.assertTrue(cards[2].deleted)
        for card in cards[:2]:
            self.assertFalse(card.parent_cleared)
            self.assertFalse(card.deleted)
        self.assertEqual(cards, grid.removed)

    def test_kept_cards_are_relaid_out_in_two_columns(self):
        cards, grid = self._prune([self.OTHER_URL, self.KEPT_URL, self.TEMPLATE_URL])
        self.assertEqual([(cards[1], 0, 0), (cards[2], 0, 1)], grid.added)

    def test_url_matching_ignores_case_and_trailing_slash(self):
        cards, grid = self._prune(['https://GitHub.com/ok-oldking/ok-script/', self.OTHER_URL])
        self.assertEqual([cards[0]], [card for card, _, _ in grid.added])
        self.assertFalse(cards[0].deleted)

    def test_no_group_or_grid_is_a_no_op(self):
        about_update._prune_project_cards(SimpleNamespace())
        about_update._prune_project_cards(
            SimpleNamespace(group=SimpleNamespace(findChild=lambda _cls: None)))

    def test_patch_wraps_about_tab_init(self):
        import ok.ui.qt.about.AboutTab as about_tab_module

        cards = [_FakeProjectCard(self.KEPT_URL), _FakeProjectCard(self.OTHER_URL)]
        grid = _FakeGridLayout()
        fake_init = MagicMock(side_effect=lambda self, config, pyappify_module=None, exit_event=None:
                              setattr(self, 'group', _FakeProjectsGroup(grid, cards)))
        saved_init = about_tab_module.AboutTab.__init__
        try:
            about_tab_module.AboutTab.__init__ = fake_init
            about_update._patch_about_projects()
            tab = about_tab_module.AboutTab.__new__(about_tab_module.AboutTab)
            tab.__init__({}, None)
        finally:
            about_tab_module.AboutTab.__init__ = saved_init
        fake_init.assert_called_once()
        self.assertEqual([cards[0]], [card for card, _, _ in grid.added])
        self.assertTrue(cards[1].deleted)


if __name__ == '__main__':
    unittest.main()
