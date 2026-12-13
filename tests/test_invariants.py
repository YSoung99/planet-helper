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

    def test_keep_window_on_screen_clamping_and_oversized_pinning(self):
        al, at, aw, ah, wx, wy, ww, wh = z.Ints('al at aw ah wx wy ww wh')
        ar, ab = al + aw - 1, at + ah - 1
        cx = z.If(wx < ar - ww + 1, wx, ar - ww + 1)
        nx = z.If(al > cx, al, cx)
        cy = z.If(wy < ab - wh + 1, wy, ab - wh + 1)
        ny = z.If(at > cy, at, cy)
        self.prove(
            z.And(nx >= al, nx + ww - 1 <= ar, ny >= at, ny + wh - 1 <= ab),
            aw > 0, ah > 0, ww > 0, wh > 0, ww <= aw, wh <= ah,
        )
        self.prove(z.And(nx == al, ny == at), aw > 0, ah > 0, ww > aw, wh > ah)

    def test_expiry_watch_blip_bound_and_debounce(self):
        def step(prev, level, count):
            confirmed = z.If(prev < count, prev, count)
            fired = confirmed > level
            hi = z.If(prev > count, prev, count)
            new_level = z.If(
                fired, confirmed,
                z.If(z.And(prev == 0, count == 0), 0, z.If(level < hi, level, hi)),
            )
            return count, new_level, fired

        k, c, p, l = z.Ints('k c p l')
        # Single-tick blip (0 -> k -> 0) never fires.
        p1, l1, f1 = step(0, 0, k)
        _, _, f2 = step(p1, l1, 0)
        self.prove(z.Not(z.Or(f1, f2)), 0 <= k, k <= 8)

        # Inductive bound 0 <= level <= 8.
        _, l_next, _ = step(p, l, c)
        self.prove(z.And(0 <= l_next, l_next <= 8), 0 <= p, p <= 8, 0 <= l, l <= 8, 0 <= c, c <= 8)

        # Steady count >= 1 fires on exactly the 2nd tick and does not re-fire.
        s1 = step(0, 0, k)
        s2 = step(s1[0], s1[1], k)
        s3 = step(s2[0], s2[1], k)
        self.prove(z.And(z.Not(s1[2]), s2[2], z.Not(s3[2])), 1 <= k, k <= 8)

        # 1-tick dip while active never re-fires when returning to k.
        d1 = step(k, k, c)
        d2 = step(d1[0], d1[1], k)
        d3 = step(d2[0], d2[1], k)
        self.prove(z.Not(z.Or(d1[2], d2[2], d3[2])), 1 <= k, k <= 8, 0 <= c, c < k)

    def test_goal_alerts_single_fire_and_break_idempotence(self):
        goal, g0, g1, g2 = z.Ints('goal g0 g1 g2')
        fired0 = g0 >= goal
        n0 = z.And(z.Not(fired0), g0 >= goal)
        f0 = z.Or(fired0, n0)
        n1 = z.And(z.Not(f0), g1 >= goal)
        f1 = z.Or(f0, n1)
        n2 = z.And(z.Not(f1), g2 >= goal)
        fires = z.If(n0, 1, 0) + z.If(n1, 1, 0) + z.If(n2, 1, 0)
        self.prove(fires <= 1, goal > 0, 0 <= g0, g0 <= g1, g1 <= g2)

        bm, h0, h1 = z.Ints('bm h0 h1')
        done0 = h0 / (bm * 60)
        c1 = h1 / (bm * 60)
        done1 = z.If(c1 > done0, c1, done0)
        self.prove(z.Not(c1 > done1), bm > 0, 0 <= h0, h0 <= h1)

    def test_potion_rollback_and_rebase_invariants(self):
        used0, prev, dropped, recovered, dt = z.Ints('used0 prev dropped recovered dt')
        used_after_drop = used0 + (prev - dropped)
        max_delta = z.If(15 > dt * 2, 15, dt * 2)
        rb_cond = z.And(recovered <= prev, prev - recovered <= max_delta)
        used_after_rb = used0 + (prev - recovered)
        self.prove(
            z.And(used_after_rb >= 0, used_after_rb < used_after_drop),
            used0 >= 0, prev > dropped, dropped >= 0, recovered > dropped, dt >= 0, dt <= 60, rb_cond,
        )

        old_cur, p0, p1, p2 = z.Ints('old_cur p0 p1 p2')
        used_rebased = used0 + (p0 - p2)
        self.prove(
            z.And(used_rebased >= used0, used_rebased - used0 <= 6),
            used0 >= 0, old_cur >= 0, p0 >= 0, p1 >= 0, p2 >= 0,
            old_cur - p0 > 100, 1 <= p0 - p1, p0 - p1 <= 3, 1 <= p1 - p2, p1 - p2 <= 3,
        )

    def test_rates_interpolation_never_divides_by_zero(self):
        left, right, cutoff = z.Reals('left right cutoff')
        eps = z.RealVal('0.0000001')
        self.prove(
            z.And(right - left > 0, cutoff - left > 0, right - cutoff > 0),
            left <= cutoff, cutoff <= right,
            z.Not(z.And(right - cutoff <= eps, cutoff - right <= eps)),
            z.Not(z.And(left - cutoff <= eps, cutoff - left <= eps)),
        )

    def test_repeat_state_never_leaves_stuck_synthetic_key(self):
        en, p_down, s_down, rep = z.Bools('en p_down s_down rep')
        ev = z.Int('ev')
        inv = lambda e, p, sd, r: z.And(
            z.Implies(z.Not(e), z.Not(sd)),
            z.Implies(z.Not(p), z.Not(sd)),
            z.Implies(r, z.And(e, p)),
        )
        en1 = z.If(ev == 4, False, en)
        p1 = z.If(ev == 0, z.If(en, True, p_down),
                  z.If(z.Or(ev == 1, ev == 2, ev == 3, ev == 4), False, p_down))
        rep1 = z.If(ev == 0, z.If(en, True, rep),
                    z.If(z.Or(ev == 1, ev == 2, ev == 3, ev == 4), False, rep))
        sd1 = z.If(ev == 0, z.If(en, True, s_down),
                   z.If(z.Or(ev == 1, ev == 2, ev == 3, ev == 4, ev == 6), False,
                        z.If(ev == 5, z.If(rep, True, s_down), s_down)))
        self.prove(inv(en1, p1, sd1, rep1), inv(en, p_down, s_down, rep), 0 <= ev, ev <= 6)

    def test_chat_history_3slot_exhaustive_model_check(self):
        import sys
        from itertools import product
        from pathlib import Path
        import numpy as np

        qml_dir = str(Path(__file__).resolve().parents[1] / 'qml_proto')
        if qml_dir not in sys.path:
            sys.path.insert(0, qml_dir)
        import chat_mirror as chat

        def mk(idx):
            m = np.zeros((16, 40), dtype=bool)
            m[2:14, 2 + idx * 8:8 + idx * 8] = True
            return chat.Line('ffffff', m)

        lines = {1: mk(0), 2: mk(1), 3: mk(2), 4: mk(3)}

        def run(prev_ids, frame_ids):
            h = chat.History()
            h.previous = [None if x is None else lines[x] for x in prev_ids]
            h.append([None if x is None else lines[x] for x in frame_ids], chat.DEFAULTS, [True] * 7)
            return [next(k for k, l in lines.items() if item['url'] == l.url()) for item in h.items]

        for mask1 in product([False, True], repeat=3):
            for mask2 in product([False, True], repeat=3):
                # 1-row scroll [1,2,3] -> [2,3,4] with arbitrary occlusion and >= 1 anchor.
                p = [1 if mask1[0] else None, 2 if mask1[1] else None, 3 if mask1[2] else None]
                f = [2 if mask2[0] else None, 3 if mask2[1] else None, 4 if mask2[2] else None]
                if any(a is not None and a == b for a, b in zip(p[1:], f[:2])):
                    already = {x for x in p if x is not None}
                    expected = [x for x in f if x is not None and x not in already]
                    self.assertEqual(run(p, f), expected, (p, f))
                # Stationary [1,2,3] with arbitrary occlusion/recovery and >= 1 anchor: zero duplicates.
                fs = [1 if mask2[0] else None, 2 if mask2[1] else None, 3 if mask2[2] else None]
                if any(a is not None and a == b for a, b in zip(p, fs)):
                    already = {x for x in p if x is not None}
                    got = run(p, fs)
                    self.assertFalse(any(x in already for x in got), (p, fs, got))
