"""SMT checks over mathematical integers/reals. Each proof checks its premises for satisfiability."""
import unittest
from unittest.mock import patch

import z3 as z

import meso
import tracker


class Invariants(unittest.TestCase):
    def prove(self, claim, *premises):
        solver = z.Solver()
        solver.set(timeout=5000)
        solver.add(*premises)
        self.assertEqual(solver.check(), z.sat, 'inconsistent or undecidable premises')
        solver.add(z.Not(claim))
        verdict = solver.check()
        self.assertEqual(verdict, z.unsat, solver.model() if verdict == z.sat else solver.reason_unknown())

    def test_actual_level_up_preserves_gain_and_anchor(self):
        # Symbolic EXP, concrete transition for each cap regime.
        first, last, anchor = z.Ints('first last anchor')
        for old, new, burning in ((43, 45, False), (118, 121, True), (119, 120, True), (170, 171, False)):
            s = tracker.Session(old)
            s.first, s.last, s.rate_anchor = (first, 0), (last, 0), (0, anchor)
            self.assertTrue(s.level_up(new, burning=burning))
            self.prove(z.And(s.gained == last-first, s.last[0]-s.rate_anchor[1] == last-anchor),
                       0 <= first, first <= anchor, anchor <= last, last < tracker.EXP_TABLE[old])

    def test_actual_meso_exclusion_preserves_other_changes(self):
        start, drop, trade, loot = z.Ints('start drop trade loot')
        m = meso.SessionMeso()
        m.start, m.end, m.readings = start, start+drop+trade+loot, 4
        m.large_changes = [drop, trade]
        m.toggle_trade(1)
        self.prove(m.observed_delta() == drop+loot, start >= 0, start+drop >= 0, m.end >= 0)

    def test_chart_pruning_cannot_remove_the_required_predecessor(self):
        # The earlier point may be removed only if its successor is already
        # to the left of every supported cutoff. Inductive step for each pop.
        successor, newest, now, window = z.Reals('successor newest now window')
        self.prove(successor < now-window, successor < newest-tracker.HUNT_WINDOW_KEEP,
                   newest <= now, window >= 0, window <= 60*tracker.CHART_MINUTES)

    def test_replay_old_chart_counterexample(self):
        age = z.Int('age')
        solver = z.Solver()
        window = 60*tracker.CHART_MINUTES
        solver.add(age > 420, age < window)
        self.assertEqual(solver.check(), z.sat)
        second = window - solver.model()[age].as_long()
        for keep, expected in ((420, 1), (tracker.HUNT_WINDOW_KEEP, 2)):
            s = tracker.Session(170)
            s.first, s.started = (0, 0), 0
            with patch.object(tracker, 'HUNT_WINDOW_KEEP', keep):
                for t, value in ((0, 1), (second, 2), (window, 3)):
                    s._add_hunt_point(t, value)
            self.assertEqual(s.hunt_gain(window, window), (expected, window))

    def test_recent_window_cannot_cross_an_earlier_gap(self):
        start, end, latest, cutoff = z.Reals('start end latest cutoff')
        self.prove(z.Not(z.And(start < latest, cutoff < end)), start < end, end <= latest, latest <= cutoff)

    def test_interpolated_exp_is_bounded(self):
        lo, hi, weight = z.Reals('lo hi weight')
        at = lo+(hi-lo)*weight
        self.prove(z.And(lo <= at, at <= hi), lo <= hi, weight >= 0, weight <= 1)

    def test_shared_map_boundary_conserves_rounded_time(self):
        # Units are tenths of a second after quantizing the three endpoints.
        a, b, c = z.Ints('a b c')
        self.prove(z.And(b-a >= 0, c-b >= 0, (b-a)+(c-b) == c-a), 0 <= a, a <= b, b <= c)

    def test_centered_prefix_contrast_identity(self):
        # Two groups of sizes a,b and means x,y. Centering by ANY c cancels.
        a, b, x, y, c = z.Reals('a b x y c')
        prefix = a*(x-c)
        total = prefix+b*(y-c)
        self.prove((a+b)*prefix-a*total == a*b*(x-y), a > 0, b > 0)

    def test_pooled_score_preserves_contrast_order(self):
        # B = between-group sum of squares, T = fixed total sum of squares.
        # t^2 = (n-2)*B/(T-B) for positive residual variance. Cross multiply.
        a, b, total = z.Reals('a b total')
        self.prove((a > b) == (a*(total-b) > b*(total-a)),
                   a >= 0, b >= 0, a < total, b < total)

    def test_time_tolerance_separates_distinct_ledger_milliseconds(self):
        # Each timestamp has absolute error <= 40 ns in this model.
        a, b = z.Ints('a_ms b_ms')
        x, y = z.Reals('x_sec y_sec')
        error = z.RealVal('0.00000004')
        self.prove((z.Abs(x-y) <= tracker.TIME_EPS) == (a == b),
                   z.Abs(x-z.ToReal(a)/1000) <= error, z.Abs(y-z.ToReal(b)/1000) <= error)

    def test_minute_differences_preserve_window_total(self):
        # Induction step from a prefix of chart bars to one additional bar.
        start, last, end, subtotal = z.Ints('start last end subtotal')
        self.prove(z.And(end-last >= 0, subtotal + (end-last) == end-start),
                   0 <= start, start <= last, last <= end, subtotal == last-start)
