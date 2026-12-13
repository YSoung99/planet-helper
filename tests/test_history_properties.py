"""Generated map, inventory, ranking and backup histories. No access to user records."""
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from hypothesis import given, settings, strategies as st

import cloud_sync
import map_segments
import meso
import potions
import record_history as history
import records_backup as backup
import tracker

amount = st.integers(1, 1_000_000)


class History(unittest.TestCase):
    @given(st.lists(st.tuples(st.sampled_from(['A', 'B', 'C', None]), amount, amount), min_size=1, max_size=40))
    def test_map_partition_conserves_time_gain_and_meso_after_reopening(self, observations):
        maps = map_segments.MapSegments()
        maps.seed('A')
        t = exp = 0
        for name, dt, gain in observations:
            t += dt
            exp += gain
            maps.observe(name, t/1000, exp, -exp)
        saved = maps.as_summary(t/1000, exp, -exp)
        self.assertEqual(sum(p['exp'] for p in saved), exp)
        self.assertEqual(sum(p['meso'] for p in saved), -exp)
        self.assertAlmostEqual(sum(p['active'] for p in saved), round(t/1000, 1))
        self.assertEqual(map_segments.MapSegments.from_summary(saved).segments(t/1000, exp, -exp), saved)

    @given(st.lists(st.tuples(amount, amount), min_size=1, max_size=20), amount, amount)
    def test_ranked_parts_count_a_revisited_map_once(self, parts, gained, seconds):
        segments = [dict(map=str(i%2), active=t, exp=g) for i, (t, g) in enumerate(parts)]
        row = dict(session_id='id', memo='renamed', rate_seconds=seconds, rate_gain=gained,
                   per_minute=60*gained/seconds, blocked=False, map_segments=segments)
        ranked = history.by_memo_detailed([row])
        self.assertEqual(len(ranked), min(2, len(parts)))
        self.assertTrue(all(e[3] == 1 for e in ranked))
        self.assertAlmostEqual(sum(e[2] for e in ranked), seconds)
        self.assertAlmostEqual(sum(e[1]*e[2]/60 for e in ranked), gained)
        self.assertEqual(len(history.spot_samples([row], 'renamed')), 1)

    @given(st.lists(st.sampled_from(['A B', 'a·b', 'ab']), min_size=1))
    def test_most_frequent_spelling_breaks_ties_by_newest(self, memos):
        self.assertEqual(history.spot_spellings(memos), {'ab': max(memos, key=memos.count)})

    @given(amount, st.booleans(), st.booleans())
    def test_suspect_jump_quarantine_and_inheritance(self, exp, jump, ack):
        now = datetime(2026, 1, 1)
        rows = [dict(started=now, session_id=str(i), character_name='A' if i == 0 else None,
                     start_level=170, end_level=170, level=170, start_exp_raw=exp, end_exp_raw=exp,
                     memo='A', gained=exp, rate_gain=exp, rate_seconds=60, per_minute=exp,
                     active=60, suspect_jump=jump and i==1, blocked=jump and i==1, blocked_ack=ack)
                for i in range(3)]
        history.inherit_characters(rows)
        self.assertEqual(rows[2]['character_name'], None if jump else 'A')
        count = 2 if jump and not ack else 3
        self.assertEqual(history.period_summary(rows, now)['gained'], count*exp)
        self.assertEqual(history.level_ranking(rows)[0][3], count)

    @given(st.lists(amount, min_size=2, max_size=30), st.sets(st.integers(0, 28)))
    def test_trade_exclusion_snapshot_and_reload(self, amounts, marked):
        m = meso.SessionMeso()
        for i, value in enumerate(amounts):
            m.observe(value, threshold=1, active_seconds=i*10)
        m.complete = True
        changes = [b-a for a, b in zip(amounts, amounts[1:]) if abs(b-a) > 1]
        for i in marked.intersection(range(len(changes))):
            m.toggle_trade(i)
        expected = amounts[-1]-amounts[0]-sum(v for i, v in enumerate(changes) if i in marked)
        snap = m.snapshot()
        m.observe(0)
        m.restore(snap)
        self.assertEqual(m.hunted(), expected)
        self.assertEqual(meso.SessionMeso(m.as_dict()).hunted(), expected)

    @given(amount, st.integers(1, 100), st.integers(1, 50))
    def test_same_opening_and_changed_window_cannot_confirm_meso(self, balance, wid, t):
        m = meso.SessionMeso()
        source = (1, '', wid)
        m.sample(balance, source, 0, 1, 0, 10, active_seconds=0)
        m.sample(balance, (1, 'A', wid), t, 1, 0, 10, active_seconds=0)
        self.assertEqual(m.readings, 1)
        self.assertIsNone(m.measured_seconds(500))
        self.assertFalse(m.sample(balance+1, (1, 'A', wid+1), t+1, 2, 0, 10))
        self.assertFalse(m.end_ready(source))

    @given(st.integers(100, 990), st.integers(0, 9), amount, st.integers(1, 29))
    def test_digit_drop_rollback_preserves_real_usage_and_cost(self, before, used, cost, delay):
        p = potions.SessionPotions()
        for t, n in enumerate([before+used, before, 50, 20]):
            p.observe('HP', n, cost, stamp=t)
        p.rename('HP', 'red')
        p.observe('red', before-1, cost, stamp=2+delay)
        self.assertEqual((p.total_used(), p.total_cost()), (used+1, (used+1)*cost))
        self.assertFalse(p.has_restock_near(2+delay))
        self.assertEqual(potions.SessionPotions(p.as_dict()).as_dict(), p.as_dict())

    @given(st.integers(100, 999), st.integers(1, 90), st.sampled_from((-50, 50, 499, -99)))
    def test_repeated_frozen_potion_errors_do_not_change_usage(self, count, n, jump):
        slot = potions.LiveSlot()
        ledger = potions.SessionPotions()
        for i, raw in enumerate([count]*2 + [count+jump]*n + [count-1]*2):
            value = slot.observe(raw, 2*i)
            if value is not None:
                ledger.observe_live('HP', value, 620, 2*i, 2*i, auto=False,
                                    baseline=slot.baseline, rebase=slot.rebase)
        self.assertEqual((ledger.total_used(), ledger.total_cost()), (1, 620))
        self.assertEqual(ledger.items['HP']['restocks'], 0)

    @given(st.integers(0, 6000), st.integers(1, 4))
    def test_forecast_uses_only_observed_slot_time(self, offset, units):
        ledger = potions.SessionPotions()
        for t in range(0, 421, 10):
            count = 500 - min(t, 120)//10 - max(t-120, 0)//10 * units
            ledger.observe_live('HP', count, 0, t, offset+t, auto=False)
            if t < 120:
                self.assertEqual(ledger.minutes_left(offset+t), {})
        self.assertAlmostEqual(ledger.minutes_left(offset+420)['HP'], count/(6*units))
        ledger.refresh_freshness(440, True)
        self.assertEqual(ledger.minutes_left(offset+440), {})

    @given(st.integers(100, 999), st.integers(0, 49))
    def test_potion_large_drop_needs_three_observations(self, before, after):
        c = potions.SlotConfirmation()
        self.assertEqual([c.observe(n, i+1) for i, n in enumerate([before]*2+[after]*3)],
                         [None, before, None, None, after])

    @settings(max_examples=30, deadline=None)
    @given(st.booleans(), st.booleans(), amount)
    def test_backup_upgrade_is_idempotent_and_respects_active_and_ended(self, active, ended, value):
        sid = '20261001-120000-001'
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = b'header\n1\n'
            new = old + f'{value}\n'.encode()
            for name, data in [('local', old), ('remote', new)]:
                folder = root/name/'records'
                folder.mkdir(parents=True)
                (folder/f'{sid}.csv').write_bytes(data)
                (folder/f'{sid}.json').write_text(json.dumps(dict(ended=ended, character_name=name)))
            path = root/'backup.zip'
            excluded = lambda: {sid} if active else set()
            self.assertEqual(backup.export_zip(path, root/'remote', exclude_sessions=excluded), int(not active))
            backup.export_zip(path, root/'remote')
            for repeat in (False, True):
                added, _, _ = backup.import_zip(path, root/'local', exclude_sessions=excluded)
                self.assertEqual(added, int(not (active or ended or repeat)))
            local = root/'local'/'records'
            self.assertEqual((local/f'{sid}.csv').read_bytes(), old if active or ended else new)
            self.assertEqual(json.loads((local/f'{sid}.json').read_text())['character_name'], 'local')

    @settings(max_examples=25, deadline=None)
    @given(amount, amount)
    def test_failed_atomic_write_keeps_previous_json(self, old, new):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'settings.json'
            backup.atomic_write_json(path, old)
            with patch.object(Path, 'replace', side_effect=OSError), self.assertRaises(OSError):
                backup.atomic_write_json(path, new)
            self.assertEqual(list(Path(tmp).iterdir()), [path])
            self.assertEqual(json.loads(path.read_text()), old)

    @given(st.text(alphabet='abc한글012', min_size=1), st.sampled_from(['..', '\r', '\n', '\x00']))
    def test_invalid_remote_never_survives_settings(self, name, bad):
        self.assertFalse(cloud_sync.valid_remote('disk:'+name+bad+name))

    @settings(max_examples=25, deadline=None)
    @given(st.integers(10, 175), st.booleans(), st.booleans())
    def test_crash_after_level_up_preserves_metadata(self, level, new_row, drift):
        s = tracker.Session(level)
        s.accept((0, 0), 0, baseline_verified=True)
        s.character_name = '이름'
        s.potions.observe('HP', 17, 1)
        s.level_up(level+1)
        if new_row:
            s.accept((0, 0), 1)
            s.accept((0, 0), 2)
        with tempfile.TemporaryDirectory() as tmp, patch.object(tracker, 'BASE', Path(tmp)):
            writer = tracker.App.__new__(tracker.App)
            writer.session = s
            with patch.object(tracker.time, 'monotonic', return_value=2):
                writer.save_observation()
            path = Path(tmp)/'records'/(s.session_id+'.json')
            if drift:
                data = json.loads(path.read_text())
                data['samples'] += 1
                path.write_text(json.dumps(data))
            loaded = tracker.load_saved_session(path.with_suffix('.csv'), s.level, 99)
        self.assertEqual((loaded.first, loaded.last, loaded.gained), (s.first, s.last, s.gained))
        self.assertEqual(loaded.character_name, s.character_name)
        self.assertEqual(loaded.potions.as_dict(), s.potions.as_dict())

    @given(amount, st.booleans())
    def test_summary_cache_does_not_share_mutable_fields(self, gain, warm):
        row = dict(map_segments=[dict(exp=gain)], potions=dict(items=[dict(used=gain)]),
                   changes=[dict(minute=gain)], exp_buff_intervals={'exp': [[0, gain]]})
        cache = history._encode_cached_row(row)
        editable = history._decode_cached_row(cache) if warm else row
        editable['map_segments'][0]['exp'] = 0
        editable['potions']['items'][0]['used'] = 0
        editable['changes'][0]['minute'] = 0
        editable['exp_buff_intervals']['exp'][0][1] = 0
        actual = history._decode_cached_row(cache)
        self.assertEqual((actual['map_segments'][0]['exp'], actual['potions']['items'][0]['used'],
                          actual['changes'][0]['minute'], actual['exp_buff_intervals']['exp'][0][1]),
                         (gain,)*4)
