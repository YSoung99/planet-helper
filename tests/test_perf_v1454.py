"""v1.4.54 performance fixes: raw sub-image capture and adaptive fast-tier OCR."""
import os
import queue
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PIL import Image

import tracker
import window_capture

try:
    import Quartz
except ImportError:
    Quartz = None


def fake_quartz(width, height, stride, data):
    return SimpleNamespace(
        CGImageGetWidth=lambda _: width,
        CGImageGetHeight=lambda _: height,
        CGImageGetBitsPerPixel=lambda _: 32,
        CGImageGetBitsPerComponent=lambda _: 8,
        CGImageGetBytesPerRow=lambda _: stride,
        CGImageGetBitmapInfo=lambda _: 0x2000 | 6,  # 32Little | NoneSkipFirst (BGRX)
        CGImageGetDataProvider=lambda _: object(),
        CGDataProviderCopyData=lambda _: data,
    )


class SubImageCaptureTests(unittest.TestCase):
    def test_cropped_buffer_with_parent_stride_decodes_without_png(self):
        # 2x2 crop of a wider parent: stride 16, last row ends after 2 pixels.
        row0 = bytes([10, 20, 30, 0, 40, 50, 60, 0]) + bytes(8)
        row1 = bytes([70, 80, 90, 0, 100, 110, 120, 0])
        image = window_capture.cgimage_to_pil(object(), fake_quartz(2, 2, 16, row0 + row1), Image)
        self.assertIsNotNone(image)
        self.assertEqual(list(image.getdata()), [(30, 20, 10), (60, 50, 40), (90, 80, 70), (120, 110, 100)])

    def test_unexpected_short_buffer_still_falls_back(self):
        data = bytes(16 + 4)  # neither a full buffer nor a crop ending at the last pixel
        self.assertIsNone(window_capture.cgimage_to_pil(object(), fake_quartz(2, 2, 16, data), Image))

    @unittest.skipIf(Quartz is None, 'Quartz is macOS only')
    def test_real_cgimage_crop_matches_pillow_crop(self):
        import numpy as np
        width, height = 64, 48
        pixels = np.zeros((height, width, 4), np.uint8)
        pixels[..., 0] = np.arange(width)[None, :] * 3
        pixels[..., 1] = np.arange(height)[:, None] * 5
        provider = Quartz.CGDataProviderCreateWithData(None, pixels.tobytes(), width * height * 4, None)
        parent = Quartz.CGImageCreate(width, height, 8, 32, width * 4, Quartz.CGColorSpaceCreateDeviceRGB(),
                                      Quartz.kCGImageAlphaNoneSkipLast, provider, None, False, 0)
        full = window_capture.cgimage_to_pil(parent, Quartz, Image)
        crop = Quartz.CGImageCreateWithImageInRect(parent, ((10, 20), (16, 8)))
        image = window_capture.cgimage_to_pil(crop, Quartz, Image)
        self.assertIsNotNone(image)
        self.assertEqual(image.tobytes(), full.crop((10, 20, 26, 28)).tobytes())


class FakeNative:
    """Stands in for NativeOcr: an empty score list means the fast-tier vote won."""

    def __init__(self, fast_wins):
        self.fast_wins = fast_wins
        self.calls = []
        self.last_scored_readings = None

    def read_exp(self, rgb, total, *, allow_fast=True):
        self.calls.append(allow_fast)
        won = allow_fast and self.fast_wins
        self.last_scored_readings = [] if won else [('EXP 1 [0.00%]', .95)]
        return (1, 0.0), .95, 'EXP 1 [0.00%]', ['EXP 1 [0.00%]']


class AdaptiveFastTierTests(unittest.TestCase):
    def read(self, reader, times):
        image = Image.new('RGB', (60, 12))
        for index in range(times):
            reader.read(image, float(index), force=True, level=170)

    def test_repeated_fast_misses_switch_to_medium_only_then_probe_again(self):
        engine = FakeNative(fast_wins=False)
        reader = tracker.LineReader(engine)
        self.read(reader, reader.FAST_MISS_LIMIT)
        self.assertEqual(engine.calls, [True] * reader.FAST_MISS_LIMIT)
        self.assertFalse(reader.last_medium_only)
        self.read(reader, reader.FAST_SKIP_READS)
        self.assertEqual(engine.calls[reader.FAST_MISS_LIMIT:], [False] * reader.FAST_SKIP_READS)
        self.assertTrue(reader.last_medium_only)
        self.read(reader, 1)
        self.assertTrue(engine.calls[-1])

    def test_fast_wins_keep_the_fast_tier(self):
        engine = FakeNative(fast_wins=True)
        reader = tracker.LineReader(engine)
        self.read(reader, 10)
        self.assertEqual(engine.calls, [True] * 10)
        self.assertFalse(reader.last_medium_only)

    def test_caller_medium_request_does_not_count_as_a_fast_miss(self):
        engine = FakeNative(fast_wins=False)
        reader = tracker.LineReader(engine)
        image = Image.new('RGB', (60, 12))
        for index in range(5):
            reader.read(image, float(index), force=True, level=170, allow_fast=False)
        self.assertEqual(reader.fast_skip, 0)
        reader.read(image, 9.0, force=True, level=170)
        self.assertTrue(engine.calls[-1])

    def test_python_two_tier_engine_skips_fast_model_after_misses(self):
        calls = []

        def model(name, text):
            def run(_):
                calls.append(name)
                return SimpleNamespace(txts=(text,), scores=(.95,))
            return run

        total = tracker.EXP_TABLE[170]
        exp = total // 2
        good = f'EXP {exp} [{exp / total * 100:.2f}%]'
        engine = model('medium', good)
        engine.fast = model('fast', 'garbled')
        reader = tracker.LineReader(engine)
        self.read(reader, reader.FAST_MISS_LIMIT)
        calls.clear()
        self.read(reader, 1)
        self.assertNotIn('fast', calls)
        self.assertTrue(reader.last_medium_only)


class MediumOnlyWorkerTests(unittest.TestCase):
    def test_medium_only_read_skips_the_extra_medium_confirmation(self):
        total = tracker.EXP_TABLE[170]
        calls = []

        class MediumOnlyReader:
            def __init__(self, engine):
                self.native = object()
                self.last_readings = []
                self.arbiter = None
                self.last_medium_only = True

            def read(self, image, observed_at, force=False, *, level=None, allow_fast=True):
                calls.append(allow_fast)
                value = (42_770_000, round(42_770_000 / total * 100, 2))
                self.last_readings = ['reading']
                return value, .97, 'reading', False

        def capture_frame(region, recent=False, confirming=False):
            image = Image.new('RGB', (100, 20), (10, 20, 30))
            image.info.update(window_id=1, content_points=(800, 600), detected_level=170, auto_confirmed=True)
            return image

        def fake_verify(initial, take_confirm, total_arg, previous, cancelled, wait_fn, level=None):
            return initial, {'checked': True, 'reason': 'stable', 'selected': 0, 'frames': []}, [initial]

        app = tracker.App.__new__(tracker.App)
        app.stop = threading.Event()
        app.running = False
        app.collect_recent = lambda: True
        app.generation = 1
        app.region = {}
        app.session = tracker.Session(level=170)
        app.engine = object()
        app.events = queue.Queue()
        app.capture_frame = capture_frame
        app.worker_ready = False
        original_put = app.events.put

        def put_then_stop(item):
            original_put(item)
            app.stop.set()

        app.events.put = put_then_stop

        class FakeMss:
            def __enter__(self): return self
            def __exit__(self, *args): return False

        with patch.object(tracker, 'LineReader', MediumOnlyReader), \
                patch.object(tracker, 'register_shared_engine'), \
                patch('temporal_ocr.verify', side_effect=fake_verify), \
                patch('temporal_ocr.usable_image', return_value=True), \
                patch.dict(sys.modules, {'mss': SimpleNamespace(MSS=FakeMss)}):
            app._worker_run()

        self.assertEqual(calls, [True])
        self.assertEqual(app.events.get_nowait()[1][0], 42_770_000)



@unittest.skipUnless(sys.platform == 'darwin', 'Cocoa hooks are macOS only')
class OffscreenOverlayTests(unittest.TestCase):
    def test_native_hooks_skip_non_cocoa_platforms_instead_of_crashing(self):
        import subprocess
        from pathlib import Path
        script = (
            "from PySide6.QtWidgets import QApplication, QWidget\n"
            "import mac_app\n"
            "app = QApplication([])\n"
            "widget = QWidget(); widget.winId()\n"
            "mac_app.native_overlay(widget, 3)\n"
            "print('survived')\n"
        )
        root = Path(__file__).resolve().parents[1]
        env = dict(os.environ, QT_QPA_PLATFORM='offscreen', PYTHONPATH=str(root))
        result = subprocess.run([sys.executable, '-c', script], cwd=root, env=env,
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        self.assertIn('survived', result.stdout)


class RewardLogSkipTests(unittest.TestCase):
    def controller(self):
        from controller_probes import MesoAndProbesMixin
        import hunt_activity
        state = SimpleNamespace(hunt_activity=hunt_activity.Activity(), hunt_rewards_read=None)
        state.reusable_rewards = lambda generation, stamp: MesoAndProbesMixin.reusable_rewards(state, generation, stamp)
        return state

    def test_given_rewards_skip_the_reward_log_but_still_check_the_dialog_header(self):
        import hunt_activity
        frame = Image.new('RGB', (400, 300), (200, 200, 200))
        with patch('map_name.recognize_lines') as recognize:
            observation = hunt_activity.read(frame, {}, rewards=frozenset({'경험치'}))
        recognize.assert_not_called()  # flat grey header: no dialog OCR needed either
        self.assertEqual(observation, hunt_activity.Observation(frozenset({'경험치'})))
        dialog = Image.new('RGB', (400, 300), (200, 200, 200))
        dialog.paste((48, 48, 48), (round(400*.43), round(300*.208), round(400*.57), round(300*.253)))
        with patch('map_name.recognize_lines', return_value=[('투명도 형 찾기', .95)]) as recognize:
            observation = hunt_activity.read(dialog, {}, rewards=frozenset({'경험치'}))
        self.assertEqual(recognize.call_count, 1)
        self.assertTrue(observation.interrupted)

    def test_rewards_are_reused_only_while_exp_rises_and_the_reading_is_fresh(self):
        import hunt_activity
        state = self.controller()
        rewards = frozenset({'경험치'})
        self.assertIsNone(state.reusable_rewards(1, 10.0))  # nothing read yet
        state.hunt_rewards_read = (1, 10.0, rewards)
        self.assertIsNone(state.reusable_rewards(1, 12.0))  # no EXP gain seen
        state.hunt_activity.update(1, 11.0, gained=True)
        self.assertEqual(state.reusable_rewards(1, 12.0), rewards)
        self.assertIsNone(state.reusable_rewards(1, 10.0 + hunt_activity.REWARD_REFRESH))  # stale reading
        self.assertIsNone(state.reusable_rewards(1, 11.0 + hunt_activity.OBSERVATION_LIMIT + .1))  # EXP stopped
        self.assertIsNone(state.reusable_rewards(2, 12.0))  # new measurement

    def test_probe_reads_the_log_then_reuses_it_while_hunting(self):
        import tempfile
        from pathlib import Path
        from PySide6.QtWidgets import QApplication
        from mac_app import Controller
        application = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder, patch.object(tracker, 'BASE', Path(folder)):
            controller = Controller(application, start_worker=False, restore=False)
            try:
                controller.timer.stop()
                frame = Image.new('RGB', (400, 300), (200, 200, 200))
                lines = [('경험치를 얻었습니다 (+100)', .97)]
                generation = controller.generation
                with patch('map_name.available', return_value=True), \
                        patch('map_name.recognize_lines', return_value=lines) as recognize:
                    for index, stamp in enumerate((10.0, 12.0, 14.0, 21.0)):
                        changed = frame.copy()
                        changed.putpixel((390, 250 + index), (0, 0, 0))  # new log pixels every scan
                        controller.hunt_activity.update(generation, stamp - .5, gained=True)
                        controller.hunt_activity_lock.acquire()
                        controller.read_hunt_activity(generation, stamp, changed, None, None, 'classic')
                        _, _, observation = controller.hunt_activity_results.get_nowait()
                        self.assertEqual(observation.rewards, frozenset({'경험치'}))
                self.assertEqual(recognize.call_count, 2)  # read at 10s, reused, refreshed at 21s
                self.assertFalse(controller.hunt_activity_lock.locked())
            finally:
                controller.key_repeat.shutdown(); controller.start_captures.close()
                controller.window.hide(); controller.window.deleteLater(); application.processEvents()


if __name__ == '__main__':
    unittest.main()
