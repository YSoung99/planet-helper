import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

import liquid_glass
import qt_controller
import tracker
from mac_app import Controller

READY_RATE = {'status': 'ready', 'cumulative': 8_557_654, 'recent': 9_124_330, 'recent_status': 'ready',
              'recent_seconds': 180, 'duration': 2237, 'asof': 2238, 'age': 1}
# Detailed window height with the same realistic data before the redesign (measured offscreen).
OLD_DETAILED_HEIGHT = 383
OLD_COMPACT_HEIGHT = 166


class RefmixDesignTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = patch.object(tracker, 'BASE', Path(self.temp.name))
        self.base.start()
        self.c = Controller(self.app, start_worker=False, restore=False)
        self.c.timer.stop()
        self.c.session.level = 171
        self.c.session.total = tracker.EXP_TABLE[171]
        self.c.session.started = 1.0

    def tearDown(self):
        self.c.key_repeat.shutdown()
        self.c.start_captures.close()
        self.c.window.hide()
        self.c.window.deleteLater()
        self.app.processEvents()
        self.base.stop()
        self.temp.cleanup()

    def show_rate(self, rate=READY_RATE):
        session = self.c.session
        self.c.rate_display_key = self.c.rate_inputs_key = None
        with patch.object(type(session), 'rate_estimate', lambda self, now: rate):
            self.c.update_rate_display(2238.0)

    def add_potions(self, start=160, end=31):
        c = self.c
        c.potion_slots = [{'name': '파워 엘릭서', 'unit_cost': 3000}]
        c.session.potions.observe('파워 엘릭서', start, 3000, stamp=1)
        c.session.potions.observe('파워 엘릭서', end, 3000, stamp=2)
        with patch.object(type(c.session), 'active_elapsed', lambda self, now=None: 2237.0):
            c.update_potion_display(2238.0)

    def test_ruler_shows_level_progress_in_both_views(self):
        c = self.c
        c.session.last = (round(c.session.total * 0.129), 12.9)
        self.show_rate()
        self.assertAlmostEqual(c.level_ruler.progress, 12.9, places=1)
        self.assertAlmostEqual(c.compact_ruler.progress, 12.9, places=1)
        self.assertEqual(c.progress_label.text(), '12.9')
        # Tick i is lit when i/ticks*100 <= progress: 7 of 51 ticks for 12.9% on the 50-tick ruler.
        self.assertEqual(c.level_ruler.filled_ticks(), 7)
        self.assertEqual(c.compact_ruler.filled_ticks(), 4)
        self.assertEqual(c.level_text.text(), 'Lv.171')
        self.assertTrue(c.level_eta_value.text().startswith('레벨업까지 '))
        self.assertIn('쯤 · 시간당', c.level_eta_sub.text())
        self.assertTrue(c.compact_level_eta.text().endswith('분'))
        self.assertIn('레벨업까지', c.level_eta.text())  # the long sentence is kept for tooltips
        self.assertEqual(c.level_ruler.toolTip(), c.level_eta.text())

    def test_ruler_keeps_progress_while_the_average_is_still_warming_up(self):
        c = self.c
        c.session.last = (round(c.session.total * 0.5), 50.0)
        self.show_rate({'status': 'warming', 'cumulative': 0, 'recent': None, 'recent_status': 'warming',
                        'recent_seconds': 0, 'duration': 20, 'asof': 20, 'age': 0})
        self.assertAlmostEqual(c.level_ruler.progress, 50.0, places=1)
        self.assertTrue(c.level_eta_value.isHidden())
        self.assertIn('평균 집계 후 표시', c.level_eta_sub.text())
        self.assertTrue(c.minute_unit.isHidden())

    def test_ruler_without_an_exp_table_entry_draws_no_progress(self):
        c = self.c
        c.session.total = None
        self.show_rate()
        self.assertIsNone(c.level_ruler.progress)
        self.assertEqual(c.level_ruler.filled_ticks(), 0)
        self.assertEqual(c.progress_label.text(), '—')

    def test_potion_chip_appears_only_when_supply_is_low(self):
        c = self.c
        c.toggle_display()
        c.window.show()
        self.app.processEvents()
        self.assertFalse(c.potion_chip.isVisibleTo(c.window))
        # 129 potions used in 2237s with 31 left: about 9 minutes of supply, under the 10 minute warning.
        self.add_potions(start=160, end=31)
        self.assertTrue(c.potion_chip.isVisibleTo(c.window))
        self.assertTrue(c.potion_chip.text().startswith('⚠ 파워 엘릭서 '))
        self.assertEqual(c.potion_chip.property('tone'), 'warn')
        c.toggle_display()
        self.assertTrue(c.compact_potion_chip.isVisibleTo(c.window))
        self.assertEqual(c.compact_potion_chip.text(), c.potion_chip.text())
        # Plenty of potions left: the chip goes away again in both views.
        c.session.potions.observe('파워 엘릭서', 400, 3000, stamp=3)
        with patch.object(type(c.session), 'active_elapsed', lambda self, now=None: 2237.0):
            c.update_potion_display(2239.0)
        self.assertFalse(c.compact_potion_chip.isVisibleTo(c.window))
        c.toggle_display()
        self.assertFalse(c.potion_chip.isVisibleTo(c.window))

    def test_chips_row_keeps_every_recognition_control(self):
        c = self.c
        c.toggle_display()
        c.window.show()
        self.app.processEvents()
        for widget in (c.current_label, c.auto_checkbox, c.jev_button, c.info_button):
            self.assertTrue(widget.isVisibleTo(c.window), widget)
        self.assertEqual(c.info_button.accessibleName(), '인식 정보')
        # Without a Drive remote there is no sync chip; with one it shows the time and keeps the text in a tooltip.
        self.assertFalse(c.drive_chip.isVisibleTo(c.window))
        import cloud_sync
        c.cloud_remote = 'gdrive:planet-helper'
        cloud_sync.save_state(dict(time=1_700_000_000, ok=True, kind='sync', files=2, added=0, names=0))
        c.update_drive_chip()
        self.assertTrue(c.drive_chip.isVisibleTo(c.window))
        self.assertTrue(c.drive_chip.text().startswith('드라이브 '))
        self.assertIn('동기화', c.drive_chip.toolTip())
        # The nickname line moved into the value chip's tooltip.
        self.assertIn('접속 닉네임', c.current_label.toolTip())

    def test_potion_donut_is_hidden_without_potion_data(self):
        c = self.c
        c.toggle_display()
        c.window.show()
        self.app.processEvents()
        c.update_potion_display(10.0)
        self.assertTrue(c.potion_donut.isHidden())
        self.assertTrue(c.potion_cost_row.isHidden())
        self.assertTrue(c.potion_label.isHidden())
        self.add_potions(start=160, end=31)
        self.assertFalse(c.potion_donut.isHidden())
        self.assertEqual(c.potion_donut.left, 31)
        self.assertAlmostEqual(c.potion_donut.fraction(), 31 / 160)
        self.assertTrue(c.potion_donut.minutes_text.endswith('분'))
        self.assertFalse(c.potion_cost_row.isHidden())
        self.assertTrue(c.potion_cost_value.text().startswith('-'))
        # Removing every slot and record hides it again.
        c.potion_slots = []
        c.session.potions.items.clear()
        c.update_potion_display(2240.0)
        self.assertTrue(c.potion_donut.isHidden())

    def test_detailed_and_compact_windows_are_not_taller_than_before(self):
        c = self.c
        c.session.last = (round(c.session.total * 0.129), 12.9)
        self.add_potions()
        self.show_rate()
        c.window.show()
        self.app.processEvents()
        self.assertLessEqual(c.window.height(), OLD_COMPACT_HEIGHT + 10)
        c.toggle_display()
        self.app.processEvents()
        self.show_rate()
        self.assertLessEqual(c.window.height(), OLD_DETAILED_HEIGHT)
        self.assertEqual(c.window.width(), 640)

    def test_exp_sparkline_reads_per_minute_gains_and_flags_low_minutes(self):
        c = self.c
        series = [70, 74, 66, 78, 30, 24, 62, 72, 76, 70, 68, 64]

        def gain(self, seconds, now):
            n = round(seconds / 60)
            return (sum(series[len(series) - n:]) if n else 0, seconds)

        with patch.object(type(c.session), 'hunt_gain', gain), \
                patch.object(type(c.session), 'elapsed', lambda self, now=None: 720.0):
            self.assertEqual(qt_controller.recent_minute_gains(c.session, 0), series)
        bars = c.exp_bars
        bars.set_values(series)
        self.assertEqual(bars.low_flags(), [v < 35 for v in series])
        bars.set_values([5])
        self.assertEqual(bars.values, [])  # one point is not a trend

    def test_status_pill_tone_follows_the_measurement_state(self):
        c = self.c
        self.assertIsInstance(c.footer, liquid_glass.StatusPill)
        c.running = True
        with patch('time.monotonic', return_value=5):
            c.poll()
        self.assertEqual(c.footer.tone, 'active')
        c.running = False
        with patch('time.monotonic', return_value=6):
            c.poll()
        self.assertEqual(c.footer.tone, 'idle')

    def test_tabs_and_close_button_keep_their_names_in_both_views(self):
        c = self.c
        names = {b.accessibleName() for b in (c.pin_button, c.mode_button, c.history_button, c.close_button)}
        self.assertEqual(names, {'항상 맨 위 고정', '간단 화면 전환', '사냥 기록 비교', '종료'})
        c.window.show()
        self.app.processEvents()
        self.assertFalse(c.history_button.isVisibleTo(c.window))  # compact keeps 고정/상세/설정
        self.assertEqual(c.mode_button.text(), '상세')
        c.toggle_display()
        self.assertTrue(c.history_button.isVisibleTo(c.window))
        self.assertEqual(c.mode_button.text(), '접기')
        self.assertTrue(c.close_button.isVisibleTo(c.window))


if __name__ == '__main__':
    unittest.main()
