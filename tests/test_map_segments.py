import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication

import map_compare
import map_segments
import record_history
import tracker
from mac_app import Controller
from tests.test_spot_ranking import row


def seg(name, start, end, exp, **extra):
    return dict(map=name, start=start, end=end, exp=exp, active=end-start, **extra)


class ConfirmationTests(unittest.TestCase):
    def test_change_needs_two_consecutive_reads_of_the_same_new_name(self):
        m = map_segments.MapSegments()
        m.seed('A')
        self.assertFalse(m.observe('B', 100, 1000))
        self.assertEqual(m.current, 'A')
        self.assertTrue(m.observe('B', 145, 1500))
        self.assertEqual(m.current, 'B')
        # the boundary is where the new map was first seen, not the confirming read
        self.assertEqual(m.closed, [seg('A', 0.0, 100.0, 1000)])
        parts = m.segments(300, 4000)
        self.assertEqual([(p['map'], p['exp']) for p in parts], [('A', 1000), ('B', 3000)])

    def test_different_names_do_not_confirm_each_other_and_returning_cancels(self):
        m = map_segments.MapSegments()
        m.seed('A')
        m.observe('B', 100, 1)
        m.observe('C', 145, 2)
        m.observe('B', 190, 3)
        self.assertEqual(m.current, 'A')
        m.observe('A', 235, 4)
        m.observe('B', 280, 5)
        self.assertEqual(m.current, 'A')
        self.assertEqual(m.closed, [])

    def test_failed_reads_never_split_nor_reset(self):
        m = map_segments.MapSegments()
        m.seed('A')
        for stamp in (45, 90, 135):
            self.assertFalse(m.observe(None, stamp, 0))
        self.assertEqual((m.current, m.closed), ('A', []))
        m.observe('B', 200, 5)
        m.observe(None, 245, 6)  # an unreadable check between two sightings is skipped
        self.assertTrue(m.observe('B', 290, 7))
        self.assertEqual(m.closed[0]['end'], 200.0)

    def test_spacing_variant_is_the_same_map(self):
        m = map_segments.MapSegments()
        m.seed('사자왕의성 · 낮은 성벽2')
        m.observe('사자왕의 성 · 낮은 성벽2', 50, 1)
        m.observe('사자왕의 성 · 낮은 성벽2', 95, 2)
        self.assertEqual(m.closed, [])

    def test_first_map_found_by_checks_covers_the_whole_run(self):
        m = map_segments.MapSegments()
        m.observe('A', 45, 10)
        self.assertEqual(m.current, None)
        self.assertTrue(m.observe('A', 90, 20))
        self.assertEqual(m.segments(120, 30), [seg('A', 0.0, 120.0, 30)])

    def test_dominant_is_most_active_time(self):
        m = map_segments.MapSegments()
        m.seed('A')
        m.observe('B', 100, 1)
        m.observe('B', 145, 2)
        m.observe('A', 600, 3)
        m.observe('A', 645, 4)
        self.assertEqual(m.dominant(700, 9), 'B')

    def test_meso_gain_per_segment_and_round_trip(self):
        m = map_segments.MapSegments()
        m.seed('A')
        m.observe('B', 100, 1000, 500)
        m.observe('B', 145, 1500, 900)
        saved = m.as_summary(300, 4000, 2500)
        self.assertEqual([p.get('meso') for p in saved], [500, 2000])
        again = map_segments.MapSegments.from_summary(saved)
        self.assertEqual(again.current, 'B')
        self.assertEqual(again.segments(300, 4000, 2500), saved)
        self.assertEqual(again.segments(400, 5000, 3000)[-1]['exp'], 4000)

    def test_malformed_saved_data_is_ignored(self):
        for bad in (None, 'x', [1], [{'map': 'A'}], [{'map': 'A', 'start': 5, 'end': 1, 'exp': 1, 'active': 1}]):
            self.assertEqual(map_segments.valid_segments(bad), [])
        self.assertIsNone(map_segments.MapSegments.from_summary(None).current)


class RankingAttributionTests(unittest.TestCase):
    def test_segments_attribute_time_and_exp_to_their_own_map(self):
        r = row('1', 'A', 6000, 3600)  # 360000 EXP over an hour; 1/3 of the time on B gave 2/3 of the EXP
        r['map_segments'] = [seg('A', 0, 2400, 120000), seg('B', 2400, 3600, 240000)]
        ranked = {e[0]: e for e in record_history.by_memo_detailed([r])}
        self.assertAlmostEqual(ranked['A'][1], 3000)
        self.assertAlmostEqual(ranked['B'][1], 12000)
        self.assertAlmostEqual(ranked['A'][2], 2400)
        self.assertEqual((ranked['A'][3], ranked['B'][3]), (1, 1))
        self.assertAlmostEqual(sum(e[1]*e[2]/60 for e in ranked.values()), 360000)

    def test_old_record_without_segments_is_unchanged(self):
        r = row('1', 'A', 6000, 3600)
        self.assertEqual(record_history.by_memo_detailed([r])[0][:4], ('A', 6000.0, 3600, 1))
        r['map_segments'] = []
        self.assertEqual(record_history.by_memo_detailed([r])[0][:4], ('A', 6000.0, 3600, 1))

    def test_memo_rename_of_first_map_applies_to_that_map_only(self):
        r = row('1', '새 이름', 6000, 3600)
        r['map_segments'] = [seg('A', 0, 1800, 90000), seg('B', 1800, 2400, 90000), seg('A', 2400, 3600, 180000)]
        ranked = {e[0]: e for e in record_history.by_memo_detailed([r])}
        self.assertEqual(set(ranked), {'새 이름', 'B'})
        self.assertAlmostEqual(ranked['새 이름'][2], 3000)
        self.assertEqual(ranked['새 이름'][3], 1)  # two visits, one record

    def test_empty_memo_uses_segment_maps_and_not_unknown(self):
        r = row('1', '', 6000, 600)
        r['map_segments'] = [seg('A', 0, 600, 60000)]
        self.assertEqual([e[0] for e in record_history.by_memo_detailed([r])], ['A'])
        self.assertIsNone(record_history.unknown_spot([r]))

    def test_meso_follows_segments_and_best_ignores_short_stays(self):
        r = row('1', 'A', 6000, 3600, meso=3_000_000, meso_seconds=3600)
        r['map_segments'] = [seg('A', 0, 3300, 300000, meso=1_000_000), seg('B', 3300, 3600, 60000, meso=2_000_000)]
        ranked = {e[0]: e for e in record_history.by_memo_detailed([r])}
        self.assertAlmostEqual(ranked['B'][4], 2_000_000*3600/300)
        self.assertAlmostEqual(ranked['B'][6], 12000)  # exactly 300 s still counts as a best rate
        r['map_segments'][1] = seg('B', 3300, 3590, 60000, meso=2_000_000)
        r['map_segments'][0] = seg('A', 0, 3300, 300000, meso=1_000_000)
        short = {e[0]: e for e in record_history.by_memo_detailed([r])}
        self.assertEqual(short['B'][6], 0)

    def test_segments_are_saved_by_the_tracker_and_read_back(self):
        session = tracker.Session(level=170)
        session.accept((178583288, 41.72), 0)
        session.accept((178583288, 41.72), 1)
        exp = 178583288
        session.accept((exp + 1000, 41.73), 3)
        session.map_segments.seed('A')
        for stamp in range(4, 130):
            exp += 1000
            session.accept((exp, 41.73), stamp)
            if stamp == 60:
                session.map_segments.observe('B', stamp - session.started, session.last[0] - session.first[0])
            if stamp == 105:
                session.map_segments.observe('B', stamp - session.started, session.last[0] - session.first[0])
        session.finish(130, '사용자 정지')
        with tempfile.TemporaryDirectory() as folder, patch.object(tracker, 'BASE', Path(folder)):
            app = tracker.App.__new__(tracker.App)
            app.session = session
            app.save_observation()
            path = Path(folder)/'records'/(session.session_id+'.csv')
            saved = tracker.json.loads(path.with_suffix('.json').read_text(encoding='utf-8'))
            self.assertEqual([item['map'] for item in saved['map_segments']], ['A', 'B'])
            self.assertEqual(sum(item['exp'] for item in saved['map_segments']), saved['gained'])
            row = record_history.summarize(path)
            self.assertEqual(row['map_segments'], saved['map_segments'])
            restored = tracker.load_saved_session(path, 170, 500.0)
            self.assertEqual(restored.map_segments.current, 'B')
            collected = record_history.collect(folder)
            self.assertEqual(record_history.collect(folder)[0]['map_segments'], collected[0]['map_segments'])  # via cache


def samples(*rates, seconds=600, memo='A', character='본캐'):
    return [row(str(i), memo, rate, seconds, character_name=character) for i, rate in enumerate(rates)]


class BaselineTests(unittest.TestCase):
    def test_median_needs_three_samples_of_five_minutes(self):
        rows = samples(1000, 3000, 2000)
        base = map_compare.baseline(rows, 'A', '본캐')
        self.assertEqual((base['count'], base['median']), (3, 2000))
        self.assertIsNone(map_compare.baseline(rows[:2], 'A', '본캐'))
        short = samples(1000, 3000, 2000, seconds=299)
        self.assertIsNone(map_compare.baseline(short, 'A', '본캐'))
        self.assertIsNone(map_compare.baseline(samples(1000, 3000, 2000, memo='B'), 'A', '본캐'))

    def test_current_session_other_character_and_blocked_are_excluded(self):
        rows = samples(1000, 3000, 2000, 9000)
        self.assertEqual(map_compare.baseline(rows, 'A', '본캐', exclude_session='3'), {'map': 'A', 'count': 3, 'median': 2000})
        rows[0]['character_name'] = '부캐'
        self.assertIsNone(map_compare.baseline(rows[:3], 'A', '본캐'))
        rows = samples(1000, 3000, 2000)
        rows.append(row('x', 'A', 99999, 600, blocked=True))
        self.assertEqual(map_compare.baseline(rows, 'A', '본캐')['median'], 2000)

    def test_segments_count_as_samples(self):
        rows = []
        for i in range(3):
            r = row(str(i), 'B', 1000, 1200)
            r['map_segments'] = [seg('B', 0, 600, 60000), seg('A', 600, 1200, 60000*(i+1))]
            rows.append(r)
        # the record's 20000 EXP is shared 1/2, 2/3, 3/4 to A (by EXP), over A's 600 s each
        self.assertAlmostEqual(map_compare.baseline(rows, 'A', '본캐')['median'], 20000*2/3/10)

    def test_chip_tone_thresholds_and_hiding(self):
        base = {'map': 'A', 'count': 4, 'median': 1000.0}
        self.assertEqual(map_compare.chip(1080, base)[:2], ('이 맵 평소 대비 +8%', 'up'))
        self.assertEqual(map_compare.chip(1050, base)[1], 'up')
        self.assertEqual(map_compare.chip(1044, base)[1], '')
        self.assertEqual(map_compare.chip(956, base)[1], '')
        self.assertEqual(map_compare.chip(950, base)[:2], ('이 맵 평소 대비 -5%', 'down'))
        self.assertEqual(map_compare.chip(1000, base)[0], '이 맵 평소 대비 ±0%')
        self.assertIsNone(map_compare.chip(None, base))
        self.assertIsNone(map_compare.chip(1000, None))
        tip = map_compare.chip(1080, base)[2]
        for text in ('A', '4건', '1,000', '1,080', '레벨'):
            self.assertIn(text, tip)


class ControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = patch.object(tracker, 'BASE', Path(self.temp.name))
        self.base.start()
        self.c = Controller(self.app, start_worker=False, restore=False)
        self.c.timer.stop()
        s = self.c.session
        s.level, s.total, s.started, s.first, s.last = 171, tracker.EXP_TABLE[171], 100.0, (1000, 1.0), (61000, 2.0)
        self.c.running = True

    def tearDown(self):
        self.c.key_repeat.shutdown()
        self.c.start_captures.close()
        self.c.window.hide()
        self.c.window.deleteLater()
        self.app.processEvents()
        self.base.stop()
        self.temp.cleanup()

    def test_checks_split_the_session_and_unreadable_ones_do_not(self):
        c, s = self.c, self.c.session
        s.map_segments.seed('A')
        c._mapseg_state()
        for stamp, name in ((145, None), (190, 'B'), (235, None), (280, 'B')):
            c.map_check_results.put((s.session_id, stamp, name))
        c.apply_map_checks()
        self.assertEqual(s.map_segments.current, 'B')
        self.assertEqual(s.map_segments.closed[0]['end'], 90.0)  # stamp 190 - started 100
        self.assertIn('사냥터 이동 감지', c.status.get())

    def test_old_session_results_are_ignored(self):
        c = self.c
        c._mapseg_state()
        c.session.map_segments.seed('A')
        for stamp in (150, 200):
            c.map_check_results.put(('other-session', stamp, 'B'))
        c.apply_map_checks()
        self.assertEqual(c.session.map_segments.current, 'A')

    def test_chip_shows_and_hides_with_baseline(self):
        c, s = self.c, self.c.session
        c._mapseg_state()
        s.map_segments.seed('A')
        c.map_baseline_key = ('A', '', s.session_id)
        c.map_baseline = {'map': 'A', 'count': 3, 'median': 100.0}
        with patch.object(type(c), 'current_map_rate', lambda self, now: 120.0):
            c.update_map_compare(1000.0)
        self.assertFalse(c.map_compare_chip.isHidden())
        self.assertEqual(c.map_compare_chip.text(), '이 맵 평소 대비 +20%')
        self.assertEqual(c.map_compare_chip.property('tone'), 'up')
        c.map_baseline = None
        c.map_baseline_key = ('A', '', s.session_id)
        c.update_map_compare(2000.0)
        self.assertTrue(c.map_compare_chip.isHidden())

    def test_showing_the_chip_does_not_change_window_size(self):
        c = self.c
        c.window.show()
        self.app.processEvents()
        compact = (c.window.width(), c.window.height())
        c.toggle_display()
        self.app.processEvents()
        detailed = (c.window.width(), c.window.height())
        c.show_map_compare(map_compare.chip(1080, {'map': 'A', 'count': 5, 'median': 1000.0}))
        self.app.processEvents()
        self.assertFalse(c.map_compare_chip.isHidden())
        self.assertEqual((c.window.width(), c.window.height()), detailed)
        c.toggle_display()
        self.app.processEvents()
        self.assertFalse(c.compact_map_chip.isHidden())
        self.assertEqual((c.window.width(), c.window.height()), compact)


if __name__ == '__main__':
    unittest.main()
