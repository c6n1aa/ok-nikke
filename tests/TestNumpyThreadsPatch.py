import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from src.patches import numpy_threads


class TestNumpyThreadsPatch(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.modules = {}
        self.enterContext(patch.object(numpy_threads, "sys", SimpleNamespace(modules=self.modules)))
        self.load = self.enterContext(patch.object(numpy_threads, "import_module"))

    def test_only_first_import_uses_single_thread(self):
        def load(name):
            self.assertEqual(os.environ["OPENBLAS_NUM_THREADS"], "1")
            self.modules[name] = object()

        self.load.side_effect = load
        numpy_threads.apply()
        numpy_threads.apply()

        self.load.assert_called_once_with("numpy")
        self.assertNotIn("OPENBLAS_NUM_THREADS", os.environ)

    def test_respects_explicit_thread_settings(self):
        for key in ("OPENBLAS_NUM_THREADS", "OPENBLAS_DEFAULT_NUM_THREADS", "GOTO_NUM_THREADS", "OMP_NUM_THREADS"):
            with self.subTest(key=key), patch.dict(os.environ, {key: "4"}):
                numpy_threads.apply()
                self.load.assert_not_called()
                self.assertEqual(dict(os.environ), {key: "4"})

    def test_failed_import_restores_environment(self):
        self.load.side_effect = ImportError
        with self.assertRaises(ImportError):
            numpy_threads.apply()
        self.assertNotIn("OPENBLAS_NUM_THREADS", os.environ)
