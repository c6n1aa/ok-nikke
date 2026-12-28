import ast
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import update  # noqa: E402


class TestUpdateConfig(unittest.TestCase):
    def test_missing_config_uses_defaults(self):
        with tempfile.TemporaryDirectory() as folder:
            config = update.load_update_config(folder)
        self.assertEqual(config, update.DEFAULT_UPDATE_CONFIG)

    def test_broken_or_invalid_config_uses_defaults(self):
        with tempfile.TemporaryDirectory() as folder:
            os.makedirs(os.path.join(folder, 'configs'))
            path = os.path.join(folder, update.UPDATE_CONFIG_REL)
            with open(path, 'w', encoding='utf-8') as f:
                f.write('{not json')
            self.assertEqual(update.load_update_config(folder)['channel'], 'auto')
            with open(path, 'w', encoding='utf-8') as f:
                json.dump({'channel': 123, 'pip_index': None, 'custom_git_url': '  '}, f)
            config = update.load_update_config(folder)
        self.assertEqual(config['channel'], 'auto')
        self.assertEqual(config['pip_index'], 'auto')
        self.assertEqual(config['custom_git_url'], '')

    def test_valid_config_overrides_defaults(self):
        with tempfile.TemporaryDirectory() as folder:
            os.makedirs(os.path.join(folder, 'configs'))
            with open(os.path.join(folder, update.UPDATE_CONFIG_REL), 'w', encoding='utf-8') as f:
                json.dump({'channel': 'cnb', 'pip_index': ' https://pypi.tuna.tsinghua.edu.cn/simple '}, f)
            config = update.load_update_config(folder)
        self.assertEqual(config['channel'], 'cnb')
        self.assertEqual(update.resolve_pip_index(config), 'https://pypi.tuna.tsinghua.edu.cn/simple')


class TestResolvePipIndex(unittest.TestCase):
    def test_explicit_mirrors(self):
        self.assertEqual(update.resolve_pip_index({'pip_index': 'pypi'}), '')
        self.assertEqual(update.resolve_pip_index({'pip_index': 'tuna'}), update.PIP_INDEX_CN)

    def test_auto_follows_system_language(self):
        self.assertEqual(update.resolve_pip_index({'pip_index': 'auto'}, language_id=0x04),
                         update.PIP_INDEX_CN)
        self.assertEqual(update.resolve_pip_index({'pip_index': 'auto'}, language_id=0x09), '')

    def test_default_is_auto(self):
        self.assertEqual(update.resolve_pip_index({}, language_id=0x04), update.PIP_INDEX_CN)
        self.assertEqual(update.resolve_pip_index({}, language_id=0x09), '')

    def test_custom_url_passthrough(self):
        custom = 'https://example.com/pypi/simple'
        self.assertEqual(update.resolve_pip_index({'pip_index': custom}), custom)


class TestResolveGitUrl(unittest.TestCase):
    def test_explicit_channels(self):
        self.assertEqual(update.resolve_git_url({'channel': 'github'}), update.GITHUB_GIT_URL)
        self.assertEqual(update.resolve_git_url({'channel': 'CNB'}), update.CNB_GIT_URL)

    def test_custom_channel_falls_back_when_empty(self):
        custom = 'https://example.com/some/repo.git'
        self.assertEqual(update.resolve_git_url({'channel': 'custom', 'custom_git_url': custom}), custom)
        self.assertEqual(update.resolve_git_url({'channel': 'custom', 'custom_git_url': ''}),
                         update.GITHUB_GIT_URL)

    def test_auto_follows_system_language(self):
        self.assertEqual(update.resolve_git_url({'channel': 'auto'}, language_id=0x04), update.CNB_GIT_URL)
        self.assertEqual(update.resolve_git_url({'channel': 'auto'}, language_id=0x09), update.GITHUB_GIT_URL)


class TestRequirementsFingerprint(unittest.TestCase):
    BASE = 'pyside6-essentials==6.11.1\nopencv-python==5.0.0.93\n'

    def test_comments_and_order_do_not_trigger(self):
        shuffled = ('# via ok-script\nopencv-python==5.0.0.93\n\npyside6-essentials==6.11.1\n'
                    '    # indented comment\n')
        self.assertEqual(update.requirements_fingerprint(self.BASE),
                         update.requirements_fingerprint(shuffled))

    def test_version_change_triggers(self):
        self.assertNotEqual(update.requirements_fingerprint(self.BASE),
                            update.requirements_fingerprint('pyside6-essentials==6.12.0\n'
                                                            'opencv-python==5.0.0.93\n'))

    def test_empty_or_comment_only_returns_none(self):
        self.assertIsNone(update.requirements_fingerprint(''))
        self.assertIsNone(update.requirements_fingerprint('# nothing\n\n'))

    def test_pip_flags_are_ignored(self):
        self.assertIsNone(update.requirements_fingerprint('-r other.txt\n'))


class TestPipCommand(unittest.TestCase):
    def test_pip_runs_from_staging_with_the_package_interpreter(self):
        with tempfile.TemporaryDirectory() as folder:
            stage = Path(folder) / '待更新 package'
            pip = stage / 'Lib/site-packages/pip'
            pip.mkdir(parents=True)
            (pip / '__init__.py').touch()
            (pip / '__main__.py').write_text(
                'import json, sys\nprint(json.dumps([sys.prefix, sys.executable, __file__, sys.path]))',
                encoding='utf-8')
            command = update.build_pip_command(sys.executable, str(stage / 'requirements.txt'))
            result = subprocess.run(command, cwd=stage, capture_output=True, check=True)
            prefix, exe, module, paths = json.loads(result.stdout)
            self.assertEqual(Path(prefix), stage)
            self.assertEqual(Path(exe), Path(sys.executable))
            self.assertEqual(Path(module), pip / '__main__.py')
            self.assertNotIn(Path(sys.prefix) / 'Lib/site-packages', map(Path, paths))

    def test_no_deps_is_mandatory(self):
        command = update.build_pip_command('python.exe', 'req.txt')
        self.assertIn('--no-deps', command)
        self.assertIn('-r', command)
        self.assertIn('req.txt', command)

    def test_no_cache_dir_keeps_writes_inside_package(self):
        self.assertIn('--no-cache-dir', update.build_pip_command('python.exe', 'req.txt'))

    def test_index_only_added_when_set(self):
        self.assertNotIn('-i', update.build_pip_command('python.exe', 'req.txt'))
        self.assertNotIn('-i', update.build_pip_command('python.exe', 'req.txt', ''))
        with_index = update.build_pip_command('python.exe', 'req.txt', 'https://mirror/simple')
        self.assertEqual(with_index[with_index.index('-i') + 1], 'https://mirror/simple')


class TestVersionKey(unittest.TestCase):
    def test_numeric_ordering(self):
        tags = ['v0.1.2', 'v0.1.10', 'v0.1.9', 'v0.2.0', 'v1.0.0']
        self.assertEqual(sorted(tags, key=update.version_key),
                         ['v0.1.2', 'v0.1.9', 'v0.1.10', 'v0.2.0', 'v1.0.0'])

    def test_release_is_greater_than_prerelease(self):
        self.assertGreater(update.version_key('v0.2.0'), update.version_key('v0.2.0-beta.1'))

    def test_prerelease_number_ordering(self):
        self.assertGreater(update.version_key('v0.2.0-beta.10'), update.version_key('v0.2.0-beta.2'))

    def test_non_numeric_sorts_lowest(self):
        self.assertLess(update.version_key('dev'), update.version_key('v0.1.0'))


class TestParseRemoteTags(unittest.TestCase):
    OUTPUT = (
        'aaa\trefs/tags/v0.1.2\n'
        'bbb\trefs/tags/v0.1.2^{}\n'
        'ccc\trefs/tags/v0.1.10\n'
        'ddd\trefs/tags/v0.1.0\n'
        'eee\theads/main\n'
        'fff\trefs/tags/v0.1.0^{}\n'
        'garbage line\n'
    )

    def test_filters_annotated_tags_and_sorts_desc(self):
        self.assertEqual(update.parse_remote_tags(self.OUTPUT), ['v0.1.10', 'v0.1.2', 'v0.1.0'])

    def test_empty_output(self):
        self.assertEqual(update.parse_remote_tags(''), [])
        self.assertEqual(update.parse_remote_tags(None), [])


class TestUpdatePreview(unittest.TestCase):
    @staticmethod
    def _snapshot(root):
        return {p.relative_to(root): p.read_bytes() if p.is_file() else None for p in root.rglob('*')}

    def test_preview_has_no_side_effects(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            update.write_version(folder, 'v1.0.0', previous='v0.9.9')
            update.record_failure(folder, 'v1.0.1', '此前失败')
            (root / update.MARKER_REL).write_bytes(b'pending')
            before = self._snapshot(root)
            for flags, expected in (([], '未知'), (['--no-pip'], '跳过'), (['--force-pip'], '强制')):
                with self.subTest(flags=flags), ExitStack() as stack:
                    stdout = stack.enter_context(redirect_stdout(io.StringIO()))
                    blocked = [stack.enter_context(patch.object(update, name)) for name in (
                        'log', 'set_console_title', 'wait_for_process_exit', '_backup_runner',
                        '_write_marker', '_clear_marker', 'Git', 'run_command', '_install_requirements',
                        'write_json', 'write_version', 'clear_failure', 'relaunch_app',
                    )]
                    code = update.main(['--root', folder, '--target', 'v1.0.1', '--dry-run', '--wait-pid', '123',
                                        *flags])
                    self.assertEqual(code, 0)
                    self.assertIn('v1.0.0', stdout.getvalue())
                    self.assertIn('v1.0.1', stdout.getvalue())
                    self.assertIn(expected, stdout.getvalue())
                    for operation in blocked:
                        operation.assert_not_called()
                    self.assertEqual(before, self._snapshot(root))

    def test_preview_missing_target_does_not_create_files(self):
        with tempfile.TemporaryDirectory() as folder, redirect_stderr(io.StringIO()) as stderr:
            self.assertNotEqual(0, update.main(['--root', folder, '--dry-run']))
            self.assertIn('--target', stderr.getvalue())
            self.assertEqual({}, self._snapshot(Path(folder)))


class TestListTagsCommand(unittest.TestCase):
    def test_json_success_and_diagnostic_failure_are_separate(self):
        cases = [
            ('git', 0, '', '', []),
            ('git', 0, TestParseRemoteTags.OUTPUT, '', ['v0.1.10', 'v0.1.2', 'v0.1.0']),
            ('', 0, '', '', 'Git'),
            ('git', 128, '', 'offline', 'offline'),
            ('git', 0, 'invalid output', '', 'Git'),
        ]
        for git, status, output, error, expected in cases:
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as folder, \
                    patch.object(update, 'find_git_exe', return_value=git), \
                    patch.object(update, 'run_command', return_value=(status, output, error)) as run, \
                    redirect_stdout(io.StringIO()) as stdout, redirect_stderr(io.StringIO()) as stderr:
                result = update.main(['--root', folder, '--list-tags'])
                if isinstance(expected, list):
                    self.assertEqual(0, result)
                    self.assertEqual(json.loads(stdout.getvalue()), expected)
                    self.assertEqual('', stderr.getvalue())
                else:
                    self.assertNotEqual(0, result)
                    self.assertEqual('', stdout.getvalue())
                    self.assertIn(expected, stderr.getvalue())
                if not git:
                    run.assert_not_called()


class PortableCase(unittest.TestCase):
    def setUp(self):
        base = tempfile.TemporaryDirectory()
        self.addCleanup(base.cleanup)
        self.root = Path(base.name) / 'ok-nikke'
        self.root.mkdir()
        self.folder = str(self.root)
        env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1', GIT_ALLOW_PROTOCOL='file',
                   GIT_TERMINAL_PROMPT='0')
        self.enterContext(patch.dict(os.environ, env, clear=True))

    def _make_package(self):
        for path in ('main.py', 'update.py', 'ok-nikke.exe', 'python/python.exe', 'python/pythonw.exe',
                     'git/cmd/git.exe'):
            (self.root / path).parent.mkdir(exist_ok=True, parents=True)
            (self.root / path).touch()
        update.write_version(self.folder, 'v1.0.0')


class TestPortableTarget(PortableCase):
    def _assert_blocked(self, reason):
        before = TestUpdatePreview._snapshot(self.root)
        with redirect_stderr(io.StringIO()) as stderr, ExitStack() as stack:
            blocked = [stack.enter_context(patch.object(update, name)) for name in (
                'log', 'Git', 'run_command', 'wait_for_process_exit', '_install_requirements', 'relaunch_app',
            )]
            code = update.main(['--root', self.folder, '--target', 'v1.1.0', '--wait-pid', '123'])
            self.assertNotEqual(0, code)
            self.assertIn(reason, stderr.getvalue())
            for operation in blocked:
                operation.assert_not_called()
        self.assertEqual(before, TestUpdatePreview._snapshot(self.root))

    def test_source_mixed_incomplete_and_linked_worktree_are_rejected(self):
        self._assert_blocked('版本')
        self._make_package()
        self.assertEqual('', update.update_target_error(self.folder))
        with patch.dict(os.environ, {'GIT_DIR': 'elsewhere'}):
            self._assert_blocked('环境变量')
        (self.root.parent / '.git').mkdir()
        self._assert_blocked('其他 Git 工作区')
        (self.root / '.git').write_text('gitdir: ../.git/worktrees/one', encoding='utf-8')
        self._assert_blocked('工作树')
        (self.root / '.venv').mkdir()
        self._assert_blocked('开发环境')

    def test_missing_bundled_files_are_rejected(self):
        for path in ('ok-nikke.exe', 'python/python.exe', 'python/pythonw.exe', 'git/cmd/git.exe'):
            with self.subTest(path=path):
                self._make_package()
                (self.root / path).unlink()
                self._assert_blocked('缺少')

    def test_existing_repo_requires_local_identity_and_clean_status(self):
        self._make_package()
        (self.root / '.git').mkdir()
        updater = 'user.name ok-nikke-update\nuser.email update@ok-nikke.local'
        for responses, reason in (
            ([(0, str(self.root.parent), '')], '属于当前便携包'),
            ([(0, self.folder, ''), (0, 'user.name Developer', '')], '更新器'),
            ([(0, self.folder, ''), (0, updater, ''), (1, '', 'failed')], '修改状态'),
            ([(0, self.folder, ''), (0, updater, ''), (0, ' M main.py', '')], '本地修改'),
            ([(0, self.folder, ''), (0, updater, ''), (0, '?? local.py', '')], '未跟踪'),
        ):
            with self.subTest(reason=reason), patch.object(update, 'run_command', side_effect=responses) as run, \
                    patch.object(update, 'Git') as git, redirect_stderr(io.StringIO()) as stderr:
                code = update.main(['--root', self.folder, '--target', 'v0.9.0'])
                self.assertNotEqual(0, code)
                self.assertIn(reason, stderr.getvalue())
                git.assert_not_called()
                for call in run.call_args_list:
                    self.assertIn('--no-optional-locks', call.args[0])
                    self.assertIn(call.args[0][2], ('config', 'status', 'rev-parse'))
                self.assertFalse((self.root / 'logs').exists())

    def test_first_update_mirror_switch_and_downgrade_on_local_history(self):
        git_exe = shutil.which('git')
        if not git_exe:
            self.skipTest('需要本地 Git')
        self._make_package()
        remote = self.root.parent / 'remote'
        remote.mkdir()

        def git(*args, cwd=remote):
            return subprocess.run([git_exe, *args], cwd=cwd, capture_output=True, check=True,
                                  encoding='utf-8').stdout.strip()

        git('init', '-q')
        git('config', 'user.name', 'test')
        git('config', 'user.email', 'test@example.invalid')
        image = Path('tests/images/example.png')
        for base in (remote, self.root):
            (base / '.gitignore').write_text('ok-nikke.exe\n', encoding='utf-8')
            (base / 'update.py').touch()
            (base / image.parent).mkdir(parents=True)
            (base / image).write_bytes(b'fixture')
        old_dep = self.root / 'python/Lib/site-packages/legacy/__init__.py'
        old_dep.parent.mkdir(parents=True)
        old_dep.write_bytes(b'legacy')
        config = self.root / 'configs/preferences.json'
        config.parent.mkdir(exist_ok=True)
        config.write_text('{}', encoding='utf-8')
        (remote / 'main.py').write_text('github', encoding='utf-8')
        git('add', '-A')
        git('commit', '-qm', 'base')
        git('update-index', '--add', '--cacheinfo', f'160000,{git("rev-parse", "HEAD")},ok_templates')
        (remote / '.gitmodules').write_text('[submodule "ok_templates"]\n\tpath = ok_templates\n\turl = ./unused\n',
                                            encoding='utf-8')
        (self.root / 'ok_templates').mkdir()
        shutil.copyfile(remote / '.gitmodules', self.root / '.gitmodules')
        git('add', '.gitmodules')
        git('commit', '-qm', 'github')
        git('tag', '-a', 'v1.1.0', '-m', 'github')
        git('update-index', '--force-remove', 'ok_templates')
        (remote / '.gitmodules').unlink()
        (remote / image).unlink()
        (remote / '.gitignore').write_text('ok-nikke.exe\n/tests/images/\n', encoding='utf-8')
        (remote / 'main.py').write_text('cnb', encoding='utf-8')
        (remote / 'mirror-only.txt').touch()
        git('add', '-A')
        git('commit', '-qm', 'cnb')
        git('tag', 'v1.2.0')

        self.enterContext(patch.object(update, 'pause_before_exit'))
        self.enterContext(patch.object(update, 'set_console_title'))
        pip = self.enterContext(patch.object(update, '_install_requirements'))
        launch = self.enterContext(patch.object(update, 'relaunch_app'))
        options = ['--root', self.folder, '--git-exe', git_exe, '--git-url', str(remote),
                   '--no-relaunch', '--no-pip']
        for tag, content in [('v1.2.0', 'cnb'), ('v1.1.0', 'github')] * 2:
            with redirect_stdout(io.StringIO()) as stdout, redirect_stderr(io.StringIO()) as stderr:
                code = update.main([*options, '--target', tag])
            self.assertEqual(0, code, stdout.getvalue() + stderr.getvalue())
            self.assertEqual(tag, update.read_version(self.folder))
            self.assertEqual(content, (self.root / 'main.py').read_text(encoding='utf-8'))
            self.assertEqual(content == 'cnb', (self.root / 'mirror-only.txt').exists())
            self.assertEqual(content == 'github',
                             git('ls-files', '-s', 'ok_templates', cwd=self.root).startswith('160000'))
            self.assertTrue((self.root / 'ok-nikke.exe').exists())
            if tag == 'v1.1.0':
                self.assertEqual(b'fixture', (self.root / image).read_bytes())
            else:
                self.assertFalse((self.root / image).exists())
                self.assertEqual('', git('ls-files', '--', 'tests/images', cwd=self.root))
            self.assertEqual(b'legacy', old_dep.read_bytes())
            self.assertEqual('{}', config.read_text(encoding='utf-8'))
            self.assertEqual('', update.update_target_error(self.folder, git_exe))

        with (self.root / '.git/info/exclude').open('a', encoding='utf-8') as f:
            f.write('mirror-only.txt\n')
        local_file = self.root / 'mirror-only.txt'
        local_file.write_bytes(b'personal')
        self.assertEqual('', update.update_target_error(self.folder, git_exe))
        with redirect_stdout(io.StringIO()):
            self.assertNotEqual(0, update.main([*options, '--target', 'v1.2.0']))
        self.assertEqual(b'personal', local_file.read_bytes())
        self.assertEqual('v1.1.0', update.read_version(self.folder))
        (self.root / 'main.py').write_text('local edit', encoding='utf-8')
        self.assertIn('本地修改', update.update_target_error(self.folder, git_exe))
        pip.assert_not_called()
        launch.assert_not_called()


class TestUpdateRollback(PortableCase):
    def setUp(self):
        super().setUp()
        git = shutil.which('git')
        if not git:
            self.skipTest('需要本地 Git')
        self.git = git
        self._make_package()
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(patch.object(update, 'pause_before_exit'))
        self.enterContext(patch.object(update, 'set_console_title'))
        self.launch = self.enterContext(patch.object(update, 'relaunch_app'))
        self.dep = self.root / 'python/Lib/site-packages/demo.py'
        self.script = self.root / 'python/Scripts/demo.exe'
        self.config = self.root / 'configs/preferences.json'
        self.budget = self.root / 'configs/outpost_gem_budget.sqlite3'
        for path in (self.dep, self.script, self.config, self.budget):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'original')
        self.prev = self.root / update.PREV_VERSION_FILE
        self.prev.write_bytes(b'v0.9.0\r\n')
        remote = self.root.parent / 'remote'
        remote.mkdir()
        for folder, number in ((self.root, 1), (remote, 2)):
            (folder / '.gitignore').write_text('ok-nikke.exe\n', encoding='utf-8')
            (folder / 'main.py').write_bytes(str(number).encode())
            (folder / 'update.py').touch()
            (folder / 'requirements.txt').write_text(f'demo=={number}\n', encoding='utf-8')
        for args in (['init'], ['add', '-A'], ['-c', 'user.name=test', '-c', 'user.email=test@example.invalid',
                                               'commit', '-qm', 'target'], ['tag', 'v1.1.0']):
            subprocess.run([git, *args], cwd=remote, check=True, capture_output=True)
        self.args = ['--root', self.folder, '--git-exe', git, '--git-url', str(remote),
                     '--pip-attempts', '1', '--target', 'v1.1.0']
        self.pip_results = iter(())
        run = update.run_command

        def offline(command, cwd, **kwargs):
            if command[0] != str(self.root / 'python/python.exe'):
                return run(command, cwd, **kwargs)
            self.assertIn('--no-deps', command)
            stage = Path(command[command.index('--prefix') + 1])
            self.assertEqual(stage.parent, self.root / 'python')
            for path in (self.dep, self.script):
                copy = stage / path.relative_to(stage.parent)
                self.assertEqual(copy.read_bytes(), b'original')
                copy.write_bytes(b'updated')
                self.assertEqual(path.read_bytes(), b'original')
            return next(self.pip_results, 0), '', 'interrupted'

        self.enterContext(patch.object(update, 'run_command', side_effect=offline))

    def assert_original(self):
        self.assertEqual(update.read_version(self.folder), 'v1.0.0')
        self.assertEqual(self.prev.read_bytes(), b'v0.9.0\r\n')
        self.assertEqual((self.root / 'main.py').read_bytes(), b'1')
        for path in (self.dep, self.script, self.config, self.budget):
            self.assertEqual(path.read_bytes(), b'original')
        self.assertFalse((self.root / update.MARKER_REL).exists())
        self.assertFalse(list((self.root / 'python').glob('.update-*')))
        self.assertTrue((self.root / update.FAILED_REL).is_file())
        self.assertEqual('', update.update_target_error(self.folder, self.git))

    def test_download_install_and_checkout_failures_keep_old_package(self):
        self.assertEqual(1, update.main([*self.args, '--target', 'v9.9.9']))
        self.assert_original()
        self.pip_results = iter([1])
        self.assertEqual(1, update.main(self.args))
        self.assert_original()
        with patch.object(update, '_checkout', side_effect=PermissionError('locked')):
            self.assertEqual(1, update.main(self.args))
        self.assert_original()
        self.assertEqual(self.launch.call_count, 3)

    def test_pip_retry_discards_partial_install(self):
        self.pip_results = iter([1, 0])
        with patch.object(update.time, 'sleep') as sleep:
            self.assertEqual(0, update.main([*self.args, '--pip-attempts', '2']))
        sleep.assert_called_once()
        self.assertEqual(self.dep.read_bytes(), b'updated')
        self.assertEqual(self.script.read_bytes(), b'updated')

    def test_locked_scripts_mid_switch_restores_both_directories(self):
        rename = Path.rename

        def locked(path, target):
            if path.name == 'Scripts' and target == self.script.parent:
                raise PermissionError('locked scripts')
            return rename(path, target)

        with patch.object(Path, 'rename', locked):
            self.assertEqual(1, update.main(self.args))
        self.assertIn('locked scripts', (self.root / update.FAILED_REL).read_text(encoding='utf-8'))
        self.assert_original()
        self.launch.assert_called_once()

    def test_unchanged_requirements_skip_staging_during_downgrade(self):
        (self.root / 'requirements.txt').write_text('# old comment\ndemo==2\n', encoding='utf-8')
        update.write_version(self.folder, 'v1.2.0')
        with patch.object(update, '_install_requirements') as install:
            self.assertEqual(0, update.main(self.args))
        install.assert_not_called()
        self.assertEqual(update.read_version(self.folder), 'v1.1.0')
        self.assertEqual(self.prev.read_bytes(), b'v1.2.0\n')
        self.assertEqual(self.dep.read_bytes(), b'original')
        self.launch.assert_called_once()

    def test_version_replace_failure_restores_code_scripts_and_previous_version(self):
        replace = os.replace

        def full_disk(source, target):
            if target == self.root / update.VERSION_FILE:
                self.assertEqual(self.dep.read_bytes(), b'updated')
                self.assertEqual((self.root / 'main.py').read_bytes(), b'2')
                self.assertEqual(self.prev.read_bytes(), b'v1.0.0\n')
                raise OSError('disk full')
            replace(source, target)

        with patch.object(os, 'replace', side_effect=full_disk):
            self.assertEqual(1, update.main(self.args))
        self.assertIn('disk full', (self.root / update.FAILED_REL).read_text(encoding='utf-8'))
        self.assert_original()
        self.launch.assert_called_once()

    def test_relaunch_failure_rolls_back_then_retry_succeeds(self):
        self.launch.side_effect = [OSError('launch failed'), None]
        self.assertEqual(1, update.main(self.args))
        self.assertEqual(self.launch.call_count, 2)
        self.assert_original()
        self.assertEqual(0, update.main([*self.args, '--no-relaunch']))
        self.assertEqual(update.read_version(self.folder), 'v1.1.0')
        self.assertEqual((self.root / 'main.py').read_bytes(), b'2')
        self.assertEqual(self.dep.read_bytes(), b'updated')
        self.assertEqual(self.script.read_bytes(), b'updated')
        self.assertFalse((self.root / update.FAILED_REL).exists())
        self.assertFalse(list((self.root / 'python').glob('.update-*')))

    def test_unconfirmed_rollback_keeps_diagnostics_without_relaunch(self):
        with patch.object(update, 'write_version', side_effect=OSError('disk full')), \
                patch.object(update, '_restore_checkout', side_effect=PermissionError('locked')):
            self.assertEqual(1, update.main(self.args))
        self.launch.assert_not_called()
        self.assertIn('回滚未完成', (self.root / update.FAILED_REL).read_text(encoding='utf-8'))
        self.assertFalse((self.root / update.MARKER_REL).exists())
        self.assertTrue(list((self.root / 'python').glob('.update-*')))
        self.assertEqual(self.config.read_bytes(), b'original')
        self.assertEqual(self.budget.read_bytes(), b'original')


class TestVersionFile(unittest.TestCase):
    def test_read_strips_utf8_bom(self):
        with tempfile.TemporaryDirectory() as folder:
            with open(os.path.join(folder, update.VERSION_FILE), 'w', encoding='utf-8-sig') as f:
                f.write('v0.2.0\n')
            self.assertEqual(update.read_version(folder), 'v0.2.0')

    def test_read_write_roundtrip_with_previous(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(update.read_version(folder), '')
            update.write_version(folder, 'v0.2.0', previous='v0.1.2')
            self.assertEqual(update.read_version(folder), 'v0.2.0')
            with open(os.path.join(folder, update.PREV_VERSION_FILE), encoding='utf-8') as f:
                self.assertEqual(f.read().strip(), 'v0.1.2')
            update.write_version(folder, 'v0.2.1')
            self.assertEqual(update.read_version(folder), 'v0.2.1')


class TestFindGitExe(unittest.TestCase):
    def test_prefers_bundled_portable_git(self):
        with tempfile.TemporaryDirectory() as folder:
            bundled = os.path.join(folder, 'git', 'cmd', 'git.exe')
            os.makedirs(os.path.dirname(bundled))
            with open(bundled, 'w', encoding='utf-8') as f:
                f.write('fake')
            self.assertEqual(update.find_git_exe(folder), bundled)

    def test_explicit_path_wins(self):
        with tempfile.TemporaryDirectory() as folder:
            explicit = os.path.join(folder, 'my-git.exe')
            with open(explicit, 'w', encoding='utf-8') as f:
                f.write('fake')
            self.assertEqual(update.find_git_exe(folder, explicit), explicit)


class TestWaitForProcessExit(unittest.TestCase):
    def test_zero_pid_returns_immediately(self):
        self.assertTrue(update.wait_for_process_exit(0))

    def test_dead_pid_counts_as_exited(self):
        self.assertTrue(update.wait_for_process_exit(0xFFFFFFF0, timeout=0.5))


class TestGuardrails(unittest.TestCase):
    def test_only_stdlib_imports(self):
        with open(os.path.join(ROOT, 'update.py'), encoding='utf-8') as f:
            tree = ast.parse(f.read())
        modules = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                modules.add(node.module.split('.')[0])
        third_party = sorted(name for name in modules
                             if name != '__future__' and name not in sys.stdlib_module_names)
        self.assertEqual(third_party, [], f'update.py 只能使用标准库，发现第三方依赖: {third_party}')

    def test_version_files_are_gitignored(self):
        with open(os.path.join(ROOT, '.gitignore'), encoding='utf-8') as f:
            lines = {line.strip() for line in f}
        for name in (update.VERSION_FILE, update.PREV_VERSION_FILE, 'git/'):
            self.assertIn(name, lines, f'{name} 必须加入 .gitignore')

    def test_launcher_sources_are_tracked(self):
        if not shutil.which('git') or not os.path.exists(os.path.join(ROOT, '.git')):
            self.skipTest('不是 git 工作区')
        required = ['launcher/launcher.c', 'launcher/launcher.manifest', 'launcher/launcher.rc',
                    'launcher/build.py']
        tracked = subprocess.run(['git', 'ls-files', '--error-unmatch', *required],
                                 cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(tracked.returncode, 0, f'未被 git 跟踪：{tracked.stderr.strip()}')
        for path in required:
            with self.subTest(path=path):
                self._assert_not_ignored(path)

    def _assert_not_ignored(self, path):
        result = subprocess.run(['git', 'check-ignore', '--no-index', '--quiet', '--', path],
                                cwd=ROOT, capture_output=True, text=True)
        if result.returncode == 0:
            self.fail(f'{path} 命中忽略规则')
        self.assertEqual(result.returncode, 1,
                         f'{path} 的 git check-ignore 失败 ({result.returncode}): {result.stderr.strip()}')

    def test_ignore_check_distinguishes_ignored_file_and_git_error(self):
        path = 'launcher/launcher.manifest'
        for code, expected in ((0, '命中忽略规则'), (128, 'fatal: invalid arguments')):
            with self.subTest(code=code), patch.object(subprocess, 'run') as run:
                run.return_value = subprocess.CompletedProcess([], code, '', 'fatal: invalid arguments' if code else '')
                with self.assertRaisesRegex(AssertionError, f'{path}.*{expected}'):
                    self._assert_not_ignored(path)
                run.assert_called_once_with(['git', 'check-ignore', '--no-index', '--quiet', '--', path],
                                            cwd=ROOT, capture_output=True, text=True)


class TestFailureRecordAndConsole(unittest.TestCase):
    def test_progress_is_written_to_log(self):
        with tempfile.TemporaryDirectory() as folder:
            update.progress(folder, 3, '安装依赖…')
            with open(os.path.join(folder, update.LOG_REL), encoding='utf-8') as f:
                text = f.read()
        self.assertIn(f'[3/{update.TOTAL_STEPS}]', text)
        self.assertIn('安装依赖', text)

    def test_failure_record_roundtrip(self):
        with tempfile.TemporaryDirectory() as folder:
            update.record_failure(folder, 'v9.9.9', '下载失败：网络不可达')
            with open(os.path.join(folder, update.FAILED_REL), encoding='utf-8') as f:
                data = json.load(f)
            self.assertEqual('v9.9.9', data['target'])
            self.assertEqual('下载失败：网络不可达', data['reason'])
            update.clear_failure(folder)
            self.assertFalse(os.path.exists(os.path.join(folder, update.FAILED_REL)))
            update.clear_failure(folder)

    def test_console_helpers_do_not_raise_without_console(self):
        with tempfile.TemporaryDirectory() as folder:
            update.set_console_title('ok-nikke test')
            update.pause_before_exit(folder, seconds=0)


if __name__ == '__main__':
    unittest.main()
