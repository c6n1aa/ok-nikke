import faulthandler
import os
import unittest
import zipfile
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from src import crash_log
from src.ui.Diagnostics import export_archive


class TestCrashLog(unittest.TestCase):
    def setUp(self):
        Path("dev_tools").mkdir(exist_ok=True)
        self.root = Path(self.enterContext(TemporaryDirectory(dir="dev_tools"))).resolve()
        self.enterContext(chdir(self.root))
        self.enterContext(patch.dict(os.environ, OK_DISABLE_FILE_LOG="0"))
        self.handler = self.enterContext(patch.object(crash_log, "faulthandler"))
        self.handler.is_enabled.return_value = False
        self.folder = self.root / "logs" / "crashes"

    def test_traceback_included_in_export_without_empty_files(self):
        crash_log.enable_crash_log()
        options = self.handler.enable.call_args.kwargs
        self.assertTrue(options["all_threads"])
        self.addCleanup(os.close, options["file"])
        faulthandler.dump_traceback(**options)
        report, = self.folder.glob("fault-*.log")
        empty = self.folder / "fault-20261231-010203-000000-100.log"
        empty.touch()
        archive = self.root / "log.zip"
        export_archive(self.root, archive, False)
        with zipfile.ZipFile(archive) as logs:
            self.assertIn("TestCrashLog.py", logs.read(report.relative_to(self.root).as_posix()).decode())
            self.assertNotIn(empty.relative_to(self.root).as_posix(), logs.namelist())

    def test_prunes_only_older_reports_and_unused_files(self):
        self.folder.mkdir(parents=True)
        paths = [self.folder / f"fault-20261230-0102{i:02}-000000-123.log" for i in range(10)]
        for path in paths[:-1]:
            path.write_text("trace")
        paths[-1].touch()
        other = self.folder / "fault-user-notes.log"
        other.touch()
        crash_log._prune_reports(self.folder)
        self.assertEqual(set(paths[2:-1]) | {other}, set(self.folder.iterdir()))

    def test_respects_disabled_logging_and_existing_handler(self):
        with patch.dict(os.environ, OK_DISABLE_FILE_LOG="1"):
            crash_log.enable_crash_log()
        self.handler.is_enabled.return_value = True
        crash_log.enable_crash_log()
        self.handler.enable.assert_not_called()
        self.assertFalse(self.folder.exists())

    def test_unavailable_log_folder_does_not_block_startup(self):
        (self.root / "logs").touch()
        crash_log.enable_crash_log()
        self.handler.enable.assert_not_called()

    def test_failed_registration_closes_file(self):
        self.handler.enable.side_effect = RuntimeError("unavailable")
        crash_log.enable_crash_log()
        with self.assertRaises(OSError):
            os.fstat(self.handler.enable.call_args.kwargs["file"])
