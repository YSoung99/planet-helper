"""Regression tests for v1.4.47 Lane C fixes (level-up cap, handoff, sync, F4/F6/F7)."""
import io
import json
import os
import queue
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PIL import Image
from PySide6.QtWidgets import QApplication

import cloud_sync
import jev
import jev_assist
import meso
import records_backup
import tracker
from tests.worker_case import read_worker_event
from mac_app import Controller
from tests.controller_case import QtCase
from update_panel import UpdatePanel


class CoreV1447Tests(QtCase):
    def test_level_up_step_caps_block_character_switch_jumps(self):
        def val(exp, lvl):
            return (exp, round(exp / tracker.EXP_TABLE[lvl] * 100, 2))

        s = tracker.Session(level=153)
        s.accept(val(100_000_000, 153), 0.0, corroborated=True, baseline_verified=True)
        # Switching character from Lv.153 to Lv.179 must never be treated as a level-up.
        self.assertFalse(s.level_up(179))
        self.assertFalse(s.level_up(155))  # >=100 normal jump is at most 1
        self.assertTrue(s.level_up(154))

        # Low-level double jump (<100) and burning +1..+3 below 120 stay valid.
        low = tracker.Session(level=90)
        low.accept(val(1000, 90), 0.0, corroborated=True, baseline_verified=True)
        self.assertTrue(low.level_up(92, burning=False))

        burn = tracker.Session(level=110)
        burn.accept(val(1000, 110), 0.0, corroborated=True, baseline_verified=True)
        self.assertFalse(burn.level_up(114, burning=True))
        self.assertTrue(burn.level_up(113, burning=True))

        post_burn = tracker.Session(level=121)
        post_burn.accept(val(1000, 121), 0.0, corroborated=True, baseline_verified=True)
        self.assertFalse(post_burn.level_up(123, burning=True))

    def test_update_panel_writes_pending_update_and_resumes_with_repeat_enabled(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(tracker, 'BASE', Path(tmp)), \
                patch.object(tracker, 'current_boot_id', return_value='boot-1447'):
            with self.controller() as c:
                total = tracker.EXP_TABLE[170]
                v1 = (10_000_000, round(10_000_000 / total * 100, 2))
                v2 = (10_100_000, round(10_100_000 / total * 100, 2))
                c.running = True
                c.session = tracker.Session(level=170)
                c.session.accept(v1, 0.0, corroborated=True, baseline_verified=True)
                c.session.accept(v2, 2.0, corroborated=True, baseline_verified=True)
                self.assertEqual(c.session.first, v1)
                c.key_repeat.state['enabled'] = True
                sid = c.session.session_id
                checkpoint = Path(tmp) / 'pending-update.json'

                helper = Mock()

                def restart(_prepared):
                    self.assertTrue(c.running)
                    self.assertEqual(json.loads(checkpoint.read_text())['session_id'], sid)
                    return helper

                backend = SimpleNamespace(
                    version='1.4.46',
                    can_rollback=lambda: False,
                    latest=lambda: (None, '최신'),
                    restart=Mock(side_effect=restart),
                    discard=Mock(),
                )
                with patch.object(UpdatePanel, 'check'):
                    panel = UpdatePanel(c, backend)
                    self.assertFalse(panel.timer.isActive())  # no idle 250ms polling
                    with patch.object(c.application, 'quit'):
                        panel.apply(('cur', 'next', None))

                self.assertTrue(checkpoint.is_file())
                helper.terminate.assert_not_called()
                backend.discard.assert_not_called()
                data = json.loads(checkpoint.read_text(encoding='utf-8'))
                self.assertEqual(data['session_id'], sid)
                self.assertEqual(data['phase'], 'hunting')
                self.assertTrue(data['repeat_enabled'])
                self.assertEqual(data['boot_id'], 'boot-1447')

                # Booting the replacement instance restores and resumes seamlessly.
                with patch.object(QApplication, 'instance', return_value=self.app):
                    c2 = Controller(self.app, start_worker=False, restore=True, start_repeat=False)
                c2.timer.stop()
                try:
                    self.assertTrue(c2.running)
                    self.assertEqual(c2.session.session_id, sid)
                    self.assertEqual(c2.session.first, v1)
                    self.assertFalse(checkpoint.exists())
                finally:
                    self._cleanup_controller(c2)

                # Failed shutdown must not leave a stale pending-update.json behind.
                c.stop.clear()
                c.running = True
                with patch.object(UpdatePanel, 'check'):
                    panel2 = UpdatePanel(c, backend)
                    with patch.object(c, 'shutdown', return_value=False):
                        panel2.apply(('cur', 'next', None))
                self.assertFalse(checkpoint.exists())
                helper.terminate.assert_called_once_with()
                helper.wait.assert_called_once_with()
                backend.discard.assert_called_once_with(('cur', 'next', None))

    def test_update_checkpoint_write_failure_keeps_measurement_running(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(tracker, 'BASE', Path(tmp)):
            with self.controller() as c:
                c.running = True
                c.session.accept((10_000_000, round(10_000_000 / c.session.total * 100, 2)),
                                 1.0, corroborated=True, baseline_verified=True)
                self.assertIsNotNone(c.session.first)
                backend = SimpleNamespace(version='1.4.46', can_rollback=lambda: True,
                                          restart=Mock(), discard=Mock())
                panel = UpdatePanel(c, backend, auto_check=False)
                prepared = ('rollback', 'previous')
                checkpoint = Path(tmp) / 'pending-update.json'
                with patch.object(records_backup, 'atomic_write_json', side_effect=OSError('disk full')) as write, \
                     patch.object(c, 'shutdown', wraps=c.shutdown) as shutdown:
                    panel.apply(prepared)
                self.assertEqual(write.call_args.args[0], checkpoint)
                self.assertFalse(checkpoint.exists())
                self.assertTrue(c.running)
                self.assertFalse(c.stop.is_set())
                self.assertIn('이어받기 정보 저장에 실패', panel.status.text())
                shutdown.assert_not_called()
                backend.restart.assert_not_called()
                backend.discard.assert_called_once_with(prepared)

    def test_import_zip_and_cloud_pull_preserve_ended_metadata_and_skip_active_session(self):
        try:
            from test_records_features import write_record
        except ModuleNotFoundError:
            from tests.test_records_features import write_record
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = Path(tmp) / 'src', Path(tmp) / 'dst'
            sid = write_record(src, level=170, gain=5000)
            src_csv = src / 'records' / f'{sid}.csv'
            src_json = src / 'records' / f'{sid}.json'
            src_payload = json.loads(src_json.read_text(encoding='utf-8'))
            src_payload['ended'] = True
            src_payload['character_name'] = 'remote-user'
            src_payload['meso'] = {'large_changes': [1_000_000], 'marked': []}
            src_json.write_text(json.dumps(src_payload), encoding='utf-8')

            # dst has complete ended local record with user marks + shorter synthetic CSV?
            # Put identical complete rows + local metadata on dst, and append 1 extra row in src CSV.
            (dst / 'records').mkdir(parents=True)
            dst_csv = dst / 'records' / f'{sid}.csv'
            dst_json = dst / 'records' / f'{sid}.json'
            dst_csv.write_bytes(src_csv.read_bytes())
            dst_payload = dict(src_payload, character_name='local-user',
                               meso={'large_changes': [1_000_000], 'marked': [0]})
            dst_json.write_text(json.dumps(dst_payload), encoding='utf-8')
            src_csv.write_bytes(src_csv.read_bytes() + b'2026-11-29 12:05:00.000,219686043,51.34,65.0,15000,hunting\n')

            zpath = Path(tmp) / 'remote.zip'
            records_backup.export_zip(zpath, src)
            added, skipped, _ = records_backup.import_zip(zpath, dst)
            self.assertEqual((added, skipped), (0, 1))
            kept = json.loads(dst_json.read_text(encoding='utf-8'))
            self.assertEqual(kept['character_name'], 'local-user')
            self.assertEqual(kept['meso']['marked'], [0])

            # Partial incomplete local record STILL upgrades on continuation and keeps local metadata!
            dst_payload['ended'] = False
            dst_json.write_text(json.dumps(dst_payload), encoding='utf-8')
            added2, skipped2, _ = records_backup.import_zip(zpath, dst)
            self.assertEqual((added2, skipped2), (1, 0))
            upgraded = json.loads(dst_json.read_text(encoding='utf-8'))
            self.assertEqual(upgraded['character_name'], 'local-user')
            self.assertEqual(upgraded['meso']['marked'], [0])

            # Active session dynamically excluded on cloud_sync.pull!
            active_sid = write_record(src, level=170, gain=9000)
            z_active = Path(tmp) / 'records-other.zip'
            records_backup.export_zip(z_active, src)
            with patch.object(cloud_sync, '_run', side_effect=[
                '',  # mkdir
                json.dumps([{'Name': 'records-other.zip', 'Size': 1024}]),
                '',  # copyto
            ]) as run_mock:
                # Copy z_active when _run('copyto', ..., local_path) executes.
                def fake_run(*args, **kwargs):
                    if args[0] == 'mkdir':
                        return ''
                    if args[0] == 'lsjson':
                        return json.dumps([{'Name': 'records-other.zip', 'Size': 1024}])
                    if args[0] == 'copyto':
                        Path(args[2]).write_bytes(z_active.read_bytes())
                        return ''
                    return ''
                run_mock.side_effect = fake_run
                cloud_sync.pull('gdrive:planet-helper', dst, own='records-self.zip',
                                exclude_sessions=lambda: {active_sid})
            self.assertFalse((dst / 'records' / f'{active_sid}.csv').exists())

    def test_concurrent_import_zip_threads_never_collide_on_temp_files(self):
        try:
            from test_records_features import write_record
        except ModuleNotFoundError:
            from tests.test_records_features import write_record
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = Path(tmp) / 'src', Path(tmp) / 'dst'
            sids = [write_record(src, level=170, gain=1000 + i) for i in range(6)]
            z1, z2 = Path(tmp) / 'z1.zip', Path(tmp) / 'z2.zip'
            records_backup.export_zip(z1, src)
            records_backup.export_zip(z2, src)

            barrier = threading.Barrier(2)
            errors = []

            def run_import(z):
                try:
                    barrier.wait(timeout=5)
                    records_backup.import_zip(z, dst)
                except Exception as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=run_import, args=(z,)) for z in (z1, z2)]
            for t in threads: t.start()
            for t in threads: t.join()
            self.assertEqual(errors, [])
            for sid in sids:
                self.assertTrue((dst / 'records' / f'{sid}.csv').is_file())

    def test_worker_catches_stable_fast_tier_8_to_3_misread_on_increase(self):
        session = tracker.Session(level=162)
        for t, v in ((0.0, (226_000_000, 80.91)), (1.0, (226_000_000, 80.91)), (2.0, (226_000_000, 80.91))):
            session.accept(v, t, corroborated=True, baseline_verified=True)

        medium_calls = []
        # Fast tier stably misreads 8->3 even though 226,519,931 > 226,000,000 (an increase!).
        def fast(rgb):
            return SimpleNamespace(txts=('226519931[81.09%]',), scores=(0.95,))

        def medium(rgb):
            medium_calls.append(1)
            return SimpleNamespace(txts=('226519981[81.09%]',), scores=(0.98,))

        event = read_worker_event(session, medium, fast)
        self.assertGreaterEqual(len(medium_calls), 2)
        self.assertEqual(event[1], (226_519_981, 81.09))

    def test_meso_change_frame_uses_exact_result_frame_under_delayed_queue(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(tracker, 'BASE', Path(tmp)):
            with self.controller() as c:
                c.jev_enabled = True
                c.jev_full_screen = True
                c.running = True
                c.session.meso_start_at = 100.0
                red = Image.new('RGB', (320, 180), (220, 20, 20))
                blue = Image.new('RGB', (320, 180), (20, 20, 220))
                for stamp, val in ((101.0, 5_000_000), (103.0, 5_000_000)):
                    c.meso_results.put((c.generation, 1, stamp, '본캐', val, red))
                    c.apply_meso_results(stamp)
                for stamp in (105.0, 107.0, 109.0):
                    c.meso_results.put((c.generation, 1, stamp, '본캐', 2_000_000, red))
                # Worker advances _last_meso_frame to stamp=200 (blue) before UI drains queue.
                c._last_meso_frame = (c.generation, 200.0, blue)
                c.apply_meso_results(109.0)

                raw_bytes = c.meso_change_frames[(c.session.session_id, 0)]
                decoded = Image.open(io.BytesIO(raw_bytes))
                r, g, b = decoded.getpixel((10, 10))
                self.assertGreater(r, 180)
                self.assertLess(b, 60)

                # Legacy 5-tuple without frame must NOT borrow a newer _last_meso_frame (stamp > change stamp).
                c.meso_change_frames.clear()
                c._capture_meso_change_frame(c.session.session_id, 0, c.generation, 150.0, frame=None)
                self.assertFalse(c.meso_change_frames)

    def test_apply_potion_slot_routes_through_jev_arbiter_and_respects_backoff(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(tracker, 'BASE', Path(tmp)):
            with self.controller() as c:
                c.jev_enabled = True
                crop_img = Image.new('RGB', (200, 100), (40, 80, 120))
                roi = dict(left=0.1, top=0.8, width=0.1, height=0.15, reference_aspect=2.0)

                # Busy arbiter must reject preset JEV submission and open dialog directly.
                c.jev_arbiter = jev.Arbiter(lambda: True, cooldown=0, runner=lambda w: w())
                c.jev_arbiter.busy = ('exp', 'inflight')
                with patch('jev_assist.ask_potion_preset') as ask_mock, \
                        patch.object(c, '_finish_potion_slot') as finish_mock:
                    c.apply_potion_slot(roi, crop_img)
                ask_mock.assert_not_called()
                finish_mock.assert_called_once()
                self.assertEqual(c.jev_arbiter.calls, 0)

                # Unavailable must propagate to Arbiter and enter 60s backoff.
                c.jev_arbiter.busy = None
                with patch('jev.ask', side_effect=jev.Unavailable('down')), \
                        patch.object(c.potion_preset_signals, 'ready') as sig_mock:
                    c.apply_potion_slot(roi, crop_img)
                self.assertEqual(c.jev_arbiter.calls, 1)
                self.assertTrue(c.jev_arbiter.in_backoff())
                sig_mock.emit.assert_called_once()

    def test_compact_meso_shows_potion_cost_and_show_history_reuses_dialog(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(tracker, 'BASE', Path(tmp)):
            with self.controller() as c:
                c.session.potions.observe('쭈쭈바', 100, unit_cost=2300, stamp=1.0)
                c.session.potions.observe('쭈쭈바', 90, unit_cost=2300, stamp=2.0)
                c.update_potion_display(2.0)
                self.assertIn('물약 -2.3만', c.compact_meso.text())

                fake_dialog = Mock()
                fake_dialog.isVisible.return_value = True
                with patch('record_history.build_dialog', return_value=fake_dialog) as build_mock:
                    c.show_history()
                    c.show_history()
                build_mock.assert_called_once()
                self.assertEqual(fake_dialog.raise_.call_count, 2)
                fake_dialog.activateWindow.assert_called_once()


if __name__ == '__main__':
    unittest.main()
