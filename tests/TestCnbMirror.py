import os
import runpy
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / '.github' / 'scripts' / 'sync_cnb.py'
sync_mirror = runpy.run_path(str(SCRIPT))['sync_mirror']


class TestCnbMirror(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = root / 'source'
        self.remote = root / 'mirror.git'
        self.env = dict(os.environ, GIT_AUTHOR_NAME='Test', GIT_COMMITTER_NAME='Test',
                        GIT_AUTHOR_EMAIL='test@example.org', GIT_COMMITTER_EMAIL='test@example.org',
                        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1', GIT_ALLOW_PROTOCOL='file')
        self.git(root, 'init', '-q', '-b', 'main', str(self.source))
        self.git(root, 'init', '-q', '--bare', '-b', 'main', str(self.remote))
        self.notes = self.source / 'release_notes.md'
        self.notes.write_bytes('本次发布说明\n'.encode())
        (self.source / '.gitignore').write_bytes(b'release_notes.md\n')
        (self.source / 'obsolete.txt').write_bytes(b'old')
        self.release('v1.0.0')

    def git(self, repo, *args):
        return subprocess.check_output(['git', *args], cwd=repo, env=self.env).decode().strip()

    def release(self, tag, gitlink=None):
        self.git(self.source, 'add', '-A')
        if gitlink:
            self.git(self.source, 'update-index', '--add', '--cacheinfo', '160000', gitlink, 'ok_templates')
        self.git(self.source, 'commit', '-qm', tag)
        self.git(self.source, 'tag', '-a', tag, '-m', tag)

    def sync(self, tag):
        return sync_mirror(self.source, tag, str(self.remote), env=self.env)

    def test_sync_exact_tag_tree_and_preserve_history(self):
        first = self.sync('v1.0.0')
        self.assertEqual(self.git(self.remote, 'show', 'v1.0.0:changelog/v1.0.0.md'), '本次发布说明')
        (self.source / 'obsolete.txt').unlink()
        (self.source / 'uv.lock').write_bytes(b'locked')
        (self.source / 'changelog').mkdir()
        (self.source / 'changelog/v1.1.0.md').write_bytes(b'handwritten')
        link = self.git(self.source, 'rev-parse', 'HEAD')
        self.release('v1.1.0', gitlink=link)
        (self.source / 'uv.lock').write_bytes(b'newer')
        self.git(self.source, 'commit', '-qam', 'after tagging')
        (self.source / 'build.exe').write_bytes(b'untracked')
        screenshots = self.source / 'tests/images'
        screenshots.mkdir(parents=True)
        (screenshots / 'main.png').write_bytes(b'local fixture')
        before = self.git(self.source, 'status', '--porcelain')

        second = self.sync('v1.1.0')
        self.assertEqual(self.git(self.remote, 'rev-parse', 'main', 'v1.1.0', 'main^', 'v1.0.0').splitlines(),
                         [second, second, first, first])
        self.assertEqual(self.git(self.source, 'status', '--porcelain'), before)
        self.assertEqual(self.git(self.remote, 'ls-tree', '-r', 'v1.1.0', '--', 'tests/images'), '')
        self.assertEqual((screenshots / 'main.png').read_bytes(), b'local fixture')
        self.assertEqual(self.git(self.remote, 'show', 'v1.1.0:changelog/v1.1.0.md'), '本次发布说明')
        self.assertEqual(self.git(self.remote, 'ls-tree', '-r', '--name-only', 'main', '--', 'changelog'),
                         'changelog/v1.1.0.md')
        self.assertEqual(self.git(self.remote, 'show', 'v1.0.0:changelog/v1.0.0.md'), '本次发布说明')

        def snapshot(repo):
            entries = self.git(repo, 'ls-tree', '-r', 'v1.1.0').splitlines()
            return [entry for entry in entries if not entry.endswith('\tchangelog/v1.1.0.md')]

        self.assertEqual(snapshot(self.remote), snapshot(self.source))
        self.assertEqual(self.sync('v1.0.0'), first)
        self.assertEqual(self.git(self.remote, 'rev-parse', 'main'), second)

    def test_resume_after_branch_push_and_reject_tag_conflict(self):
        first = self.sync('v1.0.0')
        self.git(self.remote, 'tag', '-d', 'v1.0.0')
        self.assertEqual(self.sync('v1.0.0'), first)
        self.notes.write_bytes(b'different')
        with self.assertRaisesRegex(RuntimeError, 'different content'):
            self.sync('v1.0.0')
        self.assertEqual(self.git(self.remote, 'rev-parse', 'main', 'v1.0.0').splitlines(), [first, first])

    def test_invalid_inputs_leave_mirror_empty(self):
        with self.assertRaises(ValueError):
            self.sync('v1/../../invalid')
        with self.assertRaisesRegex(RuntimeError, 'git fetch failed'):
            self.sync('v9.9.9')
        self.notes.write_bytes(b' ')
        with self.assertRaises(ValueError):
            self.sync('v1.0.0')
        self.assertEqual(self.git(self.remote, 'for-each-ref'), '')
