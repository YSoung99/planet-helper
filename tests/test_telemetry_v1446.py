"""Regression tests for v1.4.46 telemetry-driven improvements."""
import gzip
import os
import queue
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PIL import Image
from PySide6.QtWidgets import QApplication

import auto_hud
import tracker
from mac_app import Controller


class TelemetryFixesTests(unittest.TestCase):
    def test_hud_locator_fast_hint_skips_full_detector_when_unchanged(self):
        exp_roi = dict(left=.40, top=.95, width=.15, height=.035, reference_aspect=1.6)
        level_roi = dict(left=.035, top=.95, width=.04, height=.03, reference_aspect=1.6)
        frame = Image.new('RGB', (1600, 1000), (20, 20, 20))
        frame.info['window_id'] = 77
        hint = auto_hud.Hud(162, (226519981, 81.09), exp_roi, level_roi, 77, (1600, 1000), 'new')

        engine = lambda rgb: SimpleNamespace(txts=('226519981[81.09%]',), scores=(0.98,))
        locator = auto_hud.HudLocator(engine)
        with patch.object(locator, 'read_level', return_value=(162, level_roi, 'new')), \
                patch.object(locator, '_detector', side_effect=AssertionError('must skip full detector')):
            found = locator.locate(frame, hint=hint)
        self.assertEqual(found.level, 162)
        self.assertEqual(found.value, (226519981, 81.09))
        self.assertEqual(found.exp_roi, exp_roi)

    def test_parse_accepts_percent_misread_as_k_only_when_level_total_agrees(self):
        total = tracker.EXP_TABLE[162]
        # Real mismatch observed in hunting logs: 43458794 / 279325937 = 15.558% (~15.55%)
        self.assertEqual(tracker.parse('43458794[15.55k]', total), (43458794, 15.55))
        self.assertEqual(tracker.parse('43458794[15.55K]', total), (43458794, 15.55))
        # Without level total, or when total disagrees, still strictly rejected.
        self.assertIsNone(tracker.parse('43458794[15.55k]'))
        self.assertIsNone(tracker.parse('43458794[55.55k]', total))

    def test_worker_recovers_inconsistent_fast_burst_using_medium_tier(self):
        class Stop:
            done = False
            def is_set(self): return self.done
            def wait(self, delay):
                if delay == .15: return False
                self.done = True
                return True

        session = tracker.Session(level=162)
        for t, v in ((0.0, (211000000, 75.54)), (1.0, (211000000, 75.54)), (2.0, (211500000, 75.72))):
            session.accept(v, t, corroborated=True, baseline_verified=True)

        # Fast tier breaks the 3-frame burst (211748246 -> 211743246 -> 212003210 -> inconsistent!)
        fast_seq = iter([
            '211748246[75.80%]', '211748246[75.80%]',
            '2580-6011[92.38X]', '2580-6011[92.38X]', '2580-6011[92.38X]',
            '212003210[75.89%]', '212003210[75.89%]',
        ])
        def fast(rgb):
            txt = next(fast_seq, '2580-6011[92.38X]')
            return SimpleNamespace(txts=(txt,), scores=(0.94,))

        def medium(rgb):
            return SimpleNamespace(txts=('212003210[75.89%]',), scores=(0.98,))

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
        self.assertEqual(event[1], (212003210, 75.89))

    def test_scan_period_recovers_fast_when_hud_lost_mid_session(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp, patch.object(tracker, 'BASE', Path(tmp)):
            c = Controller(app, start_worker=False, restore=False)
            c.timer.stop()
            try:
                c.auto_hud = True
                c.running = True
                c.target_seconds = 3.0
                c.session.first = (211000000, 75.54)
                c.capture_clients.automatic = SimpleNamespace(hud=None)
                # Lost HUD mid-session (e.g. level-up or dialog) -> fast 1.0s recovery!
                self.assertEqual(c.scan_period(), c.DISCOVERY_PERIOD)
                c.capture_clients.automatic.hud = object()
                self.assertEqual(c.scan_period(), 3.0)
            finally:
                c.key_repeat.shutdown()
                c.start_captures.close()
                c._shutdown_probes()
                c.window.hide()
                c.window.deleteLater()
                app.processEvents()

    def test_prune_diagnostics_compresses_older_large_audit_logs_and_prunes_gz(self):
        with tempfile.TemporaryDirectory() as tmp:
            rec = Path(tmp) / 'records'
            rec.mkdir()
            old_audit = rec / '20261101-100000-001-audit.jsonl'
            mid_audit = rec / '20261102-100000-002-audit.jsonl'
            new_audit = rec / '20261103-100000-003-audit.jsonl'
            big_payload = ('{"raw":"226519981[81.09%]","accepted":true}\n') * 6000  # ~258 KB
            for p in (old_audit, mid_audit, new_audit):
                p.write_text(big_payload, encoding='utf-8')
            tracker.prune_diagnostics(tmp, keep=2)
            # Oldest deleted, middle compressed to .gz, newest stays plain .jsonl
            self.assertFalse(old_audit.exists())
            self.assertFalse(mid_audit.exists())
            mid_gz = rec / '20261102-100000-002-audit.jsonl.gz'
            self.assertTrue(mid_gz.is_file())
            self.assertLess(mid_gz.stat().st_size, len(big_payload) // 5)
            self.assertEqual(gzip.decompress(mid_gz.read_bytes()).decode('utf-8'), big_payload)
            self.assertTrue(new_audit.is_file())


if __name__ == '__main__':
    unittest.main()
