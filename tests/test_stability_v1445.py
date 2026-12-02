"""Regression tests for v1.4.45: never let fast-tier mobile OCR trigger a false EXP decrease."""
import os
import queue
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PIL import Image

import auto_hud
import tracker


class FastTierDecreaseGuardTests(unittest.TestCase):
    def test_medium_tier_reads_real_bar_edge_8_vs_3_fixture_accurately(self):
        fixture = Path(__file__).with_name('fixtures') / 'exp-bar-edge-8vs3.png'
        with Image.open(fixture) as raw:
            image = raw.convert('RGB')
        engine = tracker.create_ocr_engine(prefer_native=False)
        reader = tracker.LineReader(engine)
        # Fast tier alone can misread '8' as '3' on this tight bar-edge crop,
        # so allow_fast=False MUST bypass mobile fast tier and read the true 226519981 [81.09%].
        value, score, _, reused = reader.read(image, 10.0, force=True, level=162, allow_fast=False)
        self.assertEqual(value, (226519981, 81.09))
        self.assertGreaterEqual(score, 0.90)
        self.assertFalse(reused)

    def test_worker_rechecks_apparent_decrease_with_medium_tier_instead_of_blocking(self):
        class Stop:
            done = False
            def is_set(self): return self.done
            def wait(self, delay):
                if delay == .15: return False
                self.done = True
                return True

        session = tracker.Session(level=162)
        for t, v in ((0.0, (226000000, 80.91)), (1.0, (226000000, 80.91)), (2.0, (226519981, 81.09))):
            session.accept(v, t, corroborated=True, baseline_verified=True)

        medium_calls = []
        fast_calls = []

        def fast(rgb):
            fast_calls.append(1)
            # Simulates en_PP-OCRv4_rec_mobile misreading '8' as '3' (-50 EXP fake decrease)
            return SimpleNamespace(txts=('226519931[81.09%]',), scores=(0.94,))

        def medium(rgb):
            medium_calls.append(1)
            return SimpleNamespace(txts=('226519981[81.09%]',), scores=(0.98,))

        image = Image.new('RGB', (180, 27), '#404040')
        image.putpixel((2, 2), (255, 255, 255))
        fake = SimpleNamespace(
            running=True, generation=1, region={'left': 0, 'top': 0, 'width': 180, 'height': 27},
            engine=tracker.TwoTierOcr(medium, fast),
            stop=Stop(), events=queue.Queue(), scan_seconds=0, target_seconds=1, session=session,
        )
        process = SimpleNamespace(nice=lambda value: None, cpu_times=lambda: (0, 0))
        with tempfile.TemporaryDirectory() as tmp, patch.object(tracker, 'BASE', Path(tmp)), \
                patch('psutil.Process', return_value=process), patch('psutil.cpu_percent', return_value=0), \
                patch.object(tracker, 'capture_image', return_value=image):
            tracker.App.worker(fake)
            event = fake.events.get_nowait()
        self.assertGreaterEqual(len(fast_calls), 2)
        self.assertGreaterEqual(len(medium_calls), 2)
        # Re-verified via medium tier -> reports true 226519981, NOT the false decrease 226519931!
        self.assertEqual(event[1], (226519981, 81.09))

    def test_periodic_rediscover_preserves_wider_verified_exp_roi_when_still_valid(self):
        wide_roi = dict(left=.38, top=.95, width=.16, height=.035, reference_aspect=1.6)
        narrow_roi = dict(left=.41, top=.95, width=.13, height=.035, reference_aspect=1.6)
        level_roi = dict(left=.035, top=.95, width=.04, height=.03, reference_aspect=1.6)
        wide_hud = auto_hud.Hud(162, (226519981, 81.09), wide_roi, level_roi, 100, (1600, 1000), 'new')
        narrow_hud = auto_hud.Hud(162, (226519981, 81.09), narrow_roi, level_roi, 100, (1600, 1000), 'new')

        frame = Image.new('RGB', (1600, 1000), (20, 20, 20))
        frame.info['window_id'] = 100
        client = Mock()
        def snap(**kw):
            roi = kw.get('roi')
            if roi is None:
                return frame
            from window_capture import pixel_rect
            x, y, w, h = pixel_rect(roi, *frame.size)
            c = frame.crop((x, y, x+w, y+h))
            c.info['window_id'] = 100
            return c
        client.snapshot.side_effect = snap
        locator = Mock()
        locator.engine = lambda rgb: SimpleNamespace(txts=('226519981[81.09%]',), scores=(0.98,))
        locator.locate.return_value = wide_hud

        now = [1]
        cap = auto_hud.AutomaticCapture(client, locator, lambda: now[0])
        for t in (1, 2):
            now[0] = t
            with self.assertRaises(auto_hud.HudNotFound):
                cap.read(1, 162, False, True)
        now[0] = 3
        first = cap.read(1, 162, False, True)
        self.assertEqual(first.info['window_region'], wide_roi)
        # Keep tracking alive across 30s window before periodic recheck fires.
        for t in (8, 13, 18, 23, 28, 32):
            now[0] = t
            cap.read(1, 162, True, False)

        # At 30s periodic recheck, locator returns a tighter box overlapping the wide one.
        locator.locate.return_value = narrow_hud
        now[0] = 35
        rechecked = cap.read(1, 162, True, False)
        self.assertEqual(rechecked.info['window_region'], wide_roi)

    def test_worker_blank_and_covered_frames_do_not_raise_unbound_allow_fast(self):
        class Stop:
            done = False
            waits = 0
            def is_set(self): return self.done
            def wait(self, delay):
                self.waits += 1
                if delay == .15 and self.waits <= 2:
                    return False
                self.done = True
                return True

        for kind, image in [
            ('blank', Image.new('RGB', (180, 27), (0, 0, 0))),
            ('covered', Image.new('RGB', (180, 27), (220, 120, 20))),
        ]:
            with self.subTest(kind=kind):
                session = tracker.Session(level=168)
                fake = SimpleNamespace(
                    running=True, generation=1, region={'left': 0, 'top': 0, 'width': 180, 'height': 27},
                    engine=Mock(), stop=Stop(), events=queue.Queue(),
                    scan_seconds=0, target_seconds=1, session=session,
                )
                process = SimpleNamespace(nice=lambda value: None, cpu_times=lambda: (0, 0))
                with tempfile.TemporaryDirectory() as tmp, patch.object(tracker, 'BASE', Path(tmp)), \
                        patch('psutil.Process', return_value=process), patch('psutil.cpu_percent', return_value=0), \
                        patch.object(tracker, 'capture_image', return_value=image):
                    tracker.App.worker(fake)
                    event = fake.events.get_nowait()
                self.assertIsNone(event[1])
                self.assertEqual(event[2], '화면/설명창 가림 · 판독 보류')
                self.assertIsNone(event[4])


if __name__ == '__main__':
    unittest.main()
