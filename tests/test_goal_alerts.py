import json
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

import goals
import tracker
from mac_app import Controller


class GoalMathTests(unittest.TestCase):
    def test_parse_goal(self):
        for text, want in (('3억', 300_000_000), ('5000만', 50_000_000), ('300000000', 300_000_000),
                           ('3억 5000만', 350_000_000), ('1.5억', 150_000_000), ('3,000만', 30_000_000)):
            self.assertEqual(goals.parse_goal(text), want, text)
        for bad in ('', 'abc', '0', '-5', '3억 5천', '99999999999999'):
            self.assertIsNone(goals.parse_goal(bad), bad)

    def test_chip_text(self):
        self.assertEqual(goals.goal_chip_text(216_000_000, 300_000_000), '목표 3억 · 72%')
        self.assertEqual(goals.goal_chip_text(299_999_999, 300_000_000), '목표 3억 · 99%')
        self.assertEqual(goals.goal_chip_text(300_000_000, 300_000_000), '목표 달성 ✓')
        self.assertEqual(goals.format_goal(50_000_000), '5,000만')

    def test_goal_fires_once_and_resets_on_new_measurement(self):
        a = goals.GoalAlerts(default_goal=None)
        a.update('s1', False, 0, 0, True)
        a.set_goal(100, 0)  # set before measuring: survives into the next measurement
        self.assertEqual(a.update('s2', True, 50, 10, True), [])
        self.assertEqual(len(a.update('s2', True, 100, 20, True)), 1)
        self.assertEqual(a.update('s2', True, 150, 30, True), [])
        a.update('s3', True, 0, 0, True)  # new measurement after real data: goal back to default (off)
        self.assertIsNone(a.goal)
        self.assertEqual(a.update('s3', True, 500, 10, True), [])

    def test_default_goal_rearms_for_each_new_measurement(self):
        a = goals.GoalAlerts(default_goal=100)
        a.update('s1', True, 0, 0, True)
        self.assertEqual(len(a.update('s1', True, 100, 5, True)), 1)
        a.update('s2', True, 0, 0, True)
        self.assertEqual(len(a.update('s2', True, 120, 5, True)), 1)

    def test_no_refire_for_restored_or_already_reached(self):
        a = goals.GoalAlerts(default_goal=100)
        self.assertEqual(a.update('old', True, 500, 0, False), [])   # restored record
        self.assertEqual(a.update('old', True, 600, 0, True), [])    # resumed after update, already reached

    def test_goal_survives_level_up_gain_is_monotonic(self):
        a = goals.GoalAlerts(default_goal=100)
        a.update('s', True, 0, 0, True)
        self.assertEqual(a.update('s', True, 99, 1, True), [])
        self.assertEqual(len(a.update('s', True, 101, 2, True)), 1)

    def test_break_default_off_and_multiples(self):
        a = goals.GoalAlerts()
        self.assertEqual(a.update('s', True, 0, 99999, True), [])
        a = goals.GoalAlerts(break_minutes=50)
        a.update('s', True, 0, 0, True)
        self.assertEqual(a.update('s', True, 0, 49 * 60, True), [])
        self.assertEqual(a.update('s', True, 0, 50 * 60, True), ['사냥 50분 · 잠깐 쉬어갈까요?'])
        self.assertEqual(a.update('s', True, 0, 60 * 60, True), [])
        self.assertEqual(a.update('s', True, 0, 100 * 60 + 1, True), ['사냥 100분 · 잠깐 쉬어갈까요?'])

    def test_break_not_fired_when_restored_or_enabled_late(self):
        a = goals.GoalAlerts(break_minutes=30)
        self.assertEqual(a.update('old', True, 0, 95 * 60, False), [])
        self.assertEqual(a.update('old', True, 0, 95 * 60, True), [])
        a = goals.GoalAlerts()
        a.update('s', True, 0, 0, True)
        a.set_break(30, 70 * 60)
        self.assertEqual(a.update('s', True, 0, 80 * 60, True), [])
        self.assertEqual(len(a.update('s', True, 0, 90 * 60, True)), 1)


class GoalControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = patch.object(tracker, 'BASE', Path(self.temp.name))
        self.base.start()
        self.c = Controller(self.app, start_worker=False, restore=False)
        self.c.timer.stop()

    def tearDown(self):
        self.c.key_repeat.shutdown()
        self.c.start_captures.close()
        self.c.window.deleteLater()
        self.app.processEvents()
        self.base.stop()
        self.temp.cleanup()

    def test_chip_and_single_notification(self):
        c = self.c
        c.session.first = (1_000, 0.0)
        c.running = True
        c.goal_alerts.set_goal(300_000_000, 0)
        with patch('qt_controller.QApplication.beep') as beep:
            c.update_goal_alerts(10.0, 216_000_000)
            self.assertEqual(c.goal_chip.text(), '목표 3억 · 72%')
            self.assertEqual(c.compact_goal_chip.text(), '목표 72%')
            self.assertIn('3억', c.compact_goal_chip.toolTip())
            self.assertFalse(c.goal_chip.isHidden())
            c.update_goal_alerts(11.0, 300_000_000)
            c.update_goal_alerts(12.0, 310_000_000)
            self.assertEqual(beep.call_count, 1)
        self.assertEqual(c.goal_chip.text(), '목표 달성 ✓')
        self.assertEqual(c.goal_chip.property('tone'), 'ok')
        self.assertIn('달성', c.goal_notice[0])

    def test_chip_hidden_without_goal(self):
        self.c.update_goal_alerts(1.0, 0)
        self.assertTrue(self.c.goal_chip.isHidden() and self.c.compact_goal_chip.isHidden())

    def test_settings_persist_and_validate(self):
        c = self.c
        c.goal_alerts.default_goal = 300_000_000
        c.set_break_minutes(50)
        saved = json.loads((tracker.BASE / 'settings.json').read_text(encoding='utf-8'))
        self.assertEqual((saved['exp_goal_default'], saved['break_minutes']), (300_000_000, 50))
        config, warning = tracker.load_settings(tracker.BASE / 'settings.json')
        self.assertEqual((config['exp_goal_default'], config['break_minutes'], warning), (300_000_000, 50, None))
        (tracker.BASE / 'settings.json').write_text(json.dumps({'break_minutes': 45, 'exp_goal_default': -1}))
        config, warning = tracker.load_settings(tracker.BASE / 'settings.json')
        self.assertNotIn('break_minutes', config)
        self.assertNotIn('exp_goal_default', config)
        self.assertIsNotNone(warning)

    def test_defaults_when_missing(self):
        self.assertEqual(self.c.goal_alerts.break_minutes, 0)
        self.assertIsNone(self.c.goal_alerts.goal)


if __name__ == '__main__':
    unittest.main()
