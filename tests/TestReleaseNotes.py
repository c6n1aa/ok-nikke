# pyright: reportOptionalMemberAccess=false

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from src.update_config import release_notes_text

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / '.github' / 'scripts' / 'release_notes.py'

spec = importlib.util.spec_from_file_location('release_notes', SCRIPT)
release_notes = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = release_notes
spec.loader.exec_module(release_notes)


def commit(subject, body=''):
    return release_notes.parse_commit(subject, body)


class TestParseCommit(unittest.TestCase):
    def test_conventional_with_scope(self):
        parsed = commit('feat(outpost): open the wipe-out dialog in one place')
        self.assertEqual(parsed.type, 'feat')
        self.assertEqual(parsed.scope, 'outpost')
        self.assertEqual(parsed.desc, 'open the wipe-out dialog in one place')
        self.assertFalse(parsed.breaking)

    def test_bang_marks_breaking(self):
        self.assertTrue(commit('refactor(update)!: drop the custom URL channel').breaking)

    def test_body_breaking_change_marks_breaking(self):
        parsed = commit('feat(api): rework config', 'BREAKING CHANGE: configs moved')
        self.assertTrue(parsed.breaking)

    def test_non_conventional_keeps_raw_subject(self):
        parsed = commit('Trim README to title, ok-script credit')
        self.assertEqual(parsed.type, '')
        self.assertEqual(parsed.desc, 'Trim README to title, ok-script credit')


class TestRenderBody(unittest.TestCase):
    def render(self, commits, **kwargs):
        options = {'tag': 'v0.3.0', 'prev_tag': 'v0.2.0', 'repo': 'o/r'}
        options.update(kwargs)
        return release_notes.render_body(commits, **options)

    def test_sections_are_ordered_and_noise_filtered(self):
        body = self.render([
            commit('fix(outpost): stop the advise timer from resetting'),
            commit('docs: refresh the guides'),
            commit('feat(i18n): add Japanese locale'),
            commit('perf(ocr): cache the model'),
            commit('refactor(demo): rewrite the config strings'),
        ])
        self.assertLess(body.index('#### 新功能'), body.index('#### 问题修复'))
        self.assertLess(body.index('#### 问题修复'), body.index('#### 性能优化'))
        self.assertIn('- **i18n**: add Japanese locale', body)
        self.assertIn('#### 其他改动', body)
        self.assertIn('- **demo**: rewrite the config strings', body)
        self.assertNotIn('refresh the guides', body)

    def test_noise_only_falls_back_to_other_section(self):
        body = self.render([commit('docs: refresh the guides'), commit('chore: bump the submodule')])
        self.assertIn('#### 其他改动', body)
        self.assertIn('- refresh the guides', body)

    def test_breaking_entries_are_hoisted(self):
        body = self.render([
            commit('refactor(update)!: drop the custom URL channel'),
            commit('feat(i18n): add Japanese locale'),
        ])
        self.assertIn('#### 不兼容变更', body)
        self.assertLess(body.index('#### 不兼容变更'), body.index('#### 新功能'))
        self.assertEqual(body.count('drop the custom URL channel'), 1)

    def test_empty_range_says_no_changes(self):
        body = self.render([])
        self.assertIn('本次发布没有需要列出的变更。', body)

    def test_first_release_has_no_compare_link(self):
        body = self.render([], prev_tag=None)
        self.assertIn('首个版本发布。', body)
        self.assertNotIn('完整变更记录', body)

    def test_prerelease_gets_a_notice(self):
        self.assertIn('预发布', self.render([], tag='v0.3.0-beta.1'))

    def test_launcher_change_adds_a_reinstall_hint(self):
        self.assertIn('请重新下载完整便携包', self.render([], launcher_changed=True))

    def test_handwritten_body_wins_and_skips_the_hint(self):
        body = self.render([commit('feat(i18n): add Japanese locale')], handwritten='- 手写条目', launcher_changed=True)
        self.assertIn('- 手写条目', body)
        self.assertNotIn('add Japanese locale', body)
        self.assertNotIn('请重新下载完整便携包', body)

    def test_download_and_compare_links(self):
        body = self.render([])
        self.assertIn('https://github.com/o/r/releases/download/v0.3.0/ok-nikke-win32-portable.zip', body)
        self.assertIn('[v0.2.0...v0.3.0](https://github.com/o/r/compare/v0.2.0...v0.3.0)', body)


class TestRenderChangelog(unittest.TestCase):
    def render(self, commits, **kwargs):
        options = {'tag': 'v0.3.0', 'prev_tag': 'v0.2.0'}
        options.update(kwargs)
        return release_notes.render_changelog(commits, **options)

    def test_section_without_headings_or_links(self):
        text = self.render([commit('feat(i18n): add Japanese locale')])
        self.assertIn('#### 新功能', text)
        self.assertIn('- **i18n**: add Japanese locale', text)
        self.assertNotIn('### 更新日志', text)
        self.assertNotIn('下载说明', text)

    def test_handwritten_wins_and_no_launcher_hint(self):
        text = self.render([commit('feat(a): x')], handwritten='- 手写条目', launcher_hint=True)
        self.assertEqual('- 手写条目', text)

    def test_launcher_hint_is_appended_as_a_bullet(self):
        text = self.render([commit('feat(a): x')], launcher_hint=True)
        self.assertIn(f'- {release_notes.LAUNCHER_HINT}', text)

    def test_first_release(self):
        self.assertEqual('首个版本发布。', self.render([], prev_tag=None))
        self.assertEqual('First release.', self.render([], prev_tag=None, english=True))

    def test_bilingual_review_requires_two_distinct_bodies(self):
        for sample in ('', '- 修复了', '### 更新日志\n- 中文',
                       '### 更新日志\n#### 修复\n### Release Notes\n- Fixed.',
                       '### 更新日志\n- Fixed.\n### Release Notes\n- Fixed.',
                       '### 更新日志\n- 修复。\n### Release Notes\n#### Bug fixes',
                       '### 更新日志\n- 修复。\n- copied\n### Release Notes\n- copied'):
            with self.subTest(text=sample), self.assertRaises(ValueError):
                release_notes.validate_bilingual(sample)


class TestGitBacked(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.git('-c', 'init.defaultBranch=main', 'init', '-q')

    def git(self, *args):
        subprocess.run(
            ['git', '-c', 'user.name=test', '-c', 'user.email=test@example.com',
             '-c', 'commit.gpgsign=false', '-C', str(self.root), *args],
            check=True, capture_output=True, text=True,
        )

    def commit_all(self, subject):
        self.git('commit', '-q', '--allow-empty', '-m', subject)

    def test_prev_tag_range_and_launcher_detection(self):
        self.commit_all('feat(a): first')
        self.git('tag', '-a', 'v0.1.0', '-m', 'v0.1.0')
        (self.root / 'launcher').mkdir()
        (self.root / 'launcher' / 'launcher.c').write_text('int main(void) { return 0; }\n', encoding='utf-8')
        self.git('add', 'launcher/launcher.c')
        self.commit_all('fix(b): second')
        self.git('tag', '-a', 'v0.2.0', '-m', 'v0.2.0')

        self.assertIsNone(release_notes.find_prev_tag(self.root, 'v0.1.0'))
        self.assertEqual(release_notes.find_prev_tag(self.root, 'v0.2.0'), 'v0.1.0')

        commits = release_notes.read_commits(self.root, 'v0.1.0', 'v0.2.0')
        self.assertEqual([c.desc for c in commits], ['second'])

        self.assertFalse(release_notes.launcher_changed(self.root, None, 'v0.1.0'))
        self.assertTrue(release_notes.launcher_changed(self.root, 'v0.1.0', 'v0.2.0'))

        body = release_notes.build_body(self.root, 'v0.2.0', 'o/r')
        self.assertIn('- **b**: second', body)
        self.assertIn('请重新下载完整便携包', body)
        self.assertIn('**完整变更记录**', body)

    def test_changelog_is_generated_before_the_tag_exists(self):
        self.commit_all('feat(a): first')
        self.git('tag', '-a', 'v0.1.0', '-m', 'v0.1.0')
        (self.root / 'launcher').mkdir()
        (self.root / 'launcher' / 'launcher.c').write_text('int main(void) { return 0; }\n', encoding='utf-8')
        self.git('add', 'launcher/launcher.c')
        self.commit_all('fix(b): second')

        self.assertEqual('HEAD', release_notes.resolve_end_ref(self.root, 'v0.2.0'))
        self.assertEqual('v0.1.0', release_notes.resolve_end_ref(self.root, 'v0.1.0'))

        text = release_notes.build_changelog(self.root, 'v0.2.0')
        self.assertIn('- **b**: second', text)
        self.assertIn(f'- {release_notes.LAUNCHER_HINT}', text)
        self.assertIn(f'- {release_notes.ENGLISH_LAUNCHER_HINT}', text)
        self.assertIn('### 更新日志\n\n#### 问题修复', text)
        self.assertIn('### Release Notes\n\n#### Bug fixes', text)
        with self.assertRaises(ValueError):
            release_notes.validate_bilingual(text)

        self.git('tag', '-a', 'v0.2.0', '-m', 'v0.2.0')
        self.assertEqual(text, release_notes.build_changelog(self.root, 'v0.2.0'))

    def test_cli_changelog_only_creates_the_directory(self):
        self.commit_all('feat(a): first')
        self.git('tag', '-a', 'v0.1.0', '-m', 'v0.1.0')
        self.commit_all('fix(b): second')
        out = self.root / 'changelog' / 'v0.2.0.md'
        release_notes.main(['--root', str(self.root), '--tag', 'v0.2.0',
                            '--changelog-only', '--out', str(out)])
        text = out.read_text(encoding='utf-8')
        self.assertIn('- **b**: second', text)
        self.assertNotIn('下载说明', text)
        self.assertLess(text.index('### 更新日志'), text.index('### Release Notes'))

    def test_stage_changelog_rotates_notes_and_preserves_tagged_text(self):
        folder = self.root / 'changelog'
        folder.mkdir()
        (folder / 'v0.1.0.md').write_text('- 旧版手写日志\n', encoding='utf-8')
        (folder / 'README.md').write_text('keep', encoding='utf-8')
        self.git('add', 'changelog')
        self.commit_all('feat: first')
        self.git('tag', 'v0.1.0')
        draft = folder / 'v0.3.0.md'
        draft.write_text('unpublished draft', encoding='utf-8')
        previous = 'v0.1.0'
        for tag in ('v0.2.0-alpha.1', 'v0.2.0-beta.1', 'v0.2.0'):
            args = ['--root', str(self.root), '--tag', tag]
            current = folder / f'{tag}.md'
            current.write_text(f'### 更新日志\n修复 {tag}\n### Release Notes\nFixed {tag}', encoding='utf-8-sig')
            release_notes.main([*args, '--check-bilingual'])
            release_notes.build_body(self.root, tag, 'o/r')
            self.assertTrue((folder / f'{previous}.md').exists())
            for _ in range(2):
                self.assertEqual(0, release_notes.main([*args, '--stage-changelog']))
            self.assertFalse((folder / f'{previous}.md').exists())
            self.assertEqual(draft.read_text(), 'unpublished draft')
            self.assertEqual(release_notes.run_git(self.root, 'ls-files').splitlines(),
                             ['changelog/README.md', f'changelog/{tag}.md'])
            self.commit_all('chore: release')
            self.assertEqual(0, release_notes.main([*args, '--check-release']))
            self.git('tag', tag)
            previous = tag
        self.assertIn('旧版手写日志', release_notes.build_body(self.root, 'v0.1.0', 'o/r'))

    def test_cleanup_requires_reviewed_notes_and_unchanged_tagged_history(self):
        folder = self.root / 'changelog'
        folder.mkdir()
        old = folder / 'v0.1.0.md'
        old.write_bytes(b'original')
        self.git('add', 'changelog')
        self.commit_all('feat: first')
        self.git('tag', 'v0.1.0')
        tag = 'v0.2.0'
        current = folder / f'{tag}.md'
        with self.assertRaises(ValueError):
            release_notes.stage_changelog(self.root, tag)
        current.write_bytes(b'draft')
        with self.assertRaises(ValueError):
            release_notes.stage_changelog(self.root, tag)
        self.assertEqual(old.read_bytes(), b'original')
        current.write_text('### 更新日志\n修复\n### Release Notes\nFixed', encoding='utf-8')
        old.write_bytes(b'edited')
        with self.assertRaisesRegex(ValueError, '不一致'):
            release_notes.stage_changelog(self.root, tag)
        self.assertEqual(old.read_bytes(), b'edited')
        self.assertEqual(release_notes.run_git(self.root, 'diff', '--cached', '--name-only'), '')
        self.git('add', 'changelog')
        self.commit_all('chore: keep both logs')
        with self.assertRaisesRegex(ValueError, '只保留'):
            release_notes.check_release(self.root, tag)

    def test_reviewed_log_survives_packaging_and_cnb_body_without_duplicate_titles(self):
        self.commit_all('fix(about): raw commit summary')
        tag = 'v0.2.0-beta.1'
        notes = self.root / 'changelog' / f'{tag}.md'
        notes.parent.mkdir()
        reviewed = ('### 更新日志\n\n#### 问题修复\n\n- 修复了清单显示。\n\n'
                    '### Release Notes\n\n#### Bug fixes\n\n- Fixed shopping lists.\n')
        notes.write_text(reviewed, encoding='utf-8-sig')
        initial = notes.read_bytes()
        args = ['--root', str(self.root), '--tag', tag]
        self.assertEqual(0, release_notes.main([*args, '--check-bilingual']))
        release = self.root / 'release_notes.md'
        self.assertFalse(release.exists())
        self.assertEqual(0, release_notes.main([*args, '--out', str(release)]))
        self.assertEqual(initial, notes.read_bytes())
        body = release.read_text(encoding='utf-8')
        self.assertEqual(1, body.count('### 更新日志'))
        self.assertEqual(1, body.count('### Release Notes'))
        self.assertIn('prerelease', body)
        self.assertNotIn('raw commit summary', body)
        for locale, expected in (('zh_CN', '【问题修复】\n• 修复了清单显示。'),
                                 ('en_US', 'Bug fixes\n• Fixed shopping lists.')):
            self.assertEqual(expected, release_notes_text(reviewed, locale))
            self.assertEqual(expected, release_notes_text(body, locale))

    def test_handwritten_file_overrides_git_log(self):
        self.commit_all('feat(a): first')
        self.git('tag', '-a', 'v0.1.0', '-m', 'v0.1.0')
        changelog = self.root / 'changelog'
        changelog.mkdir()
        (changelog / 'v0.1.0.md').write_text('- 面向用户的手写说明\n', encoding='utf-8')

        body = release_notes.build_body(self.root, 'v0.1.0', 'o/r')
        self.assertIn('- 面向用户的手写说明', body)
        self.assertNotIn('first', body)


if __name__ == '__main__':
    unittest.main()
