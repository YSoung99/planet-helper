import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication

import display_panel
import mac_app
import tracker
from liquid_glass import ChipRowLayout


class ChipOverflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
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

    def settle(self, compact):
        c = self.c
        c.compact = compact
        display_panel.resize(c)
        c.window.show()
        self.app.processEvents()
        self.app.processEvents()

    def fill(self, compact, on):
        c = self.c
        prefix = 'compact_' if compact else ''
        texts = {
            'buff_warn_chip': '⏳ 경험치 쿠폰 · 와일드 헌터 1분 미만',
            'potion_chip': '⚠ 엘릭서 12분 뒤 바닥',
            'goal_chip': '목표 3억 · 72%',
            'map_compare_chip': '이 맵 평소 대비 +12%',
        }
        names = {'buff_warn_chip': f'{prefix}buff_warn_chip', 'potion_chip': f'{prefix}potion_chip',
                 'goal_chip': f'{prefix}goal_chip',
                 'map_compare_chip': 'compact_map_chip' if compact else 'map_compare_chip'}
        for key, attr in names.items():
            chip = getattr(c, attr)
            chip.setText(texts[key] if on else '')
            chip.setVisible(on)
        self.app.processEvents()
        self.app.processEvents()

    def layout(self, compact):
        return self.c.compact_chips_layout if compact else self.c.chips_layout

    def test_priority_order_detailed(self):
        self.settle(False)
        self.fill(False, True)
        lay = self.layout(False)
        c = self.c
        hidden = lay.hidden_widgets()
        self.assertTrue(hidden)
        order = [c.buff_warn_chip, c.potion_chip, c.goal_chip, c.map_compare_chip, c.current_label]
        shown = [w for w in order if w not in hidden]
        self.assertEqual(shown, order[:len(shown)])        # hidden ones are always the lowest priorities
        self.assertIn(c.drive_chip if not c.drive_chip.isHidden() else c.jev_button, hidden + [c.jev_button])
        for chip in shown:
            self.assertGreater(chip.width(), 0)
            self.assertGreaterEqual(chip.width(), chip.sizeHint().width())      # never clipped
        for chip in hidden:
            self.assertEqual(chip.width(), 0)

    def test_priority_order_compact(self):
        self.settle(True)
        self.fill(True, True)
        c = self.c
        hidden = self.layout(True).hidden_widgets()
        self.assertTrue(hidden)
        order = [c.compact_buff_warn_chip, c.compact_potion_chip, c.compact_time.parentWidget(),
                 c.compact_goal_chip, c.compact_map_chip, c.compact_meso_chip]
        shown = [w for w in order if w not in hidden]
        self.assertEqual(shown, order[:len(shown)])
        self.assertEqual(self.layout(True).hidden_widgets(), [w for w in order if w in hidden])

    def test_overflow_pill_count_and_tooltip(self):
        for compact, pill_name in ((False, 'overflow_chip'), (True, 'compact_overflow_chip')):
            with self.subTest(compact=compact):
                self.settle(compact)
                self.fill(compact, False)
                pill = getattr(self.c, pill_name)
                self.assertTrue(pill.isHidden())
                self.fill(compact, True)
                hidden = self.layout(compact).hidden_widgets()
                self.assertFalse(pill.isHidden())
                self.assertEqual(pill.text(), f'+{len(hidden)}')
                for chip in hidden:
                    self.assertIn(ChipRowLayout.chip_text(chip), pill.toolTip().split('\n'))
                self.assertGreater(pill.width(), 0)
                row = self.c.compact_chips if compact else self.c.recognition_card
                self.assertGreater(row.width(), 0)
                self.assertLessEqual(pill.geometry().right(), row.width() - 1)
                self.fill(compact, False)
                self.assertTrue(pill.isHidden())

    def test_window_never_grows(self):
        for compact in (False, True):
            with self.subTest(compact=compact):
                self.settle(compact)
                self.fill(compact, False)
                empty = (self.c.window.width(), self.c.window.height())
                self.fill(compact, True)
                self.assertEqual((self.c.window.width(), self.c.window.height()), empty)
                self.assertEqual(self.layout(compact).sizeHint().height(), self.layout(compact).minimumSize().height())

    def test_chips_stay_on_one_row(self):
        for compact in (False, True):
            self.settle(compact)
            self.fill(compact, True)
            lay = self.layout(compact)
            tops = {lay.itemAt(i).widget().y() for i in range(lay.count())
                    if lay.itemAt(i).widget().width() > 0 and not lay.itemAt(i).widget().isHidden()}
            self.assertEqual(len(tops), 1)

    def test_buff_warning_uses_shared_notification_once(self):
        c = self.c
        with patch('qt_controller.QApplication.beep') as beep:
            c.buff_expiry.level = 1
            c.buff_expiry.stamp = 5.0
            c.buff_alert_pending = True
            c.refresh_buff_warning(5.0)
            c.refresh_buff_warning(6.0)
            self.assertEqual(beep.call_count, 1)
        self.assertIn('버프 1분 미만', c.goal_notice[0])
        self.assertEqual(c.goal_notice[0], c.status.get())

    def test_buff_notification_respects_setting(self):
        c = self.c
        c.set_buff_warn(False)
        with patch('qt_controller.QApplication.beep') as beep:
            c.buff_expiry.level = 1
            c.buff_expiry.stamp = 5.0
            c.buff_alert_pending = True
            c.refresh_buff_warning(5.0)
            self.assertEqual(beep.call_count, 0)
            c.set_buff_warn(True)
            c.refresh_buff_warning(6.0)
            self.assertEqual(beep.call_count, 0)     # the event was dropped, not postponed


if __name__ == '__main__':
    unittest.main()
