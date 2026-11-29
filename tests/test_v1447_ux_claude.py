"""v1.4.47 Lane B: digit-locked spot clustering, history quarantine, EXP-continuity names, quiet banner."""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import map_name
import record_history
import tracker


class TempBase(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.base = Path(self._dir.name)
        (self.base/'records').mkdir()
        record_history._memory_cache.clear()

    def tearDown(self):
        record_history._memory_cache.clear()
        self._dir.cleanup()

    def write_memos(self, memos):
        (self.base/'records'/'memos.json').write_text(json.dumps(memos, ensure_ascii=False), encoding='utf-8')


class FuzzySpotTests(TempBase):
    def test_floor_suffix_typo_joins_same_digits(self):
        self.write_memos({'a': '소림사 · 장경각3~4층', 'b': '소림사 · 장경각1~2층'})
        self.assertEqual(map_name.resolve('소렴사 · 장경각3~4총', self.base), '소림사 · 장경각3~4층')

    def test_different_floors_never_merge(self):
        self.write_memos({'a': '소림사 · 장경각3~4층'})
        self.assertEqual(map_name.resolve('소림사 · 장경각1~2층', self.base), '소림사 · 장경각1~2층')
        self.assertEqual(map_name.resolve('소렴사 · 장경각1~2총', self.base), '소렴사 · 장경각1~2총')

    def test_missing_digit_never_merges(self):
        self.write_memos({'a': '사자왕의 성 · 낮은 성벽2'})
        self.assertEqual(map_name.resolve('사자왕의 성 · 낮은 성벽스', self.base), '사자왕의 성 · 낮은 성벽스')

    def test_confirmed_name_preferred_and_exact_paths_unchanged(self):
        (self.base/'records'/'map-names.json').write_text(json.dumps(
            {'auto': {'o': '소림사 · 장경각3~4층'}, 'alias': {'x': '소림사 · 장경각 3~4층'}},
            ensure_ascii=False), encoding='utf-8')
        self.write_memos({'o': '소림사 · 장경각3~4층'})
        self.assertEqual(map_name.resolve('x', self.base), '소림사 · 장경각 3~4층')
        self.assertEqual(map_name.resolve('소렴사 · 장경각3~4총', self.base), '소림사 · 장경각 3~4층')

    def test_short_text_skips_fuzzy(self):
        self.write_memos({'a': '성벽2'})
        self.assertEqual(map_name.resolve('섬벽2', self.base), '섬벽2')


class FakeMeso:
    large_changes = []

    def hunted(self): return None
    def excluded_trade(self): return 0
    def measured_seconds(self, active): return None


def fake_session(level_ups, *, first=(1000, 0.0), last=(5000, 0.0), blocked=False, stop_reason=None):
    return SimpleNamespace(
        started=0.0, blocked=blocked, stop_reason=stop_reason, first=first, last=last, level_ups=level_ups,
        level=level_ups[-1][1] if level_ups else 150, character_name=None, exp_buff_intervals={},
        meso=FakeMeso(), potions=SimpleNamespace(as_dict=lambda: {}), gap_gain=0, minute_snapshots=[],
        active_elapsed=lambda now: 600.0, idle=lambda now: 0.0, gap_seconds=lambda now: 0.0,
        rate_estimate=lambda now: {'cumulative': 400.0, 'rate_gain': 4000, 'duration': 600.0})


class SummarizeQuarantineTests(TempBase):
    def summarize(self, session, level):
        path = self.base/'records'/'20261120-100000.csv'
        path.write_text('', encoding='utf-8')
        path.with_suffix('.json').write_text(json.dumps({'level': level}), encoding='utf-8')
        with mock.patch.object(tracker, 'load_saved_session', return_value=session):
            return record_history.summarize(path)

    def test_big_level_jump_is_quarantined(self):
        row = self.summarize(fake_session([(153, 179, 10**9)]), 179)
        self.assertTrue(row['suspect_jump'])
        self.assertTrue(row['blocked'])
        self.assertEqual(row['stop_reason'], record_history.JUMP_REASON)
        self.assertEqual((row['start_level'], row['end_level']), (153, 179))
        self.assertEqual(row['start_exp_raw'], 1000 + 10**9)
        self.assertEqual(row['end_exp_raw'], 5000)
        row['blocked_ack'] = False
        self.assertEqual(list(record_history.comparable([row])), [])
        # Round-trips through the summary cache.
        decoded = record_history._decode_cached_row(json.loads(json.dumps(record_history._encode_cached_row(row),
                                                                             default=str)))
        for key in ('suspect_jump', 'start_level', 'end_level', 'start_exp_raw', 'end_exp_raw'):
            self.assertEqual(decoded[key], row[key])

    def test_normal_level_up_is_kept(self):
        row = self.summarize(fake_session([(150, 151, 100)]), 151)
        self.assertFalse(row['suspect_jump'])
        self.assertFalse(row['blocked'])
        burning = self.summarize(fake_session([(100, 103, 100)]), 103)
        self.assertFalse(burning['suspect_jump'])
        after_cap = self.summarize(fake_session([(150, 153, 100)]), 153)
        self.assertTrue(after_cap['suspect_jump'])

    def test_existing_stop_reason_is_preserved(self):
        row = self.summarize(fake_session([(153, 179, 1)], blocked=True, stop_reason='원래 이유'), 179)
        self.assertEqual(row['stop_reason'], '원래 이유')


def base_row(session_id, **extra):
    row = dict(session_id=session_id, started=datetime(2026, 11, 20, 10), level=150, active=600.0, idle=0.0,
               character_name=None, detected_character=None, exp_buff_intervals={}, level_ups=0, meso=None,
               meso_trade=0, meso_large_changes=0, meso_seconds=None, potions={}, gained=4000,
               per_minute=400.0, rate_gain=4000, rate_seconds=600.0, gap=0.0, gap_gain=0, blocked=False,
               stop_reason=None, suspect_jump=False, start_level=150, end_level=150, start_exp_raw=None,
               end_exp_raw=None, changes=[], memo='', stalls={}, blocked_ack=False, character_inferred=False)
    row.update(extra)
    return row


class ComparableAckTests(TempBase):
    def test_small_decrease_included_plain_blocked_excluded(self):
        small = base_row('s', blocked=True, stop_reason='작은 감소 충돌 · 3회')
        plain = dict(session_id='p', per_minute=400.0, blocked=True)
        jumped = base_row('j', blocked=True, suspect_jump=True, stop_reason='작은 감소 충돌')
        self.assertTrue(record_history.is_small_decrease_conflict(small))
        self.assertFalse(record_history.is_small_decrease_conflict(jumped))
        self.assertEqual([row['session_id'] for row in record_history.comparable([small, plain, jumped])], ['s'])

    def test_blocked_ack_toggle(self):
        record_history.save_blocked_ack({'a': True, 'b': True}, self.base)
        self.assertEqual(record_history.load_blocked_ack(self.base), {'a': True, 'b': True})
        record_history.save_blocked_ack({'b': False}, self.base)
        self.assertEqual(record_history.load_blocked_ack(self.base), {'a': True})
        acked = base_row('a', blocked=True, stop_reason='유효한 감소', blocked_ack=True)
        self.assertEqual(len(list(record_history.comparable([acked]))), 1)

    def test_collect_attaches_ack(self):
        record_history.save_blocked_ack({'20261120-100000': True}, self.base)
        path = self.base/'records'/'20261120-100000.csv'
        path.write_text('', encoding='utf-8')
        summary = base_row('20261120-100000', blocked=True)
        for key in ('memo', 'stalls', 'detected_character', 'blocked_ack', 'character_inferred'):
            summary.pop(key)
        with mock.patch.object(record_history, 'summarize', return_value=summary), \
                mock.patch.object(record_history, '_save_summary_cache'):
            rows = record_history.collect(self.base)
        self.assertTrue(rows[0]['blocked_ack'])
        self.assertFalse(rows[0]['character_inferred'])


class PeriodSummaryJumpTests(unittest.TestCase):
    def rows(self, ack=False):
        start = datetime(2026, 11, 24, 10)
        real = base_row('r', started=start, character_name='해솔', gained=4000, level_ups=1)
        jump = base_row('j', started=start + timedelta(hours=1), character_name='다른캐릭', gained=9_000_000_000,
                        level_ups=1, blocked=True, suspect_jump=True, stop_reason=record_history.JUMP_REASON,
                        blocked_ack=ack, active=1200.0)
        return [jump, real]

    def test_unacknowledged_jump_excluded_from_totals(self):
        summary = record_history.period_summary(self.rows(), datetime(2026, 11, 23))
        self.assertEqual((summary['count'], summary['gained'], summary['level_ups'], summary['active']),
                         (1, 4000, 1, 600.0))
        self.assertEqual(summary['characters'], [('해솔', 4000)])
        text = record_history.period_text(self.rows(), now=datetime(2026, 11, 25, 12))
        self.assertNotIn('다른캐릭', text)
        self.assertIn('1회', text)

    def test_acknowledged_jump_counts_again(self):
        summary = record_history.period_summary(self.rows(ack=True), datetime(2026, 11, 23))
        self.assertEqual((summary['count'], summary['gained'], summary['level_ups']), (2, 9_000_004_000, 2))
        self.assertEqual(dict(summary['characters']), {'해솔': 4000, '다른캐릭': 9_000_000_000})


def level_pair():
    for level in sorted(tracker.EXP_TABLE, key=lambda level: (abs(level - 150), level)):
        if level + 1 in tracker.EXP_TABLE and tracker.EXP_TABLE[level] >= 100_000:
            return level
    return None


class InheritTests(unittest.TestCase):
    def setUp(self):
        self.level = level_pair()
        if self.level is None:
            self.skipTest('EXP table has no consecutive levels')
        self.need = tracker.EXP_TABLE[self.level]
        self.t0 = datetime(2026, 11, 20, 10)

    def named(self, sid, end_exp, end_level=None, minutes=0):
        return base_row(sid, started=self.t0 + timedelta(minutes=minutes), character_name='해솔',
                        detected_character='해솔', start_level=self.level, end_level=end_level or self.level,
                        start_exp_raw=0, end_exp_raw=end_exp)

    def unnamed(self, sid, start_level, start_exp, minutes=30, **extra):
        return base_row(sid, started=self.t0 + timedelta(minutes=minutes), start_level=start_level,
                        end_level=start_level, start_exp_raw=start_exp, end_exp_raw=start_exp + 10, **extra)

    def test_same_level_within_five_percent(self):
        prev = self.named('a', 1000)
        row = self.unnamed('b', self.level, 1000 + int(self.need * .04))
        record_history.inherit_characters([row, prev])
        self.assertEqual(row['character_name'], '해솔')
        self.assertTrue(row['character_inferred'])
        self.assertIsNone(row['detected_character'])
        self.assertFalse(prev['character_inferred'])

    def test_next_level_across_boundary(self):
        prev = self.named('a', self.need - int(self.need * .01))
        row = self.unnamed('b', self.level + 1, int(self.need * .01))
        record_history.inherit_characters([prev, row])
        self.assertEqual(row['character_name'], '해솔')

    def test_rejects_big_gap_and_negative(self):
        prev = self.named('a', 1000)
        far = self.unnamed('b', self.level, 1000 + int(self.need * .06))
        back = self.unnamed('c', self.level, 500, minutes=40)
        record_history.inherit_characters([prev, far, back])
        self.assertIsNone(far['character_name'])
        self.assertIsNone(back['character_name'])

    def test_chain_and_suspect_jump_breaks(self):
        prev = self.named('a', 1000)
        first = self.unnamed('b', self.level, 1000)
        second = self.unnamed('c', self.level, 1010, minutes=60)
        record_history.inherit_characters([prev, first, second])
        self.assertEqual(second['character_name'], '해솔')
        prev = self.named('a', 1000)
        jump = self.unnamed('j', self.level, 1000, suspect_jump=True)
        later = self.unnamed('k', self.level, 1000, minutes=60)
        record_history.inherit_characters([prev, jump, later])
        self.assertIsNone(jump['character_name'])
        self.assertIsNone(later['character_name'])

    def test_other_character_in_between_blocks(self):
        prev = self.named('a', 1000)
        other = dict(self.named('o', 50_000, minutes=10), character_name='다른캐릭')
        row = self.unnamed('b', self.level, 1000)
        record_history.inherit_characters([prev, other, row])
        self.assertIsNone(row['character_name'])


class DialogTests(TempBase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_spot_merge_context_action(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QInputDialog
        rows = [base_row('20261120-100000', memo='소림사 · 장경각3~4층'),
                base_row('20261120-110000', memo='소림사 · 장경각3~4층'),
                base_row('20261120-120000', memo='소렴사 · 장경각3~4총'),
                base_row('20261120-130000', memo='사자왕의 성 · 낮은 성벽2')]
        self.write_memos({row['session_id']: row['memo'] for row in rows})
        controller = SimpleNamespace(window=None, session=SimpleNamespace(character_name=None))
        class FakeMenu:
            def __init__(self, parent=None): self.actions = []
            def addAction(self, text): self.actions.append(text); return text
            def addSeparator(self): pass
            def exec(self, *args): return self.actions[0]

        with mock.patch.object(tracker, 'BASE', self.base), \
                mock.patch('PySide6.QtWidgets.QMenu', FakeMenu), \
                mock.patch.object(record_history, 'collect', return_value=rows):
            dialog = record_history.build_dialog(controller)
            from PySide6.QtCore import QItemSelectionModel
            from PySide6.QtWidgets import QTableWidget
            spot_table = next(t for t in dialog.findChildren(QTableWidget)
                              if t.horizontalHeaderItem(1) and t.horizontalHeaderItem(1).text() == '사냥터')
            names = [spot_table.item(i, 1).text() for i in range(spot_table.rowCount())]
            self.assertEqual(len(names), 3)
            flags = QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows
            for i, name in enumerate(names):
                if '장경각' in name:
                    spot_table.selectionModel().select(spot_table.model().index(i, 0), flags)
            self.assertEqual(len(spot_table.selectionModel().selectedRows()), 2)
            asked = {}

            def get_item(parent, title, label, options, current, editable):
                asked['options'] = options
                return options[0], True
            with mock.patch.object(QInputDialog, 'getItem', side_effect=get_item):
                spot_table.customContextMenuRequested.emit(QPoint(-5, -5))
            self.assertEqual(asked['options'][0], '소림사 · 장경각3~4층')
            memos = record_history.load_memos(self.base)
            self.assertEqual(set(memos.values()), {'소림사 · 장경각3~4층', '사자왕의 성 · 낮은 성벽2'})
            self.assertEqual(spot_table.rowCount(), 2)
            dialog.deleteLater()


class BannerTests(unittest.TestCase):
    def test_change_prompt_stays_hidden_without_resize(self):
        import controller_jev
        import segments
        prompt = mock.Mock()
        prompt.isHidden.return_value = True
        fake = SimpleNamespace(session=SimpleNamespace(session_id='s', minute_snapshots=[1, 2, 3]),
                               running=True, change_prompt=prompt)
        change = {'minute': 2, 'before': 100.0, 'after': 300.0}
        with mock.patch.object(segments, 'load_tags', return_value={}), \
                mock.patch.object(segments, 'find_changes', return_value=[change]), \
                mock.patch('display_panel.resize') as resize:
            controller_jev.JevMixin.check_efficiency_change(fake)
        self.assertIs(fake.pending_change, change)
        prompt.setText.assert_called_once_with(fake.change_prompt_text)
        prompt.setVisible.assert_called_with(False)
        self.assertNotIn(mock.call(True), prompt.setVisible.call_args_list)
        resize.assert_not_called()


if __name__ == '__main__':
    unittest.main()
