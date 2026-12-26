"""用临时 Git 仓库验证离线测试截图的恢复。"""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.prepare_test_images import prepare


class TestImageFixtures(unittest.TestCase):
    def setUp(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1', GIT_ALLOW_PROTOCOL='file')
        self.enterContext(patch.dict(os.environ, env, clear=True))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.images = self.root / 'tests/images'
        self.images.parent.mkdir()
        self.git('init', '-q')
        self.git('config', 'core.autocrlf', 'false')
        (self.root / '.gitignore').write_bytes(b'/tests/images/\n')
        self.source = self.root / 'fixtures'
        self.source.mkdir()
        (self.source / 'main.png').write_bytes(b'\x89PNG\r\n\x1a\n\xff')
        (self.source / 'other-1_2.png').write_bytes(b'second')
        self.tree = self.snapshot()

    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.root).decode().strip()

    def snapshot(self):
        self.git('add', 'fixtures')
        return self.git('write-tree', '--prefix=fixtures/')

    def test_restore_pinned_bytes_and_repair_missing_only(self):
        (self.source / 'main.png').write_bytes(b'newer')
        self.assertNotEqual(self.tree, self.snapshot())
        self.assertEqual(prepare(self.root, self.tree), 2)
        first = self.images / 'main.png'
        second = self.images / 'other-1_2.png'
        self.assertEqual(first.read_bytes(), b'\x89PNG\r\n\x1a\n\xff')
        self.assertEqual(self.git('status', '--porcelain', '--', 'tests/images'), '')
        os.utime(first, (1000000000, 1000000000))
        modified = first.stat().st_mtime_ns
        self.assertEqual(prepare(self.root, self.tree), 0)
        second.unlink()
        self.assertEqual(prepare(self.root, self.tree), 1)
        self.assertEqual(first.stat().st_mtime_ns, modified)
        self.assertEqual(second.read_bytes(), b'second')

    def test_conflict_stops_before_writing_anything(self):
        self.images.mkdir()
        local = self.images / 'other-1_2.png'
        local.write_bytes(b'edited')
        with self.assertRaisesRegex(ValueError, 'other-1_2'):
            prepare(self.root, self.tree)
        self.assertEqual(local.read_bytes(), b'edited')
        self.assertFalse((self.images / 'main.png').exists())

    def test_reject_non_image_entries(self):
        (self.source / 'unrelated.txt').touch()
        with self.assertRaisesRegex(ValueError, '非截图'):
            prepare(self.root, self.snapshot())
        self.assertFalse(self.images.exists())

    def test_missing_snapshot_does_not_use_another_version(self):
        with self.assertRaises(subprocess.CalledProcessError):
            prepare(self.root, '0' * 40)
        self.assertFalse(self.images.exists())

    def test_refuse_linked_directory(self):
        with patch.object(Path, 'is_junction', return_value=True), self.assertRaisesRegex(ValueError, '链接'):
            prepare(self.root, self.tree)
        self.assertFalse(self.images.exists())
