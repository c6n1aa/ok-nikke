import gc
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from ok import App
from ok.device.capture_methods.bitblt_utils import PBYTE
from ok.device.capture_methods.windows_graphics import WindowsGraphicsCaptureMethod
from PySide6.QtCore import QCoreApplication, QObject, QTimer

from src.patches import qt_gc, wgc


class TestMappedFrame(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(WindowsGraphicsCaptureMethod, "read_mapped_frame"))
        wgc.apply()
        self.capture = WindowsGraphicsCaptureMethod.__new__(WindowsGraphicsCaptureMethod)
        self.capture.last_size = SimpleNamespace(Width=3, Height=2)
        self.pixels = np.arange(32, dtype=np.uint8).reshape(2, 4, 4)
        self.mapping = SimpleNamespace(pData=self.pixels.ctypes.data, RowPitch=16)

    def test_copy_ignores_padding_and_survives_unmap(self):
        expected = self.pixels[:, :3].copy()
        result = self.capture.read_mapped_frame(self.mapping)
        self.pixels.fill(0)
        np.testing.assert_array_equal(result, expected)
        self.assertTrue(result.flags.owndata)
        self.assertTrue(result.flags.c_contiguous)

    def test_invalid_mapping_is_rejected_before_reading(self):
        for address, pitch in ((None, 16), (self.mapping.pData, 8)):
            with self.subTest(address=address, pitch=pitch), self.assertRaises(ValueError):
                self.capture.read_mapped_frame(SimpleNamespace(pData=address, RowPitch=pitch))

    def test_frame_callbacks_leave_no_cyclic_byte_pointers(self):
        capture = self.capture
        capture.lock = threading.RLock()
        capture.exit_event = threading.Event()
        capture.frame_requested = threading.Event()
        capture.frame_event = threading.Event()
        frame = SimpleNamespace(Close=lambda: None)
        capture.frame_pool = SimpleNamespace(TryGetNextFrame=lambda: frame)
        mapping = self.mapping
        self.enterContext(patch.object(WindowsGraphicsCaptureMethod, "convert_dx_frame",
                                       lambda instance, _: instance.read_mapped_frame(mapping)))

        def pointer_count():
            return sum(type(obj) is PBYTE for obj in gc.get_objects(0))

        if gc.isenabled():
            gc.disable()
            self.addCleanup(gc.enable)
        before = pointer_count()
        for _ in range(100):
            capture.frame_requested.set()
            capture.frame_arrived_callback()
            self.assertFalse(capture.frame_requested.is_set())
        self.assertEqual(before, pointer_count())
        np.testing.assert_array_equal(capture.last_frame, self.pixels[:, :3])


class TestGuiCollection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.addCleanup(gc.enable if gc.isenabled() else gc.disable)
        gc.enable()
        self.loop = self.enterContext(patch.object(App, "exec"))
        qt_gc.apply()

    def test_worker_allocations_leave_cycles_for_gui_timer(self):
        finalized = []
        timer = QTimer()

        class Owner(QObject):
            def __del__(self):
                finalized.append(threading.get_ident())

        def allocate():
            for _ in range(gc.get_threshold()[0] * 2):
                cycle = []
                cycle.append(cycle)

        def run(_):
            self.assertFalse(gc.isenabled())
            gc.collect()
            owner = Owner()
            owner.cycle = owner
            del owner
            with ThreadPoolExecutor(1) as pool:
                pool.submit(allocate).result(timeout=5)
            self.assertEqual([], finalized)
            self.assertTrue(timer.isActive())
            timer.start(0)
            self.qt.processEvents()
            self.assertEqual([threading.get_ident()], finalized)
            raise SystemExit(0)

        self.loop.side_effect = run
        with patch.object(qt_gc, "QTimer", return_value=timer), self.assertRaises(SystemExit):
            App.exec(SimpleNamespace())
        self.assertFalse(timer.isActive())
        self.assertTrue(gc.isenabled())

    def test_respects_previously_disabled_collection(self):
        gc.disable()
        with patch.object(qt_gc, "QTimer") as timer:
            App.exec(SimpleNamespace())
        timer.assert_not_called()
        self.loop.assert_called_once()
        self.assertFalse(gc.isenabled())

    def test_generation_depends_on_collection_pressure(self):
        for counts, expected in [((700, 15, 15), None), ((701, 0, 0), 0), ((701, 11, 0), 1), ((701, 1, 11), 2)]:
            with (
                self.subTest(counts=counts),
                patch.object(gc, "get_count", return_value=counts),
                patch.object(gc, "get_threshold", return_value=(700, 10, 10)),
                patch.object(gc, "collect") as collect,
            ):
                qt_gc._collect_if_due()
                if expected is None:
                    collect.assert_not_called()
                else:
                    collect.assert_called_once_with(expected)
