"""Unit tests for Track A audit fixes (#1, #4, #12, #13, #16, #17, #18, #19, #20, #23, #24)."""
import hashlib
import json
import os
import queue
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton, QWidget

import cloud_sync
import linux_updates
import mac_updates
import native_ocr
import records_backup
import temporal_ocr
import tracker
import update_panel
try:
    from test_records_features import write_record
except ModuleNotFoundError:
    from tests.test_records_features import write_record
from window_capture import WindowCapture


class TrackASessionAndOcrTests(unittest.TestCase):
    def test_trim_after_rebuilds_full_360s_samples_and_flat_gap_does_not_prune_hunt_points(self):
        # #1: Long AFK tail (300s) trims back without triggering a false 3-min 'gap'
        # or letting flat gaps prune earlier hunt_points.
        session = tracker.Session(level=170)
        base_exp = 100_000_000
        base_pct = round(base_exp / session.total * 100, 2)
        session.accept((base_exp, base_pct), 0)
        session.accept((base_exp, base_pct), 1)
        exp = base_exp
        for t in range(2, 242, 2):
            exp += 2000
            session.accept((exp, round(exp / session.total * 100, 2)), t)
        # Simulate flat gaps > MAX_BOUNDARY_GAP during AFK wait (from t=240 to t=540).
        session.accept((exp, round(exp / session.total * 100, 2)), 260)
        self.assertEqual(len(session.hunt_points), 120)
        # Continue flat samples up to t=540 (samples pruned at > now-360 = 180).
        for t in range(262, 542, 2):
            session.accept((exp, round(exp / session.total * 100, 2)), t)
        self.assertGreaterEqual(session.samples[0][0], 178)

        cutoff = 240.0
        session.trim_after(cutoff)
        session.finish(cutoff, '잠수 자동 종료')

        rate = session.rate_estimate(cutoff, window=180)
        self.assertEqual(rate['recent_status'], 'ready')
        self.assertIsNotNone(rate['recent'])
        self.assertAlmostEqual(rate['recent'], 60_000.0, delta=1000.0)
        self.assertLessEqual(session.samples[0][0], 10.0)
        six_min_gain, _ = session.hunt_gain(360, cutoff)
        self.assertEqual(six_min_gain, exp - base_exp - session.first_gain)
        self.assertEqual(six_min_gain, 238_000)

    def test_native_judged_uses_per_variant_confidence_and_filters_low_score_entries(self):
        # #12: NativeOcr forwards per-variant confidences and LineReader.judged requires >= 0.85
        # both for candidate selection and when picking `matching`.
        class StubRecognizer:
            def __init__(self):
                self._scored = [
                    ('341117615 [50.00%]', 0.94),
                    ('341117616 [50.00%]', 0.80),  # low score -> must not become second candidate
                ]

            def experience(self, rgb, width, height, total, allow_fast=True):
                return (None, 0.70, '341117615 [50.00%]', [raw for raw, _ in self._scored])

            def last_scored_readings(self):
                return list(self._scored)

        stub = StubRecognizer()
        engine = native_ocr.NativeOcr(stub)
        reader = tracker.LineReader(engine)
        arbiter = Mock()
        arbiter.answer.return_value = (True, 0)
        reader.arbiter = arbiter

        image = Image.new('RGB', (120, 24), color=(20, 30, 40))
        # First verify that 0.80 second variant does NOT falsely trigger 2-candidate JEV
        # even if result overall confidence were >=0.85 or <0.85.
        val, _, _, _ = reader.read(image, 1.0, level=170)
        self.assertIsNone(val)
        arbiter.answer.assert_not_called()

        # Now both variants >= 0.85 while top score < 0.85 -> JEV must still be consulted,
        # and matching entry must pick the >= 0.85 entry, never an earlier < 0.85 entry.
        stub._scored = [
            ('341117615 [50.00%]', 0.72),  # earlier same value, <0.85 -> must be skipped by matching
            ('341117615 [50.00%]', 0.91),
            ('341117616 [50.00%]', 0.88),
        ]
        val, score, raw, _ = reader.read(image, 2.0, force=True, level=170)
        arbiter.answer.assert_called_once()
        self.assertEqual(val, (341_117_615, 50.0))
        self.assertEqual(score, 0.91)
        self.assertEqual(raw, '341117615 [50.00%]')

    def test_recent_mode_performs_medium_check_on_apparent_decrease_and_exp_change(self):
        # #13: Background recent mode rechecks apparent decreases and new EXP totals with allow_fast=False.
        base_img = Image.new('RGB', (100, 20), color=(10, 20, 30))

        total = tracker.EXP_TABLE[170]
        def make_frame(exp_val, auto_confirmed=True):
            img = base_img.copy()
            img.info.update(window_id=1, content_points=(800, 600), detected_level=170, auto_confirmed=auto_confirmed)
            return img, exp_val

        exp1 = 42_770_000
        exp2 = exp1 - 5
        frames_seq = [
            make_frame(exp1),  # cycle 1: establish recent_previous
            make_frame(exp2),  # cycle 2: apparent decrease -> force medium check
        ]
        calls = []

        class FakeReader:
            def __init__(self, engine):
                self.native = object()
                self.last_readings = []
                self.arbiter = None

            def read(self, image, observed_at, force=False, *, level=None, allow_fast=True):
                calls.append((allow_fast, getattr(image, '_exp', None)))
                exp_val = image._exp
                if not allow_fast and exp_val == exp2:
                    exp_val = exp1 + 5  # medium corrects edge misread to exp1 + 5
                pct = round(exp_val / total * 100, 2)
                self.last_readings = [f'{exp_val} [{pct:.2f}%]']
                return (exp_val, pct), 0.97, self.last_readings[0], False

        idx = {'i': 0}

        def capture_frame(region, recent=False, confirming=False):
            img, exp_val = frames_seq[min(idx['i'], len(frames_seq) - 1)]
            idx['i'] += 1
            out = img.copy()
            out.info.update(img.info)
            out._exp = exp_val
            return out

        def fake_verify(initial, take_confirm, total_arg, previous, cancelled, wait_fn, level=None):
            return initial, {'checked': True, 'reason': 'stable', 'selected': 0, 'frames': []}, [initial]

        app = tracker.App.__new__(tracker.App)
        app.stop = threading.Event()
        app.running = False
        app.collect_recent = lambda: True
        app.generation = 1
        app.region = {}
        app.session = tracker.Session(level=170)
        app.engine = object()
        app.events = queue.Queue()
        app.capture_frame = capture_frame
        app.worker_ready = False

        put_count = {'n': 0}
        orig_put = app.events.put

        def stop_on_second(item):
            orig_put(item)
            put_count['n'] += 1
            if put_count['n'] >= 2:
                app.stop.set()

        app.events.put = stop_on_second

        class FakeMssCtx:
            def __enter__(self): return self
            def __exit__(self, *args): return False

        fake_mss = SimpleNamespace(MSS=FakeMssCtx)
        with patch.object(tracker, 'LineReader', FakeReader), \
                patch.object(tracker, 'register_shared_engine'), \
                patch('temporal_ocr.verify', side_effect=fake_verify), \
                patch('temporal_ocr.usable_image', return_value=True), \
                patch.dict(sys.modules, {'mss': fake_mss}):
            app._worker_run()

        self.assertGreaterEqual(len(calls), 3)
        # First cycle is a new EXP (previous is None) -> medium check runs!
        self.assertFalse(calls[1][0])
        # Second cycle has apparent decrease -> medium check runs with allow_fast=False!
        self.assertFalse(calls[-1][0])
        ev1 = app.events.get_nowait()
        ev2 = app.events.get_nowait()
        self.assertEqual(ev1[1][0], exp1)
        self.assertEqual(ev2[1][0], exp1 + 5)

    def test_load_saved_session_and_resume_handoff_immediately_after_level_up(self):
        # #19: Stopping right after level_up() before any new CSV row is recorded still restores on new level's scale.
        with tempfile.TemporaryDirectory() as folder, patch.object(tracker, 'BASE', Path(folder)), \
                patch.object(tracker, 'current_boot_id', return_value='boot-1'):
            s = tracker.Session(level=176)
            need = tracker.EXP_TABLE[176]
            start = need - 10_000
            with patch.object(tracker.time, 'monotonic', return_value=0):
                s.accept((start, 99.99), 0)
                s.accept((start, 99.99), 1)
                s.accept((start + 5_000, 99.99), 11)
            self.assertTrue(s.level_up(177))
            app = tracker.App.__new__(tracker.App)
            app.session, app.running, app.generation, app.save_warning = s, True, 0, ''
            with patch.object(tracker.time, 'monotonic', return_value=21):
                self.assertTrue(app.finish_measurement('업데이트'))
            csv_path = Path(folder) / 'records' / f'{s.session_id}.csv'
            restored = tracker.load_saved_session(csv_path, 177, 25)
            self.assertEqual(restored.first[0], start - need)
            self.assertEqual(restored.last, (start + 5_000 - need, 0.0))
            self.assertEqual(restored.stats(25)[0], 5_000)

            checkpoint = Path(folder) / 'pending-update.json'
            checkpoint.write_text(json.dumps({
                'session_id': s.session_id,
                'baseline': list(s.first),
                'running_before_update': True,
                'snapshot_monotonic': 21.0,
                'boot_id': 'boot-1',
            }), encoding='utf-8')
            resumer = tracker.App.__new__(tracker.App)
            resumer.session = tracker.Session(level=177)
            resumer.running = False
            resumer.value = SimpleNamespace(set=lambda v: None)
            resumer.status = SimpleNamespace(set=lambda v: None)
            with patch.object(tracker.time, 'monotonic', return_value=23):
                resumer.restore_latest_record()
                self.assertTrue(resumer.resume_handoff(checkpoint))
            self.assertTrue(resumer.running)
            resumer.session.accept((1_000, 0.01), 25)
            self.assertEqual(resumer.session.stats(25)[0], 11_000)

    def test_restore_latest_record_picks_newest_of_multiple_and_resumes_handoff(self):
        # Cross-review HIGH bug regression: multiple finished records at same level must restore
        # the newest record (not raise TypeError on tuple unpacking and overwrite self.session with oldest).
        with tempfile.TemporaryDirectory() as folder, patch.object(tracker, 'BASE', Path(folder)), \
                patch.object(tracker, 'current_boot_id', return_value='boot-2'):
            older = tracker.Session(level=170)
            older.session_id = '20261201-100000-111'
            older_exp = 100_000
            older_pct = round(older_exp / older.total * 100, 2)
            older.accept((older_exp, older_pct), 0)
            older.accept((older_exp, older_pct), 1)
            older.accept((older_exp + 1_000, round((older_exp + 1_000) / older.total * 100, 2)), 5)
            w1 = tracker.App.__new__(tracker.App)
            w1.session, w1.running, w1.generation, w1.save_warning = older, True, 0, ''
            w1.finish_measurement('사용자 정지')

            newer = tracker.Session(level=170)
            newer.session_id = '20261202-100000-222'
            newer_exp = 200_000
            newer_pct = round(newer_exp / newer.total * 100, 2)
            newer.accept((newer_exp, newer_pct), 10)
            newer.accept((newer_exp, newer_pct), 11)
            newer.accept((newer_exp + 2_500, round((newer_exp + 2_500) / newer.total * 100, 2)), 15)
            w2 = tracker.App.__new__(tracker.App)
            w2.session, w2.running, w2.generation, w2.save_warning = newer, True, 0, ''
            w2.finish_measurement('업데이트')

            rec_dir = Path(folder) / 'records'
            os.utime(rec_dir / f'{older.session_id}.csv', (1000, 1000))
            os.utime(rec_dir / f'{newer.session_id}.csv', (2000, 2000))

            values, statuses = [], []
            app = tracker.App.__new__(tracker.App)
            app.session = tracker.Session(level=170)
            app.running = False
            app.value = SimpleNamespace(set=values.append)
            app.status = SimpleNamespace(set=statuses.append)
            app.restore_latest_record()

            self.assertEqual(app.session.session_id, newer.session_id)
            self.assertEqual(len(values), 1)
            self.assertIn('· 기록', values[0])
            self.assertIn(f'{newer_exp + 2_500:,}', values[0])

            checkpoint = Path(folder) / 'pending-update.json'
            checkpoint.write_text(json.dumps({
                'session_id': newer.session_id,
                'baseline': list(newer.first),
                'running_before_update': True,
                'snapshot_monotonic': time.monotonic(),
                'boot_id': 'boot-2',
            }), encoding='utf-8')
            self.assertTrue(app.resume_handoff(checkpoint))
            self.assertEqual(app.session.session_id, newer.session_id)

    def test_native_last_scored_readings_is_thread_local(self):
        # Cross-review LOW bug regression: concurrent read_exp calls on shared NativeOcr must not leak scored readings across threads.
        barrier = threading.Barrier(2)
        results = {}

        class ConcurrentRecognizer:
            def __init__(self):
                self._by_thread = threading.local()

            def experience(self, rgb, width, height, total, allow_fast=True):
                raw = f'{width} [10.00%]'
                self._by_thread.scored = [(raw, 0.91)]
                return (None, 0.50, raw, [raw])

            def last_scored_readings(self):
                return list(self._by_thread.scored)

        engine = native_ocr.NativeOcr(ConcurrentRecognizer())

        def worker(tag, width):
            img = Image.new('RGB', (width, 10))
            engine.read_exp(img, 1000)
            barrier.wait(timeout=2)
            results[tag] = engine.last_scored_readings

        t1 = threading.Thread(target=worker, args=('a', 20))
        t2 = threading.Thread(target=worker, args=('b', 30))
        t1.start(); t2.start(); t1.join(); t2.join()
        self.assertEqual(results['a'], [('20 [10.00%]', 0.91)])
        self.assertEqual(results['b'], [('30 [10.00%]', 0.91)])


class TrackACloudLockAndUpdateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def test_cloud_computer_name_disambiguates_korean_hosts_and_avoids_empty_wipe(self):
        # #4: Distinct persistent device IDs + skipping empty push + merging own archive on first clean sync.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pc1, pc2 = root / 'pc1', root / 'pc2'
            pc1.mkdir(); pc2.mkdir()
            with patch.object(socket, 'gethostname', return_value='집-MacBook-Pro.local'):
                n1 = cloud_sync.computer_name(pc1)
                self.assertEqual(n1, cloud_sync.computer_name(pc1))
            with patch.object(socket, 'gethostname', return_value='회사-MacBook-Pro.local'):
                n2 = cloud_sync.computer_name(pc2)
            self.assertTrue(n1.startswith('MacBook-Pro-'))
            self.assertTrue(n2.startswith('MacBook-Pro-'))
            self.assertNotEqual(n1, n2)

            # Empty local directory must NOT invoke rclone copyto / overwrite remote backup.
            empty_dir = root / 'empty'
            empty_dir.mkdir()
            with patch.object(cloud_sync, 'rclone', return_value='/usr/bin/rclone'), \
                    patch.object(cloud_sync, '_run') as run_cmd:
                uploaded = cloud_sync.push('gdrive:planet-helper', empty_dir)
            self.assertIsNone(uploaded)
            run_cmd.assert_not_called()

            # First clean sync (cloud-sync.json missing) passes include_own=True to pull().
            with patch.object(cloud_sync, 'pull', return_value=(1, 2, 1)) as pull_mock, \
                    patch.object(cloud_sync, 'push', return_value='records-pc1.zip'):
                res = cloud_sync.sync('gdrive:planet-helper', pc1)
            self.assertTrue(pull_mock.call_args.kwargs['include_own'])
            self.assertEqual(res['added'], 2)
            # Subsequent sync has state -> include_own=False.
            with patch.object(cloud_sync, 'pull', return_value=(0, 0, 0)) as pull_mock2, \
                    patch.object(cloud_sync, 'push', return_value='records-pc1.zip'):
                cloud_sync.sync('gdrive:planet-helper', pc1)
            self.assertFalse(pull_mock2.call_args.kwargs['include_own'])

    def test_export_zip_and_save_observation_acquire_locks_without_deadlock(self):
        # #17: export_zip acquires RECORDS_IO_LOCK + SHARED_JSON_LOCK; save_observation acquires RECORDS_IO_LOCK.
        with tempfile.TemporaryDirectory() as folder, patch.object(tracker, 'BASE', Path(folder)):
            base = Path(folder)
            write_record(base, character='테스터')
            acquired = []
            orig_export_enter = records_backup.RECORDS_IO_LOCK.__enter__
            orig_json_enter = records_backup.SHARED_JSON_LOCK.__enter__

            class LockSpy:
                def __init__(self, label, lock):
                    self.label, self.lock = label, lock
                def __enter__(self):
                    acquired.append(self.label)
                    return self.lock.__enter__()
                def __exit__(self, *args):
                    return self.lock.__exit__(*args)

            with patch.object(records_backup, 'RECORDS_IO_LOCK', LockSpy('io', records_backup.RECORDS_IO_LOCK)), \
                    patch.object(records_backup, 'SHARED_JSON_LOCK', LockSpy('json', records_backup.SHARED_JSON_LOCK)):
                out = base / 'out.zip'
                count = records_backup.export_zip(out, base)
                self.assertEqual(count, 1)
                self.assertEqual(acquired, ['io', 'json'])
                acquired.clear()

                s = tracker.Session(level=170)
                pct0 = round(100_000 / s.total * 100, 2)
                s.accept((100_000, pct0), 0)
                s.accept((100_000, pct0), 1)
                s.accept((101_000, round(101_000 / s.total * 100, 2)), 2)
                app = tracker.App.__new__(tracker.App)
                app.session = s
                with patch.object(tracker.time, 'monotonic', return_value=2):
                    app.save_observation(force_summary=True)
                self.assertIn('io', acquired)
                self.assertIn('json', acquired)
                # Canonical order: 'io' is acquired before 'json'.
                self.assertLess(acquired.index('io'), acquired.index('json'))

    def test_update_panel_prompt_lock_and_shutdown_boot_id_safety(self):
        # #16 & #23: modal prompt sets busy, timer waits on _in_flight, shutdown discards prepared, OSError boot_id safe.
        release = mac_updates.Release('v1.4.99', 'https://example.com', '0' * 64, 10)
        gate = threading.Event()
        discarded = []

        class FakeBackend:
            version = '1.4.52'
            def can_rollback(self): return False
            def latest(self):
                gate.wait(2)
                return release, 'v1.4.99'
            def stage(self, rel, rollback): return ('prepared', rel)
            def restart(self, prepared): return SimpleNamespace(terminate=lambda: None, wait=lambda: None)
            def discard(self, prepared): discarded.append(prepared)

        window = QWidget()
        controller = SimpleNamespace(
            window=window, running=True, stop=threading.Event(),
            update_button=QPushButton(),
            session=SimpleNamespace(session_id='sid', first=(100, 1.0), blocked=False, started=1.0),
            key_repeat=SimpleNamespace(state={'enabled': True}),
            shutdown=lambda: True,
        )
        with patch('update_panel.QTimer.singleShot'):
            panel = update_panel.UpdatePanel(controller, FakeBackend())
        panel.periodic.stop()
        panel.release = release
        panel.refresh_buttons()

        saw_busy_inside_modal = []
        def fake_question(*args, **kwargs):
            saw_busy_inside_modal.append(panel.busy)
            panel.check()  # must be ignored while modal prompt is open
            return QMessageBox.StandardButton.No

        with patch('update_panel.QMessageBox.question', side_effect=fake_question):
            panel.change_version(rollback=False)
        self.assertEqual(saw_busy_inside_modal, [True])
        self.assertFalse(panel.busy)

        # In-flight counter stays >0 if queue has pending check, keeping timer active when another op is queued.
        panel._in_flight = 2
        panel.timer.start(250)
        panel.results.put(('check', (release, 'v1.4.99'), None))
        panel.receive_result()
        self.assertTrue(panel.timer.isActive())
        panel.timer.stop()
        panel._in_flight = 0

        # Shutdown set before apply() discards prepared instead of restarting.
        controller.stop.set()
        panel.apply(('prepared-after-stop',))
        self.assertEqual(discarded, [('prepared-after-stop',)])

        # current_boot_id raising OSError falls back cleanly without crashing apply().
        controller.stop.clear()
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(tracker, 'BASE', Path(tmp)), \
                patch.object(tracker, 'current_boot_id', side_effect=OSError('no boot_id')):
            panel.apply(('prepared-ok',))
            handoff = json.loads((Path(tmp) / 'pending-update.json').read_text(encoding='utf-8'))
            self.assertIsNone(handoff['boot_id'])
        window.deleteLater()

    def test_linux_rejected_ocr_marker_blocks_install_root_fallback(self):
        # #18: staging failure records rejected SHA-256; launch sets PLANET_HELPER_SKIP_ROOT_OCR=1;
        # native_ocr._extension_candidates skips root fallback and matching broken binary.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app_dir = root / '.planet-helper-versions' / 'v1.4.53-abc123'
            app_dir.mkdir(parents=True)
            broken = b'broken-elf-so'
            digest = hashlib.sha256(broken).hexdigest()
            (app_dir / '_planet_ocr.so').write_bytes(broken)
            (root / '_planet_ocr.so').write_bytes(broken)
            (app_dir / 'linux_app.py').write_text('print(1)', encoding='utf-8')
            (app_dir / '.venv/bin').mkdir(parents=True)
            (app_dir / '.venv/bin/python').write_text('#!/bin/sh\n', encoding='utf-8')
            (app_dir / linux_updates.REJECTED_OCR_MARKER).write_text(
                json.dumps({'sha256': digest}), encoding='utf-8')

            with patch.object(linux_updates.os, 'execve') as execve:
                linux_updates.launch(root, 'v1.4.53-abc123')
            env = execve.call_args.args[2]
            self.assertEqual(env.get('PLANET_HELPER_SKIP_ROOT_OCR'), '1')
            self.assertEqual(env.get('PLANET_HELPER_INSTALL_ROOT'), str(root))

            with patch.dict(os.environ, {'PLANET_HELPER_INSTALL_ROOT': str(root), 'PLANET_EXP_DATA_DIR': str(root),
                                         'PLANET_HELPER_SKIP_ROOT_OCR': '1'}):
                self.assertEqual(list(native_ocr._extension_candidates(app_dir)), [])

            # Even without SKIP_ROOT_OCR, identical rejected SHA-256 in root is skipped.
            with patch.dict(os.environ, {'PLANET_HELPER_INSTALL_ROOT': str(root), 'PLANET_EXP_DATA_DIR': str(root)},
                            clear=False):
                os.environ.pop('PLANET_HELPER_SKIP_ROOT_OCR', None)
                self.assertEqual(list(native_ocr._extension_candidates(app_dir)), [])

    def test_window_capture_never_caches_zero_size_content_rect(self):
        # #20: 0x0 SCContentFilter contentRect must raise RuntimeError and clear _cached_filter.
        client = WindowCapture()
        fake_window = SimpleNamespace(windowID=lambda: 7)
        fake_filter = SimpleNamespace(
            contentRect=lambda: SimpleNamespace(size=SimpleNamespace(width=0.0, height=0.0)),
            pointPixelScale=lambda: 2.0,
        )
        fake_sc_filter = SimpleNamespace(alloc=lambda: SimpleNamespace(initWithDesktopIndependentWindow_=lambda w: fake_filter))
        fake_sc_config = SimpleNamespace()
        with self.assertRaisesRegex(RuntimeError, '게임 창 대기'):
            client._filter_and_config(fake_window, (0.0, 0.0, 800.0, 600.0), fake_sc_filter, fake_sc_config)
        self.assertIsNone(client._cached_filter)
        self.assertIsNone(client.content)

    def test_linux_reset_to_checkout_and_install_script(self):
        # #24: install-linux.sh re-run resets .planet-helper-versions.json back to '.'.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ver = root / linux_updates.VERSIONS / 'v1.4.52-abc123'
            (ver / '.venv' / 'bin').mkdir(parents=True)
            (ver / 'linux_app.py').write_text('pass', encoding='utf-8')
            (ver / '.venv' / 'bin' / 'python').write_text('#!/bin/sh\n', encoding='utf-8')
            (root / linux_updates.STATE).write_text(
                json.dumps({'current': 'v1.4.52-abc123', 'previous': '.'}), encoding='utf-8')
            proc = subprocess.run(
                [sys.executable, str(Path(linux_updates.__file__).resolve()), 'reset-current', str(root)],
                capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(linux_updates.state(root), {'current': '.', 'previous': 'v1.4.52-abc123'})
            install_sh = (Path(__file__).resolve().parents[1] / 'install-linux.sh').read_text(encoding='utf-8')
            self.assertIn('reset-current', install_sh)


if __name__ == '__main__':
    unittest.main()
