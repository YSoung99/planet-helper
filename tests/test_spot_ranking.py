import os
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QPushButton, QTableWidget

import record_history


def row(sid, memo, per_minute, seconds, meso=None, meso_seconds=None, **extra):
    base = dict(session_id=sid, started=datetime(2026, 11, 20, 20, 0), level=170, active=seconds, idle=0,
                character_name='본캐', gained=int(per_minute*seconds/60), per_minute=per_minute,
                rate_gain=int(per_minute*seconds/60), rate_seconds=seconds, blocked=False, memo=memo,
                meso=meso, meso_seconds=meso_seconds, exp_buff_intervals={}, level_ups=0, detected_character='본캐', changes=[], stalls={})
    base.update(extra)
    return base


class SpotAggregationTests(unittest.TestCase):
    def test_time_weighted_average_and_best_session(self):
        rows = [row('1', 'A', 6000, 3600, meso=1_000_000), row('2', 'A', 3000, 1200, meso=100_000)]
        (name, rate, active, count, meso_hour, meso_count, best), = record_history.by_memo_detailed(rows)
        # (6000*60 + 3000*20) EXP over 80 minutes, not the plain mean of 6000 and 3000
        self.assertEqual((name, count, meso_count, best), ('A', 2, 2, 6000))
        self.assertAlmostEqual(rate, (6000*60 + 3000*20)/80)
        self.assertEqual(active, 4800)
        self.assertAlmostEqual(meso_hour, 1_100_000*3600/4800)

    def test_sorted_by_exp_and_spacing_variants_merge(self):
        rows = [row('1', '사자왕의성 · 낮은 성벽2', 4000, 600), row('2', '사자왕의 성 · 낮은 성벽2', 4000, 600),
                row('3', 'B', 9000, 600)]
        ranked = record_history.by_memo_detailed(rows)
        self.assertEqual([entry[0] for entry in ranked][0], 'B')
        self.assertEqual(ranked[1][3], 2)

    def test_records_without_memo_form_unknown_group_not_ranked(self):
        rows = [row('1', 'A', 5000, 600), row('2', '', 8000, 600), row('3', '', 2000, 1800)]
        self.assertEqual([entry[0] for entry in record_history.by_memo_detailed(rows)], ['A'])
        unknown = record_history.unknown_spot(rows)
        self.assertEqual(unknown[0], record_history.UNKNOWN_SPOT)
        self.assertEqual(unknown[3], 2)
        self.assertEqual(unknown[6], 8000)
        self.assertAlmostEqual(unknown[1], (8000*10 + 2000*30)/40)

    def test_empty_and_all_unknown(self):
        self.assertEqual(record_history.by_memo_detailed([]), [])
        self.assertIsNone(record_history.unknown_spot([]))
        self.assertIsNone(record_history.unknown_spot([row('1', 'A', 5000, 600)]))

    def test_blocked_rows_are_left_out(self):
        rows = [row('1', 'A', 5000, 600), row('2', 'A', 99999, 600, blocked=True)]
        self.assertEqual(record_history.by_memo_detailed(rows)[0][6], 5000)

    def test_old_record_without_meso_keys_still_aggregates(self):
        old = row('1', 'A', 5000, 600)
        old.pop('meso'); old.pop('meso_seconds')
        entry, = record_history.by_memo_detailed([old])
        self.assertIsNone(entry[4])
        self.assertEqual(entry[5], 0)


class SpotRankingViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def build(self, rows):
        with patch.object(record_history, 'collect', lambda base=None: [dict(r) for r in rows]):
            dialog = record_history.build_dialog(SimpleNamespace(window=None, session=SimpleNamespace(character_name=None)))
        self.addCleanup(dialog.close)
        tables = [t for t in dialog.findChildren(QTableWidget) if t.columnCount() == 7]
        return dialog, tables[0]

    def test_view_builds_with_unknown_group_last_and_unmergeable(self):
        rows = [row('1', 'A', 5000, 600, meso=300_000), row('2', 'B', 7000, 600), row('3', '', 9000, 600)]
        dialog, table = self.build(rows)
        self.assertEqual([table.item(i, 1).text() for i in range(table.rowCount())],
                         ['B', 'A', record_history.UNKNOWN_SPOT])
        self.assertEqual(table.item(2, 6).text(), '9,000')
        self.assertEqual(table.item(2, 0).text(), '')
        self.assertTrue(table.item(2, 1).data(Qt.ItemDataRole.UserRole+1))
        self.assertFalse(table.item(0, 1).data(Qt.ItemDataRole.UserRole+1))

    def test_meso_sort_keeps_unknown_last(self):
        rows = [row('1', 'A', 9000, 600, meso=100_000), row('2', 'B', 1000, 600, meso=900_000),
                row('3', '', 5000, 600, meso=5_000_000)]
        dialog, table = self.build(rows)
        next(b for b in dialog.findChildren(QPushButton) if b.text() == '시간당 메소순').click()
        self.assertEqual([table.item(i, 1).text() for i in range(table.rowCount())],
                         ['B', 'A', record_history.UNKNOWN_SPOT])

    def test_empty_state_builds(self):
        dialog, table = self.build([])
        self.assertEqual(table.rowCount(), 0)

    def test_old_format_records_only_show_unknown(self):
        dialog, table = self.build([row('1', '', 5000, 600)])
        self.assertEqual(table.rowCount(), 1)
        self.assertEqual(table.item(0, 1).text(), record_history.UNKNOWN_SPOT)


if __name__ == '__main__':
    unittest.main()
