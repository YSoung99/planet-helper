"""Regression tests for log-audit and codebase-audit fixes (v1.4.43 follow-up)."""
import hashlib
import json
import os
import queue
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import numpy as np
from PIL import Image, ImageDraw
from PySide6.QtWidgets import QApplication

import auto_hud
import cloud_sync
import exp_buffs
import jev
import jev_assist
import meso
import potions
import record_history
import records_backup
import segments
import tracker
import window_capture
from mac_app import Controller


def _make_hud(ui_kind='new', left=0.40, width=0.14, level=162):
    roi = dict(left=left, top=0.95, width=width, height=0.035, reference_aspect=1.6)
    level_roi = dict(left=0.035, top=0.95, width=0.04, height=0.03, reference_aspect=1.6)
    return auto_hud.Hud(level, (151178813, 54.12), roi, level_roi, 100, (1600, 1000), ui_kind=ui_kind)


class AutoHudFixesTests(unittest.TestCase):
    def test_find_exp_asymmetric_padding_and_zero_pad_skip(self):
        image = Image.new('RGB', (1600, 1000), (20, 20, 20))
        level = 162
        expected = (151178813, 54.12)
        level_roi = {'left': 0.03, 'top': 0.96, 'width': 0.05, 'height': 0.03, 'reference_aspect': 1.6}

        # 1. 'new' UI expands wider on the left than on the right, bounded by cw.
        # _find_exp crops from start = floor(1000 * 0.85) = 850, so detector y=110..135 -> full y=960..985.
        locator = auto_hud.HudLocator(Mock())
        locator.read_level = Mock(return_value=(level, level_roi, 'new'))
        locator.detector = lambda arr: SimpleNamespace(
            boxes=[np.array([[700, 110], [900, 110], [900, 135], [700, 135]], dtype=float)]
        )
        seen_crops = []

        class FakeReader:
            def __init__(self, engine):
                pass

            def read(self, crop, now, force=False, level=None):
                seen_crops.append(crop.size)
                return expected, 0.99, '151178813[54.12%]', False

        with patch.object(tracker, 'LineReader', FakeReader):
            found = locator.locate(image)
        self.assertEqual(len(seen_crops), 2)
        box = window_capture.pixel_rect(found.exp_roi, 1600, 1000)
        # Raw box was (694, 957, 906, 988) -> w=212, h=31. Left pad > right pad!
        self.assertGreater(694 - box[0], (box[0] + box[2]) - 906)
        self.assertGreaterEqual(auto_hud.overlap(
            auto_hud.normalized((694, 957, 906, 988), (1600, 1000)), found.exp_roi), 0.80)

        # 2. 'classic' UI widens on the right without expanding left pad beyond base_pad;
        # and (0, 0) fallback skips redundant OCR when wider pads fail.
        locator_c = auto_hud.HudLocator(Mock())
        locator_c.read_level = Mock(return_value=(level, level_roi, 'classic'))
        locator_c.detector = lambda arr: SimpleNamespace(
            boxes=[np.array([[700, 110], [900, 110], [900, 135], [700, 135]], dtype=float)]
        )
        calls = []

        class FallbackReader:
            def __init__(self, engine):
                pass

            def read(self, crop, now, force=False, level=None):
                calls.append(crop.size)
                if len(calls) == 1:
                    return expected, 0.99, '151178813[54.12%]', False
                return None, 0.0, '', False

        with patch.object(tracker, 'LineReader', FallbackReader):
            found_c = locator_c.locate(image)
        # 1 initial read + 3 non-zero pads ((8, 25), (8, 8), (3, 3)); (0, 0) is NOT re-read!
        self.assertEqual(len(calls), 4)
        self.assertEqual(window_capture.pixel_rect(found_c.exp_roi, 1600, 1000), (694, 957, 212, 31))

    def test_periodic_recheck_deferred_during_confirmation_without_weakening_level_guard(self):
        image = Image.new('RGB', (1600, 1000))
        image.info['window_id'] = 100
        client = Mock()

        def snap(roi=None, include_full=False):
            if roi is None:
                return image
            x, y, w, h = window_capture.pixel_rect(roi, *image.size)
            cropped = image.crop((x, y, x + w, y + h))
            cropped.info['window_id'] = 100
            if include_full:
                cropped.info['full_game_image'] = image
            return cropped

        client.snapshot.side_effect = snap
        locator = Mock()
        locator.locate.side_effect = [_make_hud(left=0.40), _make_hud(left=0.40), _make_hud(left=0.40),
                                      _make_hud(left=0.405), _make_hud(left=0.405)]
        now = [1.0]
        cap = auto_hud.AutomaticCapture(client, locator, lambda: now[0])
        for t in (1.0, 2.0, 3.0):
            now[0] = t
            try:
                cap.read(1, 162, False, False)
            except auto_hud.HudNotFound:
                pass
        self.assertEqual(locator.locate.call_count, 3)

        # Keep verified_at fresh through normal tracking scans up to t=31.0 (next_check=33.0).
        for t in (10.0, 17.0, 24.0, 31.0):
            now[0] = t
            self.assertEqual(cap.read(1, 162, True, False).info['hud_capture'], 'tracking')

        # Cross 30s periodic recheck (34.0 >= 33.0, while 34.0 - 31.0 <= 8) while confirming:
        # must NOT rediscover or reset next_check.
        now[0] = 34.0
        img_deferred = cap.read(1, 162, True, False, allow_periodic_recheck=False)
        self.assertEqual(img_deferred.info['hud_capture'], 'tracking')
        self.assertEqual(locator.locate.call_count, 3)

        # Next cycle's non-confirming frame immediately picks up the deferred periodic recheck.
        now[0] = 35.0
        img_rechecked = cap.read(1, 162, True, False, allow_periodic_recheck=True)
        self.assertEqual(img_rechecked.info['hud_capture'], 'discovery')
        self.assertEqual(locator.locate.call_count, 4)

        # Level pixel change still triggers _rediscover even when allow_periodic_recheck=False!
        image.putpixel((80, 960), (255, 255, 255))
        now[0] = 36.0
        img_lvl = cap.read(1, 162, True, True, allow_periodic_recheck=False)
        self.assertEqual(img_lvl.info['hud_capture'], 'recheck')
        self.assertEqual(locator.locate.call_count, 5)

    def test_worker_passes_confirming_flag_and_scopes_scan_seconds_to_generation(self):
        app = tracker.App.__new__(tracker.App)
        app.running = True
        app.generation = 1
        app.stop = threading.Event()
        app.region = {}
        app.session = tracker.Session(level=162)
        app.events = queue.Queue()
        app.target_seconds = 0.01
        app.scan_seconds = 0
        app.engine = Mock()
        app.status = SimpleNamespace(set=lambda *_: None, get=lambda: '')
        app.capture_clients = threading.local()

        frame_a = Image.new('RGB', (120, 24), (250, 250, 250))
        frame_a.putpixel((0, 0), (10, 10, 10))
        frame_a.info.update(window_id=1, window_region={'left': 0.4}, detected_level=162,
                            ui_kind='new', capture_backend='test', auto_confirmed=True)
        capture_calls = []

        def custom_capture(region, **kwargs):
            capture_calls.append((app.generation, kwargs.get('confirming', False)))
            if len(capture_calls) == 1:
                return frame_a.copy()
            if len(capture_calls) == 4:
                # Start a new generation after 1st full cycle finishes.
                app.generation = 2
            if len(capture_calls) >= 6:
                app.stop.set()
            return frame_a.copy()

        app.capture_frame = custom_capture

        class FakeReader:
            def __init__(self, engine):
                self.native = None
                self.arbiter = None
                self.last_readings = ['73803442[26.42%]']

            def read(self, img, observed, force=False, level=None):
                return (73_803_442, 26.42), 0.99, '73803442[26.42%]', False

        with patch('tracker.LineReader', FakeReader), \
                patch('tracker.register_shared_engine'), \
                patch('temporal_ocr.usable_image', return_value=True):
            app._worker_run()

        # Frame 1 had confirming=False, follow-ups had confirming=True.
        self.assertTrue(any(not c for _, c in capture_calls))
        self.assertTrue(any(c for _, c in capture_calls))
        # Last event came from generation 2 Frame 1; scan_seconds must be reset to 0 across generations.
        self.assertEqual(app.scan_seconds, 0)


class TrackerCoreFixesTests(unittest.TestCase):
    def test_save_audit_throttles_jittering_refresh_and_repeated_rejections(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(tracker, 'BASE', Path(tmp)):
            app = tracker.App.__new__(tracker.App)
            app.session = tracker.Session(level=162)
            app.scan_seconds = 1.0
            app.target_seconds = 1.0
            status_text = ['측정 중 · 숫자/퍼센트 검증 · 갱신 1.0초']
            app.status = SimpleNamespace(get=lambda: status_text[0])

            t = [100.0]
            with patch.object(tracker.time, 'monotonic', side_effect=lambda: t[0]):
                app.save_audit(100.0, (100, 1.0), '100[1.0%]', 0.99, True, {})
                t[0] = 101.0
                status_text[0] = '측정 중 · 숫자/퍼센트 검증 · 갱신 1.3초'
                app.save_audit(101.0, (100, 1.0), '100[1.0%]', 0.99, True, {})
                t[0] = 102.0
                status_text[0] = '레벨 표시 확인 중 · 자동 재시도 중'
                app.save_audit(102.0, None, '', 0.0, False, {})
                t[0] = 103.0
                app.save_audit(103.0, None, '', 0.0, False, {})
                t[0] = 103.5
                status_text[0] = '추가 캡처 불일치 · 기존 값 유지'
                app.save_audit(103.5, None, 'bad', 0.9, False, {'temporal': {'reason': 'insufficient'}})

            audit_path = Path(tmp) / 'records' / f'{app.session.session_id}-audit.jsonl'
            rows = [json.loads(line) for line in audit_path.read_text(encoding='utf-8').splitlines()]
            # 1 accepted (2nd throttled despite '갱신 1.3초' jitter), 1 rejected ('레벨 표시', 2nd throttled),
            # 1 distinct rejected ('추가 캡처 불일치').
            self.assertEqual(len(rows), 3)

    def test_finish_measurement_rolls_back_ended_on_save_summary_oserror(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(tracker, 'BASE', Path(tmp)):
            s = tracker.Session(level=162)
            s.accept((73_803_442, 26.42), 1.0, corroborated=True, baseline_verified=True)
            s.accept((73_803_442, 26.42), 2.0, corroborated=True, baseline_verified=True)
            s.accept((73_967_420, 26.48), 3.0, corroborated=True, baseline_verified=True)
            app = tracker.App.__new__(tracker.App)
            app.session = s
            app.running = True
            app.generation = 1
            app.save_warning = ''
            app.status = SimpleNamespace(set=lambda *_: None)

            app.save_observation()  # persists CSV rows so ledger_dirty == False
            with patch.object(app, 'save_summary', side_effect=OSError('disk full')), \
                    patch.object(tracker, 'log_error'):
                self.assertFalse(app.finish_measurement('사용자 정지'))
            self.assertIsNone(s.ended)
            self.assertEqual(s.stop_reason, '')

            # Retry now succeeds and writes ended=True to JSON!
            self.assertTrue(app.finish_measurement('사용자 정지'))
            saved = json.loads((Path(tmp) / 'records' / f'{s.session_id}.json').read_text(encoding='utf-8'))
            self.assertTrue(saved['ended'])
            self.assertEqual(saved['stop_reason'], '사용자 정지')

    def test_linereader_digitless_early_exit_and_two_tier_ocr_fallback_wrap(self):
        fast_calls = []
        med_calls = []

        def fake_fast(arr):
            fast_calls.append(1)
            return SimpleNamespace(txts=('ABCD',), scores=(0.95,))

        def fake_med(arr):
            med_calls.append(1)
            return SimpleNamespace(txts=('EFGH',), scores=(0.95,))

        engine = tracker.TwoTierOcr(fake_med, fake_fast)
        reader = tracker.LineReader(engine)
        img = Image.new('RGB', (120, 24), (40, 40, 40))
        val, _, _, _ = reader.read(img, 1.0, level=162)
        self.assertIsNone(val)
        # 2 or 3 fast calls + exactly 1 medium RGB call (2 extra medium calls skipped!)
        self.assertEqual(len(med_calls), 1)

        # Bare medium fallback is wrapped in TwoTierOcr(medium, None) so medium_lock is present.
        fake_medium_inst = Mock()
        with patch('rapidocr.RapidOCR', side_effect=[fake_medium_inst, RuntimeError('no fast')]), \
                patch.object(tracker, 'log_error'):
            wrapped = tracker.create_ocr_engine(prefer_native=False)
        self.assertIsInstance(wrapped, tracker.TwoTierOcr)
        self.assertIs(wrapped.medium, fake_medium_inst)
        self.assertIsNone(wrapped.fast)


class CloudSyncFixesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_push_pull_validate_remote_and_describe_push_state(self):
        with self.assertRaises(ValueError):
            cloud_sync.push('gdrive:../escape')
        with self.assertRaises(ValueError):
            cloud_sync.pull('gdrive:../escape')
        msg = cloud_sync.describe({'time': 1795928559.9, 'ok': True, 'kind': 'push', 'uploaded': 'x.zip'})
        self.assertIn('백업 올림', msg)

    def test_push_only_clears_failure_and_coalesces_concurrent_upload(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(tracker, 'BASE', Path(tmp)):
            c = Controller(self.app, start_worker=False, restore=False)
            c.timer.stop()
            try:
                c.cloud_remote = 'gdrive:planet-helper'
                cloud_sync.save_state({'time': 1.0, 'ok': False, 'error': 'offline'})
                entered = threading.Event()
                release = threading.Event()
                pushes = []

                def fake_sync(remote, exclude_sessions=None):
                    entered.set()
                    release.wait(2.0)
                    return {'time': 2.0, 'ok': True, 'files': 0, 'added': 0, 'names': 0}

                def fake_push(remote, exclude_sessions=None):
                    pushes.append(callable(exclude_sessions))
                    return 'records-test.zip'

                with patch('cloud_sync.sync', side_effect=fake_sync), \
                        patch('cloud_sync.push', side_effect=fake_push):
                    t = threading.Thread(target=c.cloud_work, args=(False, False))
                    t.start()
                    self.assertTrue(entered.wait(2.0))
                    # Concurrent push_only while sync is running must be queued, not dropped!
                    c.cloud_work(True, False)
                    release.set()
                    t.join(2.0)
                self.assertEqual(pushes, [True])
                state = cloud_sync.load_state()
                self.assertTrue(state['ok'])
                self.assertEqual(state['kind'], 'push')
                self.assertIn('백업 올림', cloud_sync.describe(state))
            finally:
                c.key_repeat.shutdown(); c.start_captures.close(); c._shutdown_probes()
                c.window.hide(); c.window.deleteLater(); self.app.processEvents()

    def test_lazy_exclude_sessions_callable_in_export_zip(self):
        from test_records_features import write_record
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            write_record(base, gain=1000)
            sid2 = write_record(base, gain=2000)
            out = base / 'out.zip'
            self.assertEqual(records_backup.export_zip(out, base, exclude_sessions=lambda: {sid2}), 1)


class PotionFixesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_reader_negative_cache_with_arbiter_off_and_pending_gate(self):
        tile = Image.new('RGB', (48, 48), (30, 30, 30))
        with tempfile.TemporaryDirectory() as tmp:
            icon = potions.save_icon(tile, base=tmp)
            slot = {'name': '물약', 'unit_cost': 100, 'icon': icon, 'reference_height': 600}
            frame = Image.new('RGB', (1000, 600), (25, 35, 45))
            frame.paste(tile, (800, 480))
            box = (800, 480, 48, 48)
            box_digest = hashlib.blake2b(tile.tobytes(), digest_size=16).digest()

            # 1. JEV OFF + arbiter passed -> negative cache works (OCR called once, not on repeat!)
            arb_off = jev.Arbiter(lambda: False, cooldown=0, runner=lambda w: w())
            calls = []
            reader = potions.Reader(
                ocr_fn=lambda img: calls.append(1) or [],
                arbiter=arb_off,
                base=tmp,
            )
            reader._last_boxes[('icon', icon)] = (frame.size, box, box_digest)
            self.assertEqual(reader.read_slots(frame, [slot]), [('물약', None)])
            self.assertEqual(reader.read_slots(frame, [slot]), [('물약', None)])
            self.assertEqual(len(calls), 2)  # 1 white + 1 grey on first scan, 0 on second!

            # 2. JEV OFF + white/grey disagreement -> does NOT call JEV, keeps the plausible 251 -> 250 reading and caches it.
            responses = iter([[('25', 0.92)], [('250', 0.94)]])
            reader2 = potions.Reader(
                ocr_fn=lambda img: next(responses),
                arbiter=arb_off,
                base=tmp,
            )
            reader2._last_values[('icon', icon)] = 251
            reader2._last_boxes[('icon', icon)] = (frame.size, box, box_digest)
            with patch('potions._judge_potion') as judge:
                for _ in range(2):
                    self.assertEqual(reader2.read_slots(frame, [slot]), [('물약', 250)])
            judge.assert_not_called()

            # 3. JEV ON + pending tie-break -> does NOT negative-cache until JEV answers, then caches!
            arb_on = jev.Arbiter(lambda: True, cooldown=0, runner=lambda w: w())
            pending_calls = []

            def tie_break_ocr(img):
                pending_calls.append(1)
                return [('25', 0.92)] if len(pending_calls) % 2 == 1 else [('250', 0.94)]

            reader3 = potions.Reader(ocr_fn=tie_break_ocr, arbiter=arb_on, base=tmp)
            reader3._last_values[('icon', icon)] = 251
            reader3._last_boxes[('icon', icon)] = (frame.size, box, box_digest)
            with patch('jev.pick_reading', return_value=1):
                # First call submits tie-break (pending=True) -> not cached, returns None
                self.assertEqual(reader3.read_slots(frame, [slot]), [('물약', None)])
                # Second call gets cached JEV pick (250) and caches result
                self.assertEqual(reader3.read_slots(frame, [slot]), [('물약', 250)])
                # Third call hits _cache without calling OCR again
                self.assertEqual(reader3.read_slots(frame, [slot]), [('물약', 250)])
            self.assertEqual(len(pending_calls), 4)

    def test_find_icon_rgb_fallback_for_color_distinct_bottles(self):
        # Place 6 identical-silhouette bottles differing ONLY by color inside QUICKSLOT_SEARCH (0.68..1.0, 0.72..1.0).
        frame = Image.new('RGB', (1000, 600), (30, 30, 30))

        def draw_bottle(color):
            im = Image.new('RGB', (36, 36), (30, 30, 30))
            d = ImageDraw.Draw(im)
            d.rectangle((10, 8, 26, 28), fill=color)
            return im

        for idx, col in enumerate([(40, 180, 40), (40, 60, 210), (190, 190, 40),
                                   (180, 40, 180), (40, 190, 190), (220, 40, 40)]):
            frame.paste(draw_bottle(col), (690 + idx * 48, 460))
        target = draw_bottle((220, 40, 40))
        match = potions.find_icon(frame, target, threshold=0.90)
        self.assertIsNotNone(match)
        self.assertEqual(match[:2], (690 + 5 * 48, 460))

    def test_apply_potion_slot_skips_jev_when_in_backoff(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(tracker, 'BASE', Path(tmp)):
            c = Controller(self.app, start_worker=False, restore=False)
            c.timer.stop()
            try:
                c.jev_enabled = True
                c.jev_arbiter = jev.Arbiter(lambda: True, cooldown=10.0, clock=lambda: 50.0)
                c.jev_arbiter.last_wait = 60.0
                c.jev_arbiter.next_at = 100.0
                roi = {'left': 0.85, 'top': 0.85, 'width': 0.05, 'height': 0.05, 'reference_aspect': 16 / 9}
                shot = Image.new('RGB', (1000, 600), (30, 40, 50))
                with patch('jev_assist.ask_potion_preset') as ask, \
                        patch('PySide6.QtWidgets.QInputDialog.getText', return_value=('포션', True)), \
                        patch('PySide6.QtWidgets.QInputDialog.getInt', return_value=(0, True)):
                    c.apply_potion_slot(roi, selection_image=shot)
                ask.assert_not_called()
            finally:
                c.key_repeat.shutdown(); c.start_captures.close(); c._shutdown_probes()
                c.window.hide(); c.window.deleteLater(); self.app.processEvents()


class JevProbesDialogsFixesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _make(self):
        c = Controller(self.app, start_worker=False, restore=False)
        c.timer.stop()
        return c

    def _cleanup(self, c):
        c.key_repeat.shutdown(); c.start_captures.close(); c._shutdown_probes()
        c.window.hide(); c.window.deleteLater(); self.app.processEvents()

    def test_no_jpeg_decode_when_full_screen_disabled_and_capture_meso_frame_gated(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(tracker, 'BASE', Path(tmp)):
            c = self._make()
            try:
                c.jev_enabled = True
                c.jev_full_screen = False
                c.running = True
                c.session.started = 10.0
                c.jev_frames.remember(100.0, Image.new('RGB', (200, 120), (10, 20, 30)), force=True)
                c._last_meso_frame = (c.generation, 105.0, Image.new('RGB', (200, 120), (50, 20, 10)))
                c._capture_meso_change_frame(c.session.session_id, 0, c.generation, 105.0)
                self.assertFalse(getattr(c, 'meso_change_frames', None))

                with patch.object(jev_assist.FrameRing, '_decode', side_effect=AssertionError('must not decode')):
                    self.assertIsNone(c.change_suggestion(dict(minute=5, before=1000.0, after=500.0)))
                    self.assertIsNone(c.meso_change_suggestion(0, 1_500_000))
                    c.hunt_activity.generation = c.generation
                    c.hunt_activity.gained = 100.0
                    c.apply_jev_hints(200.0)
            finally:
                self._cleanup(c)

    def test_meso_rechecking_clears_when_inventory_closes_and_multiple_loot_sales_hide(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(tracker, 'BASE', Path(tmp)):
            c = self._make()
            try:
                c.running = True
                c.session.meso_start_at = 100.0
                c.session.meso.observe(5_000_000, active_seconds=0.0)
                c.session.meso.observe(5_100_000, active_seconds=10.0)
                c.meso_results.put((c.generation, 20, 110.0, '본캐', meso.RECHECK))
                c.apply_meso_results(110.0)
                self.assertTrue(c.meso_rechecking)
                c.meso_results.put((c.generation, 20, 112.0, '본캐', None))
                c.apply_meso_results(112.0)
                self.assertFalse(c.meso_rechecking)

                # Two consecutive '사냥 획득' changes both get dismissed without showing the banner.
                c.session.meso.observe(6_500_000, threshold=500_000, active_seconds=20.0)
                c.session.meso.observe(8_000_000, threshold=500_000, active_seconds=30.0)
                with patch.object(c, 'meso_change_suggestion', return_value='사냥 획득'), \
                        patch('display_panel.resize') as resize_spy:
                    c.update_meso_change_prompt()
                self.assertTrue(c.meso_change_prompt.isHidden())
                self.assertEqual(c.meso_prompt_reviewed, {0, 1})
                resize_spy.assert_not_called()
            finally:
                self._cleanup(c)

    def test_locate_inventory_unwedges_after_two_bad_hint_misses(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(tracker, 'BASE', Path(tmp)):
            c = self._make()
            c.jev_enabled = True
            c.running = True
            c.jev_arbiter = jev.Arbiter(lambda: True, cooldown=0, runner=lambda w: w())
            try:
                frame = Image.new('RGB', (100, 60))
                source = (c.generation, 7)
                with patch('jev_assist.ask_inventory', side_effect=['tl', 'br']) as ask:
                    c.locate_inventory(source, 0.0, frame)
                    c.locate_inventory(source, 7.0, frame)   # submits -> 'tl'
                    c.locate_inventory(source, 9.0, frame)   # hint miss 1 -> sets hint='tl'
                    self.assertEqual(c.meso_reader.hint, jev_assist.quadrant_region('tl'))
                    c.locate_inventory(source, 11.0, frame)  # hint miss 2 -> sets hint='tl'
                    c.locate_inventory(source, 13.0, frame)  # hint miss 3 -> clears hint & waits cooldown
                    self.assertIsNone(c.meso_reader.hint)
                    c.locate_inventory(source, 620.0, frame) # after MESO_CLOSED_SECONDS -> re-queries -> 'br'
                    c.locate_inventory(source, 622.0, frame)
                self.assertEqual(ask.call_count, 2)
                self.assertEqual(c.meso_reader.hint, jev_assist.quadrant_region('br'))
            finally:
                self._cleanup(c)

    def test_jev_buff_readings_reuses_batch_answer_when_one_buff_resolves_locally(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(tracker, 'BASE', Path(tmp)):
            exp_buffs.template_path(Path(tmp), 'coupon').parent.mkdir(parents=True)
            Image.new('RGB', (30, 30), 'red').save(exp_buffs.template_path(Path(tmp), 'coupon'))
            Image.new('RGB', (30, 30), 'blue').save(exp_buffs.template_path(Path(tmp), 'holy_symbol'))
            c = self._make()
            try:
                c.jev_enabled = True
                c.jev_arbiter = jev.Arbiter(lambda: True, cooldown=0, runner=lambda w: w())
                frame = Image.new('RGB', (400, 300))
                with patch('jev_assist.ask_buffs', return_value={'coupon': 'active', 'holy_symbol': 'active'}) as batch, \
                        patch('jev_assist.ask_buff') as single:
                    c.jev_buff_readings(frame, 10.0, {'coupon': 'unknown', 'holy_symbol': 'unknown'})
                    # Now coupon resolves locally, only holy_symbol is unknown -> must reuse batch!
                    res = c.jev_buff_readings(frame, 14.0, {'coupon': 'active', 'holy_symbol': 'unknown'})
                batch.assert_called_once()
                single.assert_not_called()
                self.assertEqual(res['holy_symbol'], 'active')
            finally:
                self._cleanup(c)

    def test_answer_change_prompt_saves_to_original_session_and_classify_preserves_new_change(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(tracker, 'BASE', Path(tmp)):
            c = self._make()
            try:
                c.current_character = '원래캐릭'
                c.running = True
                s1 = tracker.Session(level=162)
                for stamp, val in ((0.0, (73_803_442, 26.42)), (1.0, (73_803_442, 26.42)),
                                   (2.0, (73_967_420, 26.48))):
                    s1.accept(val, stamp, corroborated=True, baseline_verified=True)
                c.session = s1
                orig_sid = s1.session_id
                c.pending_change = dict(minute=3, before=1000.0, after=500.0)

                def fake_get_text(*args, **kwargs):
                    # Session swapped while modal dialog was open!
                    c.session = tracker.Session(level=162)
                    return ('파티 사냥', True)

                with patch('PySide6.QtWidgets.QInputDialog.getText', side_effect=fake_get_text):
                    c.answer_change_prompt()
                self.assertEqual(segments.load_tags(tmp)[orig_sid]['3'], '파티 사냥')

                # Stopped/restored classify_meso_change must NOT overwrite character_assigned,
                # and must keep a newly arrived large change unreviewed.
                c.session = s1
                s1.meso.observe(5_000_000, active_seconds=0.0)
                s1.meso.observe(2_000_000, threshold=500_000, active_seconds=30.0)
                c.finish_measurement('사용자 정지')
                c.current_character = '바뀐캐릭'

                def fake_classify(parent, balance, **kwargs):
                    # New large change arrives while modal dialog is open!
                    balance.large_changes.append(-1_500_000)
                    return {0}

                with patch('record_history.classify_meso_dialog', side_effect=fake_classify):
                    c.classify_meso_change()
                saved = json.loads((Path(tmp) / 'records' / f'{orig_sid}.json').read_text(encoding='utf-8'))
                self.assertEqual(saved['character_assigned'], '원래캐릭')
                self.assertEqual(saved['meso']['marked'], [0])
                self.assertEqual(c.meso_prompt_reviewed, {0})
            finally:
                self._cleanup(c)


if __name__ == '__main__':
    unittest.main()
