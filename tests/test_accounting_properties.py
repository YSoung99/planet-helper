"""Generated traces exercise the real ledger, including persistence and failure paths."""
import math
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from hypothesis import given, settings, strategies as st

import goals
import qt_controller
import rates
import segments
import tracker


def reading(s, exp):
    return exp, round(exp * 100 / s.total, 2)


def session(exp=0, level=170):
    s = tracker.Session(level)
    s.accept(reading(s, exp), 0, baseline_verified=True)
    return s


def exhaustive_split(values):
    # Independent quadratic reference from before the prefix-sum optimization.
    best = None
    for i in range(4, len(values)-3):
        left, right = values[:i], values[i:]
        a, b = sum(left)/len(left), sum(right)/len(right)
        var = (sum((v-a)**2 for v in left)+sum((v-b)**2 for v in right))/(len(values)-2)
        score = abs(a-b)/(math.sqrt(var*(1/len(left)+1/len(right))) or 1e-9)
        if best is None or score > best[0]:
            best = score, i, a, b
    return best


class Accounting(unittest.TestCase):
    @given(st.lists(st.integers(0, 10000), min_size=32, max_size=100),
           st.sampled_from([0, 10**11]), st.sampled_from([1, 7, 1000]))
    def test_fast_split_matches_exhaustive(self, gains, offset, scale):
        values = [offset + v / scale for v in gains]
        self.assertEqual(segments._best_split(list(enumerate(values))), exhaustive_split(values))

    @given(st.integers(16, 50), st.sampled_from([0., 1e-12, 1e-9, 1e-8, 1., 1000.]))
    def test_zero_variance_step_and_numeric_ties(self, length, delta):
        values = [1.]*length + [1.+delta]*length
        self.assertEqual(segments._best_split(list(enumerate(values))), exhaustive_split(values))

    @given(st.integers(0, 10**6), st.integers(1, 499))
    def test_baseline_must_be_repeated_then_one_exp_starts(self, exp, ms):
        s = tracker.Session(170)
        s.accept(reading(s, exp), 0)
        s.accept(reading(s, exp), ms/1000)
        self.assertIsNone(s.first)
        s.accept(reading(s, exp), .5)
        s.accept(reading(s, exp+1), 1)
        self.assertEqual((s.started, s.first_gain, s.gained), (1, 1, 1))

    @given(st.integers(1, 10**6), st.lists(st.integers(1, 60), min_size=3, max_size=40))
    def test_bad_percent_and_old_frames_do_not_count_as_decreases(self, exp, delays):
        s = session(exp)
        t = 0
        for dt in delays:
            t += dt
            s.accept((exp-1, 80.), t, corroborated=True)
            s.accept(reading(s, exp+1), t-1)
        self.assertFalse(s.blocked)
        self.assertEqual((len(s.rows), s.gained), (1, 0))
        s.accept(reading(s, exp+1), t+1)
        self.assertEqual(s.gained, 1)

    @given(st.integers(1, 100), st.booleans(), st.booleans())
    def test_losses_never_rewrite_the_ledger(self, loss, large, corroborated):
        s = session(1000000)
        for t in (1, 2, 3):
            s.accept(reading(s, 1000000-(100000 if large else 0)-loss), t, corroborated=corroborated)
            self.assertEqual(s.blocked, t == 3 and (large or corroborated))
            self.assertEqual((s.gained, len(s.rows)), (0, 1))

    @given(st.integers(3_000_000, 50_000_000), st.integers(1, 10))
    def test_jump_needs_recheck_and_keeps_original_time(self, gain, dt):
        s = session()
        s.accept(reading(s, gain), 1)
        self.assertEqual(s.gained, 0)
        s.accept(reading(s, gain+1), 1+dt)
        self.assertEqual((s.gained, s.started), (gain+1, 1))

    @given(st.integers(10, 175), st.integers(1, 6), st.booleans())
    def test_level_cap_and_shift_preserve_whole_history(self, level, jump, burning):
        s = session(1, level)
        s.accept(reading(s, 2), 1)
        old = list(s.samples)
        allowed = jump <= (3 if burning and level < 120 else 2 if level < 100 else 1)
        self.assertEqual(s.level_up(level+jump, burning=burning), allowed)
        paid = [i for i in range(level, level+jump) if not burning or i >= 120 or (i-level)%2 == 0]
        shift = sum(tracker.EXP_TABLE[i] for i in paid) if allowed else 0
        self.assertEqual(list(s.samples), [(t, e-shift) for t, e in old])
        self.assertEqual((s.gained, s.rate_anchor), (1, (0, 1-shift)))

    @given(st.lists(st.tuples(st.integers(1, 15), st.integers(0, 1000), st.booleans()),
                    min_size=1, max_size=65), st.integers(60, 361), st.integers(0, 8))
    def test_rates_match_unindexed_trace_across_gaps_and_resumes(self, steps, window, age):
        s = session()
        t = exp = 1
        s.accept(reading(s, exp), t)
        for dt, gain, resume in steps:
            t += dt
            exp += gain
            s.resume_boundary_pending = resume
            s.accept(reading(s, exp), t)
        self.assertEqual(s.rate_estimate(t+age, window), rates.estimate(s.samples, s.rate_anchor, t+age, window=window))
        self.assertEqual(s.gained, exp)
        self.assertEqual(s.active_elapsed(t), t-1)

    @settings(max_examples=35, deadline=None)
    @given(st.lists(st.integers(0, 500), min_size=12, max_size=18), st.integers(1, 30))
    def test_chart_retains_twelve_minutes_through_trim_and_restore(self, gains, first):
        s = session()
        s.accept(reading(s, first), 1)
        t = 1
        for gain in gains:
            for _ in range(6):
                t += 10
                s.accept(reading(s, s.gained+gain), t)
        expected = [6*g for g in gains]
        expected[0] += first
        expected = expected[-12:]
        self.assertEqual(qt_controller.recent_minute_gains(s), expected)
        s.accept(s.last, t+400)
        s.trim_after(t)
        s.finish(t, 'end')
        with tempfile.TemporaryDirectory() as folder, patch.object(tracker, 'BASE', Path(folder)):
            app = tracker.App.__new__(tracker.App)
            app.session = s
            app.save_observation()
            restored = tracker.load_saved_session(Path(folder)/'records'/(s.session_id+'.csv'), 170, 3000)
            for current in (s, restored):
                self.assertEqual(qt_controller.recent_minute_gains(current), expected)
                self.assertEqual(current.gained, first+6*sum(gains))
                self.assertEqual(current.elapsed(5000), len(gains)*60)

    @given(st.integers(11, 300), st.integers(1, 20000))
    def test_failed_afk_save_restores_gap_and_samples(self, tail, gain):
        s = session()
        for t in (1, 15, 16):
            s.accept(reading(s, gain*t), t)
        s.accept(s.last, 16+tail)
        before = (s.last_gap, s.rows.copy(), s.samples.copy(), s.hunt_points.copy(), s.ended)
        app = SimpleNamespace(session=s, generation=1, status=Mock(), save_observation=Mock(side_effect=OSError))
        with patch.object(tracker, 'log_error'):
            self.assertFalse(tracker.MeasurementCore.finish_measurement(app, 'end', ended_at=16, trim_trailing=True))
        self.assertEqual((s.last_gap, s.rows, s.samples, s.hunt_points, s.ended), before)

    @given(st.integers(1, 50000), st.integers(1, 1000))
    def test_finished_session_ignores_late_events(self, gain, delay):
        s = session()
        s.accept(reading(s, gain), 1)
        s.finish(2, 'end')
        s.accept(reading(s, gain+10), 2+delay)
        self.assertFalse(s.level_up(171))
        s.finish(4, 'changed')
        self.assertEqual((s.stop_reason, s.elapsed(5000), s.gained, len(s.rows)), ('end', 1, gain, 2))

    @given(st.integers(1, goals.MAX_GOAL), st.sampled_from(goals.BREAK_CHOICES))
    def test_notifications_once_per_crossing(self, goal, minutes):
        a = goals.GoalAlerts(goal, minutes)
        a.update('one', True, 0, 0, True)
        self.assertEqual(len(a.update('one', True, goal, 60*minutes, True)), 1+bool(minutes))
        for sid in ('one', 'restored'):
            self.assertEqual(a.update(sid, True, goal+1, 60*minutes+1, True), [])
        self.assertEqual(goals.parse_goal(f'{goal:,}'), goal)
        self.assertIsNone(goals.parse_goal(str(goal)*5000+'억'))

    @given(st.integers(60, 360), st.integers(1, 10), st.integers(1, 500))
    def test_indexed_suffix_matches_full_walk_after_pruning(self, window, step, gain):
        s = session()
        for t in range(1, 601, step):
            s.accept(reading(s, t*gain), t)
        self.assertGreater(s.samples[0][0], s.rate_anchor[0])
        self.assertEqual(s.rate_estimate(t, window), rates.estimate(s.samples, s.rate_anchor, t, window=window))

    @given(st.sampled_from([float('nan'), float('inf'), float('-inf')]), st.integers(1, 10**5))
    def test_invalid_time_cannot_poison_the_next_observation(self, invalid, gain):
        s = session()
        s.accept(reading(s, gain), invalid)
        s.accept(reading(s, gain), 1)
        self.assertEqual((len(s.rows), s.started, s.gained), (2, 1, gain))

    @given(st.integers(1, 20), st.booleans(), st.integers(0, 12))
    def test_recent_recording_resets_on_source_change_or_long_gap(self, dt, same, age):
        from recent_exp import RecentExp
        recent = RecentExp()
        recent.observe('a', 0, (1, .01))
        recent.observe('a' if same else 'b', dt, (2, .02))
        self.assertEqual(recent.available(dt+age), same and dt <= 10 and age <= 6)

    @given(st.one_of(st.just(1096), st.integers(1, 100_000_000)), st.integers(1, 200))
    def test_minute_boundaries_ignore_clock_origin_but_not_one_millisecond(self, origin, gain):
        s = session()
        for t in range(0, 121, 5):
            now = (origin + t*1000)/1000
            s.accept(reading(s, (1+t)*gain), now)
        self.assertEqual([r['one'] for r in s.minute_snapshots], [61*gain, 60*gain])
        self.assertEqual(qt_controller.recent_minute_gains(s), [61*gain, 60*gain])
        self.assertEqual(s.hunt_gain(60, now-.001), (60*gain, 60))
        self.assertIsNone(s._boundary_exp(now+.001)[0])
        self.assertLess(s._boundary_exp(now-.001)[0], s.last[0])

    @settings(max_examples=25, deadline=None)
    @given(st.integers(2, 60), st.booleans(), st.booleans())
    def test_missing_or_empty_live_file_rebuilt_on_next_flush(self, length, missing, more):
        with tempfile.TemporaryDirectory() as folder, patch.object(tracker, 'BASE', Path(folder)):
            app = tracker.App.__new__(tracker.App)
            app.session = s = session()
            for t in range(1, length):
                s.accept(reading(s, t), t)
            app.save_observation()
            path = Path(folder)/'records'/(s.session_id+'.csv')
            if missing:
                path.unlink()
            else:
                path.write_bytes(b'')
            if more:
                s.accept(reading(s, length), length)
            s.finish(length, 'end')
            app.save_observation()
            app.save_observation()
            restored = tracker.load_saved_session(path, s.level, 500)
            self.assertEqual(restored.rows, s.rows)
            self.assertEqual((restored.gained, restored.ended), (s.gained, 500))

    @settings(max_examples=30, deadline=None)
    @given(st.permutations(tracker.LEDGER_HEADER), st.integers(1, 4000))
    def test_replay_is_independent_of_csv_column_order(self, columns, gain):
        import csv
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'session.csv'
            s = session()
            for t in range(1, 140, 2):
                s.resume_boundary_pending = t == 81
                s.accept(reading(s, t*gain), t)
            with path.open('w', encoding='utf-8-sig', newline='') as stream:
                writer = csv.DictWriter(stream, [*columns, 'extra'])
                writer.writeheader()
                writer.writerows(dict(zip(tracker.LEDGER_HEADER, row)) for row in s.rows)
            restored = tracker.load_saved_session(path, s.level, t)
            self.assertEqual(restored.rows, s.rows)
            self.assertEqual(restored.minute_snapshots, s.minute_snapshots)
            self.assertEqual(restored.hunt_points, s.hunt_points)
            self.assertEqual(restored.last_gap, s.last_gap)
