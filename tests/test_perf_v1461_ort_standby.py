"""Regression tests for v1.4.61 ORT CPU EP, arena config, and standby optimizations."""
import os
import queue
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PIL import Image

import auto_hud
import hunt_activity
import map_name
import native_ocr
import potions
import tracker
import window_capture

FIXTURES = Path(__file__).with_name('fixtures')


class AutomaticCaptureFailedBandMemoTests(unittest.TestCase):
    def test_identical_bottom_band_memoizes_failure_until_bottom_pixels_or_generation_change(self):
        class SpyLocator(auto_hud.HudLocator):
            def __init__(self):
                super().__init__(Mock())
                self.calls = 0

            def locate(self, image, *, hint=None):
                self.calls += 1
                raise auto_hud.HudNotFound('no hud visible')

        frame = Image.new('RGB', (1000, 500), (30, 40, 50))
        frame.info['window_id'] = 77
        client = Mock()
        client.snapshot.side_effect = lambda **_: frame.copy()
        locator = SpyLocator()
        cap = auto_hud.AutomaticCapture(client, locator, lambda: 10.0)

        for _ in range(2):
            with self.assertRaisesRegex(auto_hud.HudNotFound, 'no hud visible'):
                cap.read(1, 182, False, True)
        self.assertEqual(locator.calls, 1)

        # Changing pixels in the top 80% (e.g. moving character/monsters) still hits failed-band cache.
        frame.putpixel((500, 100), (255, 0, 0))
        with self.assertRaisesRegex(auto_hud.HudNotFound, 'no hud visible'):
            cap.read(1, 182, False, True)
        self.assertEqual(locator.calls, 1)

        # Changing 1 pixel in the bottom-right 15% EXP area invalidates the cache immediately.
        frame.putpixel((900, 480), (250, 250, 250))
        with self.assertRaisesRegex(auto_hud.HudNotFound, 'no hud visible'):
            cap.read(1, 182, False, True)
        self.assertEqual(locator.calls, 2)

        # Repeating that same changed frame re-uses the failure cache again.
        with self.assertRaisesRegex(auto_hud.HudNotFound, 'no hud visible'):
            cap.read(1, 182, False, True)
        self.assertEqual(locator.calls, 2)

        # Starting a new generation resets _failed_band cleanly.
        with self.assertRaisesRegex(auto_hud.HudNotFound, 'no hud visible'):
            cap.read(2, 182, False, True)
        self.assertEqual(locator.calls, 3)


class WorkerRecentBackoffAndWakeTests(unittest.TestCase):
    def test_recent_exception_backs_off_up_to_six_seconds_and_resets_after_success(self):
        clock = [100.0]

        class TrackingStop:
            def __init__(self):
                self.done = False

            def is_set(self):
                return self.done

            def wait(self, delay):
                if delay == 0.15:
                    return False
                clock[0] += delay
                return False

        good = Image.new('RGB', (160, 24), (20, 40, 20))
        good.putpixel((5, 5), (255, 255, 255))
        good.info.update(window_id=1, detected_level=170, auto_confirmed=True)

        total = tracker.EXP_TABLE[170]
        exp = total // 2
        engine = SimpleNamespace(
            read_exp=lambda *a, **kw: ((exp, 50.0), 0.99, f'{exp} [50.00%]', [f'{exp} [50.00%]'])
        )

        cycle_starts = []
        tstop = TrackingStop()

        def tracking_capture(region, recent=False, confirming=False):
            if not confirming:
                cycle_starts.append(round(clock[0], 2))
                if len(cycle_starts) >= 9:
                    tstop.done = True
                    raise RuntimeError('stop')
            idx = len(cycle_starts) - 1
            if idx < 6 or idx >= 7:
                raise RuntimeError('no hud')
            return good.copy()

        app = tracker.App.__new__(tracker.App)
        app.stop = tstop
        app.running = False
        app.collect_recent = lambda: True
        app.generation = 1
        app.region = {}
        app.session = tracker.Session(level=170)
        app.engine = engine
        app.events = queue.Queue()
        app.capture_frame = tracking_capture
        app.worker_ready = False
        process = SimpleNamespace(nice=lambda v: None, cpu_times=lambda: (0.0, 0.0))

        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(tracker, 'BASE', Path(tmp)), \
                patch.object(tracker.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch('psutil.Process', return_value=process), \
                patch('psutil.cpu_percent', return_value=0.0), \
                patch.object(tracker, 'register_shared_engine'), \
                patch('temporal_ocr.verify', side_effect=lambda initial, *a, **kw: (initial, {'reason': 'unchanged'}, [initial])), \
                patch.dict(sys.modules, {'mss': SimpleNamespace(MSS=lambda: SimpleNamespace(__enter__=lambda s: s, __exit__=lambda *a: False))}):
            app._worker_run()

        deltas = [round(b - a, 1) for a, b in zip(cycle_starts, cycle_starts[1:])]
        # 6 errors -> 2, 3, 4, 5, 6, 6s backoff; cycle idx=6 succeeds -> resets recent_failures to 2s.
        self.assertEqual(deltas[:8], [2.0, 3.0, 4.0, 5.0, 6.0, 6.0, 2.0, 2.0])

    def test_recent_standby_sleep_wakes_within_half_second_when_running_starts(self):
        app = tracker.App.__new__(tracker.App)
        app.stop = threading.Event()
        app.running = False
        app.collect_recent = lambda: True
        app.generation = 1
        app.region = {}
        app.session = tracker.Session(level=170)
        app.engine = SimpleNamespace(read_exp=lambda *a, **kw: (None, 0.0, '', []))
        app.events = queue.Queue()
        app.worker_ready = False
        app.target_seconds = 1.0
        app.scan_seconds = 0.0

        modes = []
        wake_event = threading.Event()

        def capture_frame(region, recent=False, confirming=False):
            modes.append((recent, time.monotonic()))
            if not recent:
                wake_event.set()
                app.stop.set()
            raise RuntimeError('waiting for game')

        app.capture_frame = capture_frame
        tmp_dir = tempfile.TemporaryDirectory()
        worker = None
        try:
            with patch.object(tracker, 'BASE', Path(tmp_dir.name)):
                worker = threading.Thread(target=app._worker_run, daemon=True)
                worker.start()
                # Wait for first recent-mode failure event to be emitted (worker is now inside 2s backoff sleep).
                event = app.events.get(timeout=5)
                self.assertTrue(event[6]['recent'])
                flip_at = time.monotonic()
                app.running = True
                self.assertTrue(wake_event.wait(timeout=1.0), 'worker did not wake promptly after running=True')
                latency = modes[-1][1] - flip_at
                self.assertLess(latency, 0.75)
                self.assertFalse(modes[-1][0])
        finally:
            app.stop.set()
            if worker is not None:
                worker.join(timeout=2)
            tmp_dir.cleanup()


class RealOnnxCpuEpTests(unittest.TestCase):
    def test_native_ocr_real_accuracy_and_map_name_arena_config(self):
        if not (tracker.RESOURCES / 'models' / 'PP-OCRv6_rec_medium.onnx').is_file():
            self.skipTest('Local ONNX models are not installed')
        try:
            native = native_ocr.open_recognizer(tracker.RESOURCES)
        except ModuleNotFoundError as exc:
            if exc.name == '_planet_ocr':
                self.skipTest('Native Rust extension _planet_ocr is not installed')
            raise

        with Image.open(FIXTURES / 'exp-bar-edge-8vs3.png') as raw:
            edge = raw.convert('RGB')
        for scale in (1, 2):
            sample = edge if scale == 1 else edge.resize((edge.width * 2, edge.height * 2), Image.Resampling.BICUBIC)
            res = native.read_exp(sample, tracker.EXP_TABLE[162], allow_fast=False)
            self.assertEqual(res[0], (226519981, 81.09))
            self.assertGreaterEqual(res[1], 0.95)

        locator = auto_hud.HudLocator(native)
        with Image.open(FIXTURES / 'classic-lv151.png') as raw:
            classic = locator.locate(raw.convert('RGB'))
            self.assertEqual((classic.ui_kind, classic.level, classic.value), ('classic', 151, (13371271, 8.61)))
        with Image.open(FIXTURES / 'new-lv168-1756x988.png') as raw:
            new_hud = locator.locate(raw.convert('RGB'))
            self.assertEqual((new_hud.ui_kind, new_hud.level, new_hud.value), ('new', 168, (196833287, 51.16)))

        # Force both det and rec sessions in map_name's shared RapidOCR engine to initialize.
        map_name.recognize_lines(Image.new('RGB', (48, 16)), detect=False)
        eng = map_name._get_engine()
        self.assertEqual(eng.text_det.session.session.get_providers(), ['CPUExecutionProvider'])
        self.assertEqual(eng.text_rec.session.session.get_providers(), ['CPUExecutionProvider'])
        self.assertFalse(eng.text_det.session.session.get_session_options().enable_cpu_mem_arena)
        self.assertFalse(eng.text_rec.session.session.get_session_options().enable_cpu_mem_arena)

        # Verify NativeOcr exposes the shared fast model to map_name._get_digit_engine().
        self.assertTrue(callable(getattr(native, 'fast', None)))
        prev_shared = tracker.shared_ocr_engine()
        tracker.register_shared_engine(native)
        try:
            self.assertIs(map_name._get_digit_engine(), native.fast)
            with Image.open(FIXTURES / 'exp-bar-edge-8vs3.png') as raw:
                digits = raw.convert('RGB')
            lines = map_name.recognize_lines(digits, detect=False, digits_only=True)
            self.assertTrue(lines and any('226519981' in text for text, _ in lines), lines)
        finally:
            tracker.register_shared_engine(prev_shared)


class SourceRectCaptureTests(unittest.TestCase):
    def test_source_rect_plan_handles_retina_odd_coords_and_large_roi_fallback(self):
        roi = {'left': 0.0343, 'top': 0.958, 'width': 0.45, 'height': 0.032, 'reference_aspect': 1207.0 / 715.0}
        plan = window_capture._source_rect_plan(roi, 1207.0, 715.0, 2.0)
        self.assertIsNotNone(plan)
        (sx, sy, sw, sh), (out_w, out_h), (off_x, off_y, cw, ch) = plan
        left, top, expected_cw, expected_ch = window_capture.pixel_rect(roi, 2414, 1430)
        self.assertEqual((cw, ch), (expected_cw, expected_ch))
        self.assertEqual(out_w, sw * 2)
        self.assertEqual(out_h, sh * 2)
        self.assertEqual(sx * 2 + off_x, left)
        self.assertEqual(sy * 2 + off_y, top)
        self.assertGreaterEqual(off_x, 0)
        self.assertGreaterEqual(off_y, 0)
        self.assertLessEqual(off_x + cw, out_w)
        self.assertLessEqual(off_y + ch, out_h)

        # Large >=85% ROI disables sourceRect optimization and returns None.
        large_roi = {'left': 0.0, 'top': 0.0, 'width': 0.95, 'height': 0.95, 'reference_aspect': 1207.0 / 715.0}
        self.assertIsNone(window_capture._source_rect_plan(large_roi, 1207.0, 715.0, 2.0))

    def test_snapshot_uses_source_rect_and_falls_back_cleanly_on_size_mismatch(self):
        cap = window_capture.WindowCapture()
        win = SimpleNamespace(
            windowID=lambda: 88,
            frame=lambda: SimpleNamespace(origin=SimpleNamespace(x=0.0, y=300.0),
                                          size=SimpleNamespace(width=1000.0, height=500.0)),
            title=lambda: 'MapleStory Worlds',
        )
        cap.find_window = lambda force=False: win

        class FakeConfig:
            def init(self):
                self.source_rect = None
                self.w = self.h = None
                return self
            def setShowsCursor_(self, v): pass
            def setCapturesAudio_(self, v): pass
            def setIgnoreShadowsSingleWindow_(self, v): pass
            def setShouldBeOpaque_(self, v): pass
            def setPixelFormat_(self, v): pass
            def setSourceRect_(self, rect): self.source_rect = rect
            def setWidth_(self, w): self.w = int(w)
            def setHeight_(self, h): self.h = int(h)

        class FakeFilter:
            def initWithDesktopIndependentWindow_(self, w): return self
            def contentRect(self): return SimpleNamespace(size=SimpleNamespace(width=1000.0, height=500.0))
            def pointPixelScale(self): return 2.0

        roi = {'left': 0.1005, 'top': 0.9005, 'width': 0.2, 'height': 0.05, 'reference_aspect': 2.0}
        plan = window_capture._source_rect_plan(roi, 1000.0, 500.0, 2.0)
        (sx, sy, sw, sh), (out_w, out_h), (off_x, off_y, cw, ch) = plan

        used_configs = []
        cropped_in_rect = []
        return_wrong_size = [False]

        def capture_img(cf, cfg, done):
            used_configs.append((cfg.source_rect, cfg.w, cfg.h))
            w_ret = (out_w - 2) if (cfg.source_rect is not None and return_wrong_size[0]) else cfg.w
            h_ret = cfg.h
            buf = bytes([20, 40, 60, 255] * (w_ret * h_ret))
            done(SimpleNamespace(w=w_ret, h=h_ret, buf=buf), None)

        fake_quartz = SimpleNamespace(
            CGImageGetWidth=lambda img: img.w,
            CGImageGetHeight=lambda img: img.h,
            CGImageGetBitsPerPixel=lambda img: 32,
            CGImageGetBitsPerComponent=lambda img: 8,
            CGImageGetBytesPerRow=lambda img: img.w * 4,
            CGImageGetBitmapInfo=lambda img: 0x2000 | 6,
            CGImageGetDataProvider=lambda img: img,
            CGDataProviderCopyData=lambda img: img.buf,
            CGImageCreateWithImageInRect=lambda img, rect: (
                cropped_in_rect.append(rect) or SimpleNamespace(w=int(rect[1][0]), h=int(rect[1][1]),
                                                                buf=bytes([20, 40, 60, 255] * (int(rect[1][0]) * int(rect[1][1]))))
            ),
        )
        fake_objc = SimpleNamespace(autorelease_pool=lambda: tempfile.TemporaryDirectory())
        fake_appkit = SimpleNamespace(NSBitmapImageRep=object(), NSBitmapImageFileTypePNG=0)
        fake_sck = SimpleNamespace(
            SCContentFilter=SimpleNamespace(alloc=lambda: FakeFilter()),
            SCStreamConfiguration=SimpleNamespace(alloc=lambda: FakeConfig()),
            SCScreenshotManager=SimpleNamespace(captureImageWithFilter_configuration_completionHandler_=capture_img),
        )

        with patch.dict(sys.modules, {'PySide6.QtGui': None, 'objc': fake_objc, 'Quartz': fake_quartz, 'AppKit': fake_appkit, 'ScreenCaptureKit': fake_sck}):
            got = cap.snapshot(roi=roi, include_full=False)
            self.assertEqual(got.size, (cw, ch))
            self.assertEqual(len(used_configs), 1)
            self.assertEqual(used_configs[0], (((sx, sy), (sw, sh)), out_w, out_h))
            self.assertEqual(cropped_in_rect, [])

            # Size mismatch from sourceRect falls back transparently to full capture + CGImage crop.
            used_configs.clear()
            return_wrong_size[0] = True
            got_fb = cap.snapshot(roi=roi, include_full=False)
            self.assertEqual(got_fb.size, (cw, ch))
            self.assertEqual(len(used_configs), 2)
            self.assertIsNone(used_configs[1][0])
            self.assertEqual(len(cropped_in_rect), 1)


class LazyEngineLoadingTests(unittest.TestCase):
    def test_worker_defers_ocr_engine_load_until_first_live_frame(self):
        app = tracker.App.__new__(tracker.App)
        app.stop = threading.Event()
        app.running = False
        app.collect_recent = lambda: True
        app.generation = 1
        app.region = {}
        app.session = tracker.Session(level=170)
        app.engine = None
        app.events = queue.Queue()
        app.worker_ready = False
        app.target_seconds = 1.0
        app.scan_seconds = 0.0

        attempts = [0]
        good = Image.new('RGB', (160, 24), (20, 40, 20))
        good.putpixel((5, 5), (255, 255, 255))
        good.info.update(window_id=1, detected_level=170, auto_confirmed=True)

        total = tracker.EXP_TABLE[170]
        exp = total // 2
        fake_engine = SimpleNamespace(
            read_exp=lambda *a, **kw: ((exp, 50.0), 0.99, f'{exp} [50.00%]', [f'{exp} [50.00%]'])
        )

        def capture_frame(region, recent=False, confirming=False):
            attempts[0] += 1
            if attempts[0] <= 2:
                raise RuntimeError('game closed')
            return good.copy()

        app.capture_frame = capture_frame
        orig_put = app.events.put

        def put_hook(item):
            orig_put(item)
            if not item[6].get('source_changed'):
                app.stop.set()

        app.events.put = put_hook
        process = SimpleNamespace(nice=lambda v: None, cpu_times=lambda: (0.0, 0.0))
        real_event = app.stop
        clock = [0.0]

        class FastWaitEvent:
            def is_set(self): return real_event.is_set()
            def set(self): real_event.set()
            def wait(self, delay):
                clock[0] += delay
                return real_event.is_set()

        app.stop = FastWaitEvent()
        seen_before_frame = []

        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(tracker, 'BASE', Path(tmp)), \
                patch.object(tracker, 'create_ocr_engine', return_value=fake_engine) as create_mock, \
                patch.object(tracker, 'register_shared_engine'), \
                patch.object(tracker.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch('psutil.Process', return_value=process), \
                patch('psutil.cpu_percent', return_value=0.0), \
                patch('temporal_ocr.verify', side_effect=lambda initial, *a, **kw: (initial, {'reason': 'unchanged'}, [initial])), \
                patch.dict(sys.modules, {'mss': SimpleNamespace(MSS=lambda: SimpleNamespace(__enter__=lambda s: s, __exit__=lambda *a: False))}):
            def trace_capture(*args, **kwargs):
                try:
                    return capture_frame(*args, **kwargs)
                except Exception:
                    seen_before_frame.append(create_mock.call_count)
                    raise

            app.capture_frame = trace_capture
            app._worker_run()

        self.assertEqual(seen_before_frame, [0, 0])
        self.assertEqual(create_mock.call_count, 1)

    def test_hud_locator_calls_engine_factory_only_on_first_use(self):
        factory_calls = [0]
        fake_eng = SimpleNamespace()

        def factory():
            factory_calls[0] += 1
            return fake_eng

        locator = auto_hud.HudLocator(None, engine_factory=factory)
        self.assertEqual(factory_calls[0], 0)
        self.assertIs(locator._engine(), fake_eng)
        self.assertIs(locator._engine(), fake_eng)
        self.assertEqual(factory_calls[0], 1)


class ProbeLightweightingTests(unittest.TestCase):
    def test_hunt_activity_downscales_retina_reward_crop_only(self):
        small_sizes = []
        big_sizes = []
        frame_1x = Image.new('RGB', (1200, 700), (200, 200, 200))
        with patch('map_name.recognize_lines', side_effect=lambda img, **kw: small_sizes.append(img.size) or [('경험치를 얻었습니다 (+100)', 0.97)]):
            obs = hunt_activity.read(frame_1x)
        self.assertEqual(obs.rewards, frozenset({'경험치'}))
        self.assertEqual(small_sizes, [(round(1200 * 0.285), round(700 * 0.21))])

        frame_2x = Image.new('RGB', (2400, 1400), (200, 200, 200))
        with patch('map_name.recognize_lines', side_effect=lambda img, **kw: big_sizes.append(img.size) or [('경험치를 얻었습니다 (+100)', 0.97)]):
            obs2 = hunt_activity.read(frame_2x)
        self.assertEqual(obs2.rewards, frozenset({'경험치'}))
        self.assertEqual(big_sizes[0][1], 160)

    def test_potions_ensure_grid_skips_unchanged_empty_frames_past_retry_cooldown(self):
        reader = potions.Reader(ocr_fn=lambda _: [], base=None)
        blank = Image.new('RGB', (1600, 900), (70, 110, 60))
        now = [0.0]
        with patch.object(potions.time, 'monotonic', side_effect=lambda: now[0]), \
                patch.object(potions, 'locate_grid', wraps=potions.locate_grid) as spy:
            self.assertIsNone(reader._ensure_grid(blank))
            self.assertEqual(spy.call_count, 1)
            now[0] = 5.0
            self.assertIsNone(reader._ensure_grid(blank))
            self.assertEqual(spy.call_count, 1)
            now[0] = 15.0  # past GRID_RETRY_SECONDS, but quickslot pixels unchanged
            self.assertIsNone(reader._ensure_grid(blank))
            self.assertEqual(spy.call_count, 1)
            changed = blank.copy()
            changed.putpixel((1400, 800), (255, 255, 255))
            now[0] = 26.0
            self.assertIsNone(reader._ensure_grid(changed))
            self.assertEqual(spy.call_count, 2)


class MemoryFootprintTests(unittest.TestCase):
    def test_rust_ocr_disables_cpu_arena_allocator(self):
        rust_src = (Path(__file__).resolve().parent.parent / 'native' / 'ocr-rust' / 'src' / 'lib.rs').read_text(encoding='utf-8')
        self.assertIn('ep::CPU::default().with_arena_allocator(false)', rust_src)

    def test_configure_rapidocr_sessions_disables_mem_pattern_when_arena_disabled(self):
        self.assertTrue(tracker.configure_rapidocr_sessions())
        self.assertTrue(tracker.configure_rapidocr_sessions())  # idempotent
        from rapidocr.inference_engine.onnxruntime import OrtInferSession

        class DummyCfg(dict):
            def __getattr__(self, name):
                return self[name]

        off = OrtInferSession._init_sess_opts(DummyCfg(enable_cpu_mem_arena=False, intra_op_num_threads=1, inter_op_num_threads=1))
        self.assertFalse(off.enable_cpu_mem_arena)
        self.assertFalse(off.enable_mem_pattern)

        on = OrtInferSession._init_sess_opts(DummyCfg(enable_cpu_mem_arena=True, intra_op_num_threads=1, inter_op_num_threads=1))
        self.assertTrue(on.enable_cpu_mem_arena)
        self.assertTrue(on.enable_mem_pattern)

    def test_release_process_memory_succeeds_safely(self):
        res = tracker.release_process_memory(collect=False)
        if sys.platform == 'darwin':
            self.assertTrue(res)

    def test_shared_controller_poll_triggers_periodic_memory_relief(self):
        from PySide6.QtWidgets import QApplication
        import qt_controller

        app = QApplication.instance() or QApplication(['test'])
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(tracker, 'BASE', Path(tmp)), \
                patch.object(tracker, 'release_process_memory', return_value=True) as relief:
            ctrl = qt_controller.SharedController(app, start_worker=False, restore=False, start_repeat=False)
            try:
                ctrl.timer.stop()
                ctrl._last_memory_relief = time.monotonic()
                ctrl.poll()
                self.assertEqual(relief.call_count, 0)

                ctrl._last_memory_relief = time.monotonic() - ctrl.MEMORY_RELIEF_INTERVAL - 1.0
                ctrl.poll()
                self.assertEqual(relief.call_count, 1)

                ctrl.poll()
                self.assertEqual(relief.call_count, 1)
            finally:
                ctrl.key_repeat.shutdown()
                ctrl.start_captures.close()
                ctrl.window.hide()
                ctrl.window.deleteLater()


if __name__ == '__main__':
    unittest.main()
