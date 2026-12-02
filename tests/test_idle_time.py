"""Plain timer behavior: pauses and capture delays do not stop or subtract hunting time."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import tracker


def value(exp, level=176):
    return exp, round(exp/tracker.EXP_TABLE[level]*100, 2)


def hunt(s, exp, start, end, per_second=1000, step=5):
    t = start
    while t < end:
        t += step
        if per_second: exp += per_second*step
        s.accept(value(exp), t)
    return exp


class IdleTimeTests(unittest.TestCase):
    def build(self):
        s = tracker.Session(level=176)
        base = 1000000
        s.accept(value(base), -2); s.accept(value(base), -1)
        s.accept(value(base+1000), 0)            # first increase starts the timer
        exp = hunt(s, base+1000, 0, 300)          # 5 min hunting
        exp = hunt(s, exp, 300, 900, per_second=0)  # 10 min pause
        exp = hunt(s, exp, 900, 1200)             # 5 min hunting
        return s, base, exp

    def test_pauses_are_not_subtracted_from_hunting_time_or_rates(self):
        s, base, exp = self.build()
        self.assertEqual(s.idle(1200), 0)
        self.assertFalse(s.resting(1200))
        self.assertAlmostEqual(s.active_elapsed(1200), 1200)
        gained, hourly, _, _ = s.stats(1200)
        self.assertAlmostEqual(hourly, gained/1201*3600)
        rate = s.rate_estimate(1200)
        self.assertEqual(rate['status'], 'ready')
        self.assertAlmostEqual(rate['duration'], 1201)

    def test_pause_shorter_than_three_minutes_stays_hunting_time(self):
        s = tracker.Session(level=176)
        s.accept(value(1000), -2); s.accept(value(1000), -1); s.accept(value(2000), 0)
        exp = hunt(s, 2000, 0, 100)
        exp = hunt(s, exp, 100, 270, per_second=0)  # 170s without EXP
        hunt(s, exp, 270, 300)
        self.assertEqual(s.idle(300), 0)
        self.assertAlmostEqual(s.active_elapsed(300), 300)

    def test_six_minute_window_tracks_real_elapsed_timer(self):
        s, base, exp = self.build()
        gain, covered = s.hunt_gain(360, 1200)
        self.assertEqual(covered, 360)
        self.assertAlmostEqual(gain, 300*1000, delta=5000)
        one, _ = s.hunt_gain(60, 1200)
        self.assertAlmostEqual(one, 60000, delta=5000)  # anchored at the observation before the first gain

    def test_pause_or_capture_delay_does_not_freeze_hunting_time(self):
        s = tracker.Session(level=176)
        s.accept(value(1000), -2); s.accept(value(1000), -1); s.accept(value(2000), 0)
        hunt(s, 2000, 0, 100)
        hunt(s, 2000+100000, 100, 400, per_second=0)
        self.assertFalse(s.resting(400))
        self.assertAlmostEqual(s.active_elapsed(400), 400)
        self.assertAlmostEqual(s.active_elapsed(415), 415)

    def test_restore_uses_plain_elapsed_time(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(tracker, 'BASE', Path(folder)):
            s, base, exp = self.build()
            app = tracker.App.__new__(tracker.App)
            app.session, app.running, app.generation, app.save_warning = s, True, 0, ''
            with patch.object(tracker.time, 'monotonic', return_value=1200):
                app.finish_measurement('사용자 정지')
            restored = tracker.load_saved_session(Path(folder)/'records'/(s.session_id+'.csv'), 176, 5000)
            self.assertEqual(restored.idle(5000), 0)
            self.assertAlmostEqual(restored.active_elapsed(5000), 1200)
            self.assertEqual(restored.hunt_gain(360, 5000), s.hunt_gain(360, 1200))


if __name__ == '__main__':
    unittest.main()
