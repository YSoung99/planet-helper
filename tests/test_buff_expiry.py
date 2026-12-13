import unittest
from pathlib import Path

from PIL import Image

import buff_expiry
from buff_expiry import EMPTY, NONE, SECONDS, ExpiryWatch

FIXTURES = Path(__file__).parent / 'fixtures'
# Row crops from a real 2648x1374 capture, pasted back at their original position.
ROW_ORIGIN = (2150, 200)


def frame_with(name, scale=1.0):
    frame = Image.new('RGB', (2648, 1374), (70, 120, 45))
    frame.paste(Image.open(FIXTURES / name).convert('RGB'), ROW_ORIGIN)
    if scale != 1.0:
        frame = frame.resize((round(frame.width * scale), round(frame.height * scale)), Image.Resampling.LANCZOS)
    return frame


def states(frame):
    return [state for state, _ in buff_expiry.scan(frame)][:6]


class ClassificationTests(unittest.TestCase):
    def test_darkened_icons_with_orange_seconds_are_flagged(self):
        # Two icons nearly black with 14 s left (orange digits); lion shows 53 min (blue).
        self.assertEqual(states(frame_with('buff-row-dark-orange.png')),
                         [NONE, NONE, SECONDS, SECONDS, NONE, EMPTY])

    def test_blue_minutes_are_not_flagged(self):
        self.assertEqual(states(frame_with('buff-row-blue-only.png')), [NONE] * 5 + [EMPTY])

    def test_mixed_row(self):
        self.assertEqual(states(frame_with('buff-row-mixed.png')),
                         [NONE, NONE, SECONDS, NONE, SECONDS, EMPTY])

    def test_other_window_sizes(self):
        for scale in (.5, .75, 1.2):
            with self.subTest(scale=scale):
                self.assertEqual(states(frame_with('buff-row-dark-orange.png', scale)),
                                 [NONE, NONE, SECONDS, SECONDS, NONE, EMPTY])

    def test_frame_without_buffs(self):
        self.assertEqual(set(states(Image.new('RGB', (2648, 1374), (70, 120, 45)))), {EMPTY})
        self.assertEqual(set(states(Image.new('RGB', (2648, 1374), (20, 20, 20)))), {EMPTY})

    def test_solid_orange_blob_is_not_flagged_as_seconds(self):
        import cv2
        import numpy as np

        cell = np.zeros((80, 80, 3), dtype=np.uint8)
        cell[42:74, 8:60] = (255, 140, 20)
        hsv = cv2.cvtColor(cell, cv2.COLOR_RGB2HSV_FULL)
        self.assertEqual(buff_expiry.classify_cell(hsv), NONE)


def row(*states_):
    return [(state, 0) for state in states_]


class WatchTests(unittest.TestCase):
    def test_needs_two_scans_and_fires_once(self):
        watch = ExpiryWatch()
        calm, hot = row(NONE, NONE), row(NONE, SECONDS)
        self.assertFalse(watch.update(calm, 0))
        self.assertFalse(watch.update(hot, 2))
        self.assertFalse(watch.active)
        self.assertTrue(watch.update(hot, 4))
        self.assertTrue(watch.active)
        for step in range(3):
            self.assertFalse(watch.update(hot, 6 + 2 * step))
        self.assertEqual(watch.text(10), '⏳ 버프 1분 미만')

    def test_single_scan_blip_never_fires(self):
        watch = ExpiryWatch()
        for stamp, scan in enumerate([row(NONE), row(SECONDS), row(NONE), row(NONE)]):
            self.assertFalse(watch.update(scan, stamp * 2))
        self.assertFalse(watch.active)

    def test_clears_and_fires_again_for_next_event(self):
        watch = ExpiryWatch()
        hot, calm = row(SECONDS, NONE), row(NONE, NONE)
        watch.update(hot, 0)
        self.assertTrue(watch.update(hot, 2))
        watch.update(calm, 4)
        watch.update(calm, 6)
        self.assertFalse(watch.active)
        self.assertEqual(watch.text(6), '')
        watch.update(hot, 8)
        self.assertTrue(watch.update(hot, 10))

    def test_recast_shifting_the_cell_is_one_event(self):
        watch = ExpiryWatch()
        watch.update(row(SECONDS, NONE), 0)
        self.assertTrue(watch.update(row(SECONDS, NONE), 2))
        self.assertFalse(watch.update(row(NONE, SECONDS), 4))
        self.assertTrue(watch.active)

    def test_second_expiry_fires_again(self):
        watch = ExpiryWatch()
        one, two = row(SECONDS, NONE), row(SECONDS, SECONDS)
        watch.update(one, 0)
        self.assertTrue(watch.update(one, 2))
        watch.update(two, 4)
        self.assertTrue(watch.update(two, 6))

    def test_names_a_recently_matched_registered_buff(self):
        watch = ExpiryWatch()
        watch.note_match('coupon', 1, 0)
        hot = row(NONE, SECONDS)
        watch.update(hot, 100)
        watch.update(hot, 102)
        self.assertEqual(watch.text(102), '⏳ 경쿠 1분 미만')
        stale = ExpiryWatch()
        stale.note_match('coupon', 1, 0)
        stale.update(hot, 500)
        stale.update(hot, 502)
        self.assertEqual(stale.text(502), '⏳ 버프 1분 미만')

    def test_chip_hides_when_scans_stop(self):
        watch = ExpiryWatch()
        hot = row(SECONDS)
        watch.update(hot, 0)
        watch.update(hot, 2)
        self.assertNotEqual(watch.text(5), '')
        self.assertEqual(watch.text(60), '')

    def test_slot_at_maps_window_x_to_cell(self):
        self.assertEqual(buff_expiry.slot_at(2600, 2648, 1374), 0)
        self.assertEqual(buff_expiry.slot_at(2526, 2648, 1374), 1)
        self.assertEqual(buff_expiry.slot_at(2292, 2648, 1374), 4)


if __name__ == '__main__':
    unittest.main()


class ControllerWiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import os
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        import tempfile
        from unittest.mock import patch
        import mac_app
        import tracker
        self.temp = tempfile.TemporaryDirectory()
        self.base = patch.object(tracker, 'BASE', Path(self.temp.name))
        self.base.start()
        self.c = mac_app.Controller(self.app, start_worker=False, restore=False)
        self.c.timer.stop()

    def tearDown(self):
        self.c.key_repeat.shutdown()
        self.c.start_captures.close()
        self.c.window.deleteLater()
        self.app.processEvents()
        self.base.stop()
        self.temp.cleanup()

    def test_chip_follows_real_capture_scans_and_setting(self):
        c = self.c
        frame = frame_with('buff-row-dark-orange.png')
        self.assertTrue(c.buff_warn)
        c.refresh_buff_warning(0)
        self.assertTrue(c.buff_warn_chip.isHidden())
        c.scan_buff_expiry(frame, 0)
        c.refresh_buff_warning(0)
        self.assertTrue(c.buff_warn_chip.isHidden())          # first scan only
        c.scan_buff_expiry(frame, 2)
        c.refresh_buff_warning(2)
        self.assertFalse(c.buff_warn_chip.isHidden())
        self.assertEqual(c.buff_warn_chip.text(), '⏳ 버프 1분 미만')
        self.assertEqual(c.compact_buff_warn_chip.text(), '⏳ 버프 1분 미만')
        c.scan_buff_expiry(frame_with('buff-row-blue-only.png'), 4)
        c.scan_buff_expiry(frame_with('buff-row-blue-only.png'), 6)
        c.refresh_buff_warning(6)
        self.assertTrue(c.buff_warn_chip.isHidden())
        c.scan_buff_expiry(frame, 8)
        c.scan_buff_expiry(frame, 10)
        c.set_buff_warn(False)
        c.refresh_buff_warning(10)
        self.assertTrue(c.buff_warn_chip.isHidden())
        import json
        saved = json.loads((Path(self.temp.name) / 'settings.json').read_text(encoding='utf-8'))
        self.assertIs(saved['buff_warn'], False)
