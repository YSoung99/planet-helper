"""Compare the HUD with independent clock and rate calculations on generated traces."""
import unittest

from hypothesis import example, given, strategies as st

from rates import estimate
from tests.controller_case import ControllerCase


class WindowBoundaries(unittest.TestCase):
    @given(st.integers(20000, 100_000_000))
    @example(20003)
    def test_interruption_expires_exactly_at_three_minutes(self, ms):
        # An exact observation at the left edge belongs to the new interval.
        points = [(0, 0)] + [((ms + dt*1000)/1000, 2000+dt) for dt in range(0, 181, 10)]
        end = points[-1][0]
        for opts in ({}, {'continuous_since': ms/1000}, {'last_gap': (0, ms/1000)}):
            result = estimate(points, points[0], end, **opts)
            self.assertEqual(result['recent'], 60)
            early = points[:-1] + [(end-.001, 2180)]
            self.assertEqual(estimate(early, points[0], end, **opts)['recent_status'], 'gap')

    @given(st.integers(1, 999), st.integers(1, 999), st.integers(0, 90000))
    def test_different_capture_phases_give_the_same_linear_rate(self, offset1, offset2, velocity):
        for phase in (offset1, offset2):
            points = [(i+phase/1000, (1000*i+phase)*velocity) for i in range(0, 400, 7)]
            result = estimate(points, points[0], points[-1][0], continuous_since=points[0][0])
            self.assertEqual(result['recent_seconds'], 180)
            self.assertAlmostEqual(result['recent'], velocity*60000, delta=1e-5)


class WindowHUD(ControllerCase):
    def test_rolling_rate_must_not_wait_for_the_cumulative_display_bucket(self):
        c = self.c
        s = c.session
        s.accept((0, 0.), 0, baseline_verified=True)
        for t in range(1, 182):
            s.accept((100*t, round(100*t*100/s.total, 2)), t)
        c.update_rate_display(181)
        c.update_completed_minute(180)
        self.assertEqual((c.six_label.text(), c.recent_rate_asof), ('6,000', '3:00'))
        self.assertEqual(c.minute_gain_asof, '3:00')
        s.accept((21200, round(21200*100/s.total, 2)), 182)
        c.update_rate_display(182)
        c.update_completed_minute(181)
        self.assertEqual((c.six_label.text(), c.recent_rate_asof), ('7,000', '3:01'))
        self.assertIn('0:01.000 ~ 3:01.000', c.six_label.toolTip())
        self.assertEqual(c.minute_label.text(), '6,000')
        self.assertEqual(c.recent_minute.text(), '6,000')
        self.assertEqual(c.recent_rate_period, 180)
        c.update_rate_display(190)
        self.assertEqual((c.six_label.text(), c.recent_rate_period), ('인식 지연', 0))
        s.accept(s.last, 193)
        c.update_rate_display(193)
        self.assertEqual((c.six_label.text(), c.recent_rate_period), ('관측 공백', 0))
