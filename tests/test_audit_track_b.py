"""Regression tests for the Track B audit fixes (#2 #3 #5 #6 #7 #8 #9 #10 #14 #15 #21 #22)."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import copy
import json
import sys
import tempfile
import types
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from PIL import Image, ImageDraw
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWidgets import QApplication

import exp_buffs
import jev
import jev_assist
import meso
import record_history
import tracker


def _fake_evdev():
    """Just enough of python-evdev for the Linux repeat modules to import on any platform."""
    known = dict(EV_SYN=0, EV_KEY=1, KEY_ESC=1, KEY_ENTER=28, KEY_LEFTCTRL=29, KEY_A=30, KEY_LEFTSHIFT=42,
                 KEY_Z=44, KEY_RIGHTSHIFT=54, KEY_LEFTALT=56, KEY_F8=66, KEY_F9=67, KEY_KPENTER=96,
                 KEY_RIGHTCTRL=97, KEY_RIGHTALT=100, KEY_LEFTMETA=125, KEY_RIGHTMETA=126, KEY_F24=194)

    class Codes(types.ModuleType):
        def __getattr__(self, name):
            if name.startswith('__'):
                raise AttributeError(name)
            known.setdefault(name, 1000 + len(known))
            return known[name]

    module = types.ModuleType('evdev')
    module.ecodes = Codes('evdev.ecodes')
    module.InputDevice = MagicMock(name='InputDevice')
    module.UInput = MagicMock(name='UInput')
    module.list_devices = lambda: []
    return module


def _linux_modules():
    try:
        import evdev  # noqa: F401
    except ImportError:
        stub = _fake_evdev()
        with patch.dict(sys.modules, {'evdev': stub, 'evdev.ecodes': stub.ecodes}):
            for name in ('linux_repeat_core', 'linux_key_repeat'):
                sys.modules.pop(name, None)
            import linux_key_repeat
            import linux_repeat_core
        return linux_repeat_core, linux_key_repeat
    import linux_key_repeat
    import linux_repeat_core
    return linux_repeat_core, linux_key_repeat


linux_repeat_core, linux_key_repeat = _linux_modules()


def app():
    return QApplication.instance() or QApplication([])


def hunted_session(level=162):
    session = tracker.Session(level=level)
    for stamp, value in ((0.0, (73_803_442, 26.42)), (1.0, (73_803_442, 26.42)), (2.0, (73_967_420, 26.48))):
        session.accept(value, stamp, corroborated=True, baseline_verified=True)
    return session


class ControllerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = app()

    def setUp(self):
        from mac_app import Controller
        self.temp = tempfile.TemporaryDirectory()
        self.base = patch.object(tracker, 'BASE', Path(self.temp.name))
        self.base.start()
        self.c = Controller(self.app, start_worker=False, restore=False)
        self.c.timer.stop()
        self.c.jev_arbiter = jev.Arbiter(lambda: self.c.jev_enabled, cooldown=0, runner=lambda work: work())

    def tearDown(self):
        self.c.key_repeat.shutdown(); self.c.start_captures.close(); self.c.window.hide(); self.c.window.deleteLater()
        self.app.processEvents(); self.base.stop(); self.temp.cleanup()

    def running_hunt(self):
        c = self.c
        c.running = True
        c.session = hunted_session()
        source = (c.generation, '', 20)
        c.session.meso.source = source
        c.meso_source = source
        return c.session


# ---- #2: AFK trim_trailing meso trimming and save-failure rollback ----

class MesoSnapshotAndTrimTests(unittest.TestCase):
    def balance(self):
        balance = meso.SessionMeso()
        balance.observe(1_000_000, active_seconds=0.0)
        balance.observe(1_200_000, threshold=100_000, active_seconds=100.0)
        balance.observe(1_200_000, active_seconds=400.0)
        balance.observe(1_200_000, active_seconds=700.0)
        balance.toggle_trade(0)
        return balance

    def test_restore_puts_back_every_field_even_after_mutation(self):
        balance = self.balance()
        before = copy.deepcopy(balance.as_dict())
        snap = balance.snapshot()
        balance.observe(5_000_000, threshold=100_000, active_seconds=900.0)
        balance.large_change_details[0]['amount'] = -1
        balance.marked.add(1)
        balance.complete, balance.source_changed = False, True
        balance.restore(snap)
        self.assertEqual(balance.as_dict(), before)
        self.assertFalse(balance.source_changed)
        # The snapshot itself was not aliased by the mutation above.
        self.assertEqual(snap['large_change_details'][0]['amount'], 200_000)

    def test_trailing_flat_stretch_after_the_cutoff_is_trimmed(self):
        balance = self.balance()
        self.assertTrue(balance.trim_after_active(150.0))
        self.assertEqual(balance.end_active, 150.0)
        self.assertEqual(balance.checkpoints, [(0.0, 1_000_000), (100.0, 1_200_000), (150.0, 1_200_000)])
        self.assertEqual(balance.measured_seconds(), 150.0)
        self.assertFalse(balance.trim_after_active(150.0))

    def test_a_change_after_the_cutoff_is_kept_as_observed(self):
        balance = self.balance()
        balance.observe(900_000, threshold=100_000, active_seconds=800.0)
        before = list(balance.checkpoints)
        self.assertFalse(balance.trim_after_active(150.0))
        self.assertEqual(balance.checkpoints, before)
        self.assertEqual(balance.end_active, 800.0)

    def test_clamp_never_goes_below_the_seed(self):
        balance = meso.SessionMeso()
        balance.seed(1_000_000, (1, '', 20), 10.0, active_seconds=300.0)
        balance._record_checkpoint(900.0, 1_000_000)
        self.assertTrue(balance.trim_after_active(100.0))
        self.assertEqual(balance.end_active, 300.0)


class FinishMeasurementMesoTests(ControllerCase):
    def add_afk_meso(self, session):
        for value, active in ((1_000_000, 0.0), (1_200_000, 100.0), (1_200_000, 400.0), (1_200_000, 700.0)):
            session.meso.observe(value, threshold=100_000, active_seconds=active)

    def test_failed_final_save_restores_meso_and_dirty_flag(self):
        c = self.c
        session = self.running_hunt()
        self.add_afk_meso(session)
        session.meso_dirty = False
        before, complete = copy.deepcopy(session.meso.as_dict()), session.meso.complete
        with patch.object(c, 'save_observation', side_effect=OSError('disk full')):
            self.assertFalse(c.finish_measurement('자동 종료', ended_at=session.started + 150.0, trim_trailing=True))
        self.assertEqual(session.meso.as_dict(), before)
        self.assertEqual(session.meso.complete, complete)
        self.assertEqual(session.meso.end_active, 700.0)
        self.assertFalse(session.meso_dirty)

    def test_afk_auto_end_trims_meso_and_refreshes_display_after_saving(self):
        c = self.c
        session = self.running_hunt()
        self.add_afk_meso(session)
        ended_seen = []
        with patch.object(c, 'update_meso_display', side_effect=lambda now: ended_seen.append(session.ended)):
            self.assertTrue(c.finish_measurement('자동 종료', ended_at=session.started + 150.0, trim_trailing=True))
        self.assertEqual(session.meso.end_active, 150.0)
        self.assertEqual(session.meso.checkpoints[-1], (150.0, 1_200_000))
        self.assertTrue(session.meso.complete)
        self.assertIsNotNone(ended_seen[-1])  # the final refresh happens after the record was saved


# ---- #3: libX11 error handler lifetime and independent release ----

class GameFocusErrorHandlerTests(unittest.TestCase):
    def library(self, display):
        lib = MagicMock()
        lib.XSetErrorHandler.return_value = 1234
        lib.XOpenDisplay.return_value = display
        return lib

    def test_handler_is_module_level_and_restored_on_close(self):
        lib = self.library(99)
        with patch.object(linux_repeat_core.C, 'CDLL', return_value=lib):
            focus = linux_repeat_core.GameFocus()
        self.assertIs(lib.XSetErrorHandler.call_args_list[0].args[0], linux_repeat_core._X11_IGNORE_ERROR)
        self.assertEqual(lib.XSetErrorHandler.restype, linux_repeat_core.C.c_void_p)
        focus.close()
        lib.XCloseDisplay.assert_called_once_with(99)
        self.assertEqual(lib.XSetErrorHandler.call_args_list[-1].args[0], 1234)
        focus.close()
        self.assertEqual(lib.XSetErrorHandler.call_count, 2)

    def test_failed_open_restores_the_previous_handler(self):
        lib = self.library(0)
        with patch.object(linux_repeat_core.C, 'CDLL', return_value=lib), self.assertRaises(RuntimeError):
            linux_repeat_core.GameFocus()
        self.assertEqual(lib.XSetErrorHandler.call_args_list[-1].args[0], 1234)


class LinuxBridgeReleaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = app()

    def test_one_failing_close_never_skips_the_display_or_lock(self):
        with tempfile.TemporaryDirectory() as folder:
            bridge = linux_key_repeat.KeyRepeatBridge(folder)
            engine, keyboards, output, focus, lock = Mock(), Mock(), Mock(), Mock(), Mock()
            engine.stop.side_effect = RuntimeError('engine')
            keyboards.close.side_effect = OSError('keyboards')
            output.close.side_effect = OSError('output')
            bridge.engine, bridge.keyboards, bridge.output, bridge.focus, bridge.lock = (
                engine, keyboards, output, focus, lock)
            bridge.release()
        engine.stop.assert_called_once_with(disable=True)
        keyboards.close.assert_called_once()
        output.close.assert_called_once()
        focus.close.assert_called_once()
        lock.close.assert_called_once()
        self.assertEqual((bridge.engine, bridge.keyboards, bridge.output, bridge.focus, bridge.lock),
                         (None, None, None, None, None))


# ---- #5: apply_meso_results after finishing must not flip the finished balance ----

class PostFinishSourceTests(ControllerCase):
    def test_poll_after_finish_keeps_the_finished_meso_source(self):
        c = self.c
        old = c.generation
        c.session.meso.source = (old, '본캐', 20)
        c.running = False
        c.generation = old + 1
        c.apply_meso_results(100.0)
        self.assertFalse(c.session.meso.source_changed)

    def test_running_generation_change_still_flips_the_source(self):
        c = self.c
        c.running = True
        c.session.meso.source = (c.generation - 1, '본캐', 20)
        c.apply_meso_results(100.0)
        self.assertTrue(c.session.meso.source_changed)


# ---- #6: seeded balance + already-open inventory must not fabricate a record ----

class SeedOpeningTests(unittest.TestCase):
    def test_already_open_inventory_at_the_seed_is_not_a_second_reading(self):
        balance = meso.SessionMeso()
        source = (1, '', 20)
        balance.seed(1_000_000, source, 10.0, opening=0, active_seconds=0.0)
        self.assertFalse(balance.sample(1_000_000, source, 11.0, 2, None, 500_000, active_seconds=0.0))
        self.assertEqual(balance.readings, 1)
        self.assertIsNone(balance.observed_delta())
        # A real reopening later in the hunt still confirms the balance.
        self.assertTrue(balance.sample(1_000_000, source, 40.0, 3, None, 500_000, active_seconds=30.0))
        self.assertEqual(balance.readings, 2)

    def test_measured_seconds_never_falls_back_when_the_span_is_empty(self):
        balance = meso.SessionMeso()
        balance.observe(1_000_000, active_seconds=0.0)
        balance.observe(1_000_000, active_seconds=0.0)
        self.assertIsNone(balance.measured_seconds(fallback_active=600.0))
        self.assertFalse(balance.rate(fallback_active=600.0)['ready'])
        self.assertEqual(meso.SessionMeso().measured_seconds(fallback_active=600.0), 600.0)


class SeedFromIdleTests(ControllerCase):
    def test_seed_keeps_the_open_inventory_and_its_opening(self):
        c = self.c
        c.running = True
        c.session = tracker.Session(level=162)
        c.session.meso_start_at = 100.0
        c.idle_meso = (99.0, 20, '', 1_000_000)
        c.meso_visible, c.meso_opening = True, 3
        self.assertTrue(c.seed_meso_from_idle(c.generation, 20, 100.0))
        self.assertTrue(c.meso_visible)
        self.assertEqual(c.session.meso.opening, 3)
        for stamp in (101.0, 103.0):
            c.meso_results.put((c.generation, 20, stamp, '', 1_000_000))
            c.apply_meso_results(stamp)
        self.assertEqual(c.meso_opening, 3)
        self.assertEqual(c.session.meso.readings, 1)
        self.assertIsNone(c.session.meso.observed_delta())


# ---- #7: nickname registration and stale current_character must not abort meso ----

class CharacterCorrectionTests(ControllerCase):
    def test_registered_nickname_replaces_an_ocr_conflict_without_aborting_meso(self):
        c = self.c
        session = self.running_hunt()
        session.character_name, session.character_conflict = '오독', True
        session.meso.source = c.meso_source = (c.generation, '오독', 20)
        session.meso.source_changed = True
        c.set_detected_character((None, '진짜'), corrected=True)
        self.assertEqual(session.character_name, '진짜')
        self.assertFalse(session.character_conflict)
        self.assertEqual(session.meso.source, (c.generation, '진짜', 20))
        self.assertEqual(c.meso_source, (c.generation, '진짜', 20))
        self.assertFalse(session.meso.source_changed)
        c.apply_meso_results(10.0)
        self.assertFalse(session.meso.source_changed)

    def test_corrected_name_keeps_a_real_window_change(self):
        c = self.c
        session = self.running_hunt()
        session.meso.source = (c.generation, '오독', 20)
        c.meso_source = (c.generation, '오독', 21)
        session.meso.source_changed = True
        c.set_detected_character((None, '진짜'), corrected=True)
        self.assertTrue(session.meso.source_changed)

    def test_first_hud_nickname_retags_readings_taken_under_a_stale_character(self):
        c = self.c
        session = self.running_hunt()
        c.auto_hud, c.current_character = True, '옛캐'
        session.meso.source = c.meso_source = (c.generation, '옛캐', 20)
        c.set_detected_character((None, '새캐'))
        self.assertEqual(session.character_name, '새캐')
        self.assertEqual(session.meso.source, (c.generation, '새캐', 20))
        c.apply_meso_results(10.0)
        self.assertFalse(session.meso.source_changed)

    def test_register_nickname_marks_the_name_as_a_correction(self):
        c = self.c
        c.character_source = (c.generation, 20)
        c.nickname_sample = (c.character_source, c._monotonic(), 'k1')
        with patch('controller_menus.QInputDialog.getText', return_value=('새캐', True)), \
                patch.object(c, 'set_detected_character') as detected:
            c.register_nickname()
        detected.assert_called_once_with((None, '새캐'), corrected=True)


# ---- #8: a failed inventory question must not wedge locate_inventory ----

class InventoryRetryTests(ControllerCase):
    def test_is_busy_tracks_the_question_in_flight(self):
        started = []
        arbiter = jev.Arbiter(cooldown=0, runner=started.append)
        self.assertTrue(arbiter.submit('a', lambda: 1))
        self.assertTrue(arbiter.is_busy('a'))
        self.assertFalse(arbiter.is_busy('b'))
        started.pop()()
        self.assertFalse(arbiter.is_busy('a'))

    def test_unavailable_answer_is_asked_again_after_the_cooldown(self):
        c = self.c
        c.jev_enabled = True
        clock = [0.0]
        c.jev_arbiter = jev.Arbiter(lambda: True, cooldown=0, clock=lambda: clock[0], runner=lambda work: work())
        frame = Image.new('RGB', (100, 60))
        source = (c.generation, 7)
        with patch('jev_assist.ask_inventory', side_effect=[jev.Unavailable('offline'), 'br']) as ask:
            c.locate_inventory(source, 0.0, frame)
            c.locate_inventory(source, 7.0, frame)       # asks; the request fails
            c.locate_inventory(source, 9.0, frame)       # arbiter cooldown refuses the retry
            self.assertEqual(ask.call_count, 1)
            clock[0] = jev.RETRY_SECONDS + 1
            c.locate_inventory(source, 70.0, frame)      # retried instead of waiting forever
            c.locate_inventory(source, 71.0, frame)
        self.assertEqual(ask.call_count, 2)
        self.assertEqual(c.meso_reader.hint, jev_assist.quadrant_region('br'))


# ---- #9: buff answers scoped per hunt, template-aware scale lock, JEV off means no JEV ----

class RecordingArbiter:
    def __init__(self):
        self.asked, self.submitted = [], []

    def answer(self, key):
        self.asked.append(key)
        return False, None

    def submit(self, key, question, **_):
        self.submitted.append(key)
        return True


class BuffScopeTests(ControllerCase):
    def test_jev_off_skips_nickname_and_buff_questions(self):
        c = self.c
        c.jev_enabled = False
        c.jev_arbiter = Mock()
        frame = Image.new('RGB', (400, 300))
        self.assertIsNone(c.jev_nickname(frame, (0, 0, .1, .1), 'classic', 'k1'))
        readings = {'coupon': 'unknown'}
        result = c.jev_buff_readings(frame, 10.0, readings, scope=('g', 20, 1))
        self.assertEqual(result, readings)
        self.assertIsNot(result, readings)
        c.jev_arbiter.answer.assert_not_called()
        c.jev_arbiter.submit.assert_not_called()

    def test_buff_questions_carry_the_scope(self):
        c = self.c
        c.jev_enabled = True
        c.jev_arbiter = arbiter = RecordingArbiter()
        frame = Image.new('RGB', (400, 300))
        bucket = int(10.0 // jev_assist.BUFF_SECONDS)
        c.jev_buff_readings(frame, 10.0, {'coupon': 'unknown'}, scope=('g', 20, 1))
        self.assertEqual(arbiter.submitted, [('buff', ('g', 20, 1), 'coupon', bucket)])
        self.assertTrue(all(key[1] == ('g', 20, 1) for key in arbiter.asked))
        c.jev_buff_readings(frame, 10.0, {'coupon': 'unknown', 'holy_symbol': 'unknown'})
        default = (c.generation, c.buff_revision)
        self.assertEqual(arbiter.submitted[-1], ('buff-batch', default, ('coupon', 'holy_symbol'), bucket))

    def test_answer_from_another_hunt_is_not_reused(self):
        c = self.c
        c.jev_enabled = True
        frame = Image.new('RGB', (400, 300))
        bucket = int(10.0 // jev_assist.BUFF_SECONDS)
        c.jev_arbiter.answers[('buff', ('old', 20, 1), 'coupon', bucket)] = 'active'
        with patch.object(c.jev_arbiter, 'submit', return_value=True):
            self.assertEqual(c.jev_buff_readings(frame, 10.0, {'coupon': 'unknown'},
                                                 scope=('old', 20, 1))['coupon'], 'active')
            self.assertEqual(c.jev_buff_readings(frame, 10.0, {'coupon': 'unknown'},
                                                 scope=('new', 20, 1))['coupon'], 'unknown')

    def test_hunt_probe_passes_its_scope_and_keeps_frames_private(self):
        c = self.c
        c.jev_enabled, c.jev_full_screen = True, False
        c.buff_has_templates = True
        c.buff_detector = Mock(read=Mock(return_value={'coupon': 'unknown'}))
        c.jev_frames = Mock()
        frame = Image.new('RGB', (400, 300))
        with patch.object(c, 'jev_buff_readings', return_value={}) as readings:
            c.hunt_activity_lock.acquire()
            c.read_hunt_activity(c.generation, 5.0, frame, 20, None, 'classic')
        self.assertEqual(readings.call_args.kwargs['scope'], (c.generation, 20, c.buff_revision))
        c.jev_frames.remember.assert_not_called()


class BuffTemplateStampTests(unittest.TestCase):
    def test_reregistered_icon_drops_the_learned_scale(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            icon = Image.new('RGB', (37, 37), (37, 61, 79))
            draw = ImageDraw.Draw(icon)
            draw.ellipse((4, 4, 28, 20), fill=(242, 40, 13))
            draw.line((7, 21, 27, 6), fill=(51, 234, 157), width=4)
            source = root/'icon.png'
            icon.save(source)
            exp_buffs.register(root, 'coupon', source)
            textured = Image.new('RGB', (1050, 750), (30, 50, 70))
            td = ImageDraw.Draw(textured)
            for x in range(440, 1040, 20):
                td.rectangle((x, 45, x + 10, 195), fill=(80, 120, 160))
            with_buff = textured.copy()
            with_buff.paste(icon, (982, 88))
            detector = exp_buffs.Detector()
            self.assertEqual(detector.read(with_buff, root)['coupon'], 'active')
            self.assertIn(('coupon', with_buff.size), detector.locked_scales)
            path = exp_buffs.template_path(root, 'coupon')
            stamp = path.stat().st_mtime_ns
            os.utime(path, ns=(stamp + 5_000_000_000, stamp + 5_000_000_000))
            self.assertEqual(detector.read(textured, root)['coupon'], 'inactive')
            self.assertNotIn(('coupon', with_buff.size), detector.locked_scales)
            self.assertEqual(detector._template_stamps['coupon'], stamp + 5_000_000_000)


# ---- #10: renaming re-derives inherited names ----

def history_row(session_id, started, character, **levels):
    row = dict(session_id=session_id, started=started, level=122, active=600, idle=0,
               character_name=character, exp_buff_intervals={}, gained=6000, per_minute=600,
               rate_gain=6000, rate_seconds=600, gap=0, gap_gain=0, blocked=False, stop_reason='',
               changes=[], suspect_jump=False, start_level=None, end_level=None,
               start_exp_raw=None, end_exp_raw=None)
    row.update(levels)
    return row


class RenameInheritanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = app()

    def setUp(self):
        self.base = tempfile.TemporaryDirectory()
        self.addCleanup(self.base.cleanup)
        (Path(self.base.name)/'records').mkdir()
        patcher = patch.object(tracker, 'BASE', Path(self.base.name))
        patcher.start(); self.addCleanup(patcher.stop)
        rows = [history_row('20261118-200000-1', datetime(2026, 11, 18, 20, 0), '곰곰스렁',
                            start_level=122, start_exp_raw=1_000, end_level=122, end_exp_raw=50_000),
                history_row('20261118-210000-2', datetime(2026, 11, 18, 21, 0), None,
                            start_level=122, start_exp_raw=50_500, end_level=122, end_exp_raw=90_000)]

        def collect(base=None):
            names = record_history.load_character_names(base)
            fresh = [dict(row) for row in rows]
            for row in fresh:
                row['detected_character'] = row['character_name']
                row['character_name'] = names.get(row['session_id'], row['character_name'])
                row['memo'] = ''
            return record_history.inherit_characters(fresh)
        patcher = patch.object(record_history, 'collect', collect)
        patcher.start(); self.addCleanup(patcher.stop)
        from types import SimpleNamespace
        self.dialog = record_history.build_dialog(
            SimpleNamespace(window=None, session=SimpleNamespace(character_name=None)))
        self.addCleanup(self.dialog.close)
        from PySide6.QtWidgets import QTableWidget
        self.table = self.dialog.findChild(QTableWidget, 'records')

    def cell(self, session_id):
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 1)
            if item.data(Qt.ItemDataRole.UserRole) == session_id:
                return item
        raise AssertionError(session_id)

    def test_renaming_the_source_record_renames_its_inherited_follower(self):
        self.assertEqual(self.cell('20261118-210000-2').text(), '곰곰스렁')
        self.cell('20261118-200000-1').setText('새이름')
        for _ in range(3):
            self.app.processEvents()
        self.assertEqual(record_history.load_character_names(), {'20261118-200000-1': '새이름'})
        self.assertEqual(self.cell('20261118-210000-2').text(), '새이름')


# ---- #14: seamless-update repeat resume waits for the helper's first status ----

class MacRepeatResumeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = app()

    def setUp(self):
        from key_repeat import KeyRepeatBridge
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        helper = Path(self.temp.name)/'KeyRepeatHelper'
        helper.write_text('')
        self.bridge = KeyRepeatBridge(self.temp.name, helper_path=helper)
        self.addCleanup(self.bridge.shutdown)
        self.sent = []
        self.bridge.send = lambda command, **values: self.sent.append((command, values)) or True
        self.bridge.process.start = Mock()
        self.output = []
        self.bridge.process.readAllStandardOutput = lambda: self.output.pop(0)

    def status(self, **values):
        state = dict(type='status', enabled=False, active=False, accessibility=True, inputMonitoring=True,
                     legacyRunning=False, status='준비', error='')
        state.update(values)
        self.output.append((json.dumps(state)+'\n').encode())
        self.bridge._read()

    def enabled_requests(self):
        return [values for command, values in self.sent if command == 'configure' and values.get('enabled')]

    def test_resume_waits_for_the_first_status_and_fires_once(self):
        self.bridge.start(resume_enabled=True)
        self.bridge.process.start.assert_called_once()
        self.status()                      # stale output before the helper started: not armed yet
        self.assertEqual(self.enabled_requests(), [])
        self.bridge._started()
        self.status()
        self.assertEqual(len(self.enabled_requests()), 1)
        self.status()
        self.assertEqual(len(self.enabled_requests()), 1)

    def test_resume_is_dropped_without_permissions(self):
        self.bridge.start(resume_enabled=True)
        self.bridge._started()
        self.status(inputMonitoring=False)
        self.status()
        self.assertEqual(self.enabled_requests(), [])

    def test_plain_start_never_enables(self):
        self.bridge.start()
        self.bridge._started()
        self.status()
        self.assertEqual(self.enabled_requests(), [])


class LinuxRepeatResumeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = app()

    def test_start_can_resume_repeat(self):
        with tempfile.TemporaryDirectory() as folder:
            bridge = linux_key_repeat.KeyRepeatBridge(folder)
            with patch.object(bridge, 'set_enabled') as enabled:
                bridge.start()
                enabled.assert_not_called()
                bridge.start(resume_enabled=True)
            enabled.assert_called_once_with(True)


class ControllerRepeatResumeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = app()

    def launch(self, start):
        from mac_app import Controller
        import key_repeat
        with tempfile.TemporaryDirectory() as tmp, patch.object(tracker, 'BASE', Path(tmp)), \
                patch.object(key_repeat.KeyRepeatBridge, 'start', start), \
                patch.object(key_repeat.KeyRepeatBridge, 'set_enabled') as enabled, \
                patch.object(Controller, 'resume_handoff', return_value=True):
            (Path(tmp)/'pending-update.json').write_text(json.dumps({'repeat_enabled': True}), encoding='utf-8')
            c = Controller(self.app, start_worker=False, restore=True, start_repeat=True)
            try:
                c.timer.stop()
                for _ in range(3):
                    self.app.processEvents()
            finally:
                c.key_repeat.shutdown(); c.start_captures.close(); c.window.hide(); c.window.deleteLater()
                self.app.processEvents()
        return enabled

    def test_resume_is_handed_to_start(self):
        calls = []
        enabled = self.launch(lambda bridge, **kwargs: calls.append(kwargs))
        self.assertEqual(calls, [{'resume_enabled': True}])
        enabled.assert_not_called()

    def test_old_start_signature_still_resumes(self):
        calls = []

        def start(bridge):
            calls.append('start')
        enabled = self.launch(start)
        self.assertEqual(calls, ['start'])
        enabled.assert_called_once_with(True)


# ---- #15: a focus loss inside press() must not leave a stuck key-down ----

class FocusRaceTests(unittest.TestCase):
    def test_focus_lost_during_press_injects_nothing(self):
        answers = iter([True, False])
        output = Mock()
        repeater = linux_key_repeat.ConfiguredRepeater(output, lambda: next(answers, False),
                                                       dict(linux_key_repeat.DEFAULT_SETTINGS))
        self.assertFalse(repeater.press('kbd'))
        output.write.assert_not_called()
        self.assertFalse(repeater.states[linux_key_repeat.E.KEY_A].down)

    def test_core_press_reports_the_dropped_hold(self):
        answers = iter([True, False])
        repeater = linux_repeat_core.Repeater(Mock(), lambda: next(answers, False))
        self.assertFalse(repeater.press('kbd'))
        self.assertFalse(repeater.running)

    def test_focused_press_still_presses(self):
        output = Mock()
        repeater = linux_key_repeat.ConfiguredRepeater(output, lambda: True, dict(linux_key_repeat.DEFAULT_SETTINGS))
        self.assertTrue(repeater.press('kbd'))
        self.assertTrue(repeater.states[linux_key_repeat.E.KEY_A].down)


# ---- #21: full-screen frames stay private and per session ----

class JevFramePrivacyTests(ControllerCase):
    def remember(self):
        self.c.jev_frames.remember(1.0, Image.new('RGB', (64, 48)), force=True)
        self.assertIsNotNone(self.c.jev_frames.latest())

    def test_turning_jev_or_full_screen_off_clears_frames(self):
        c = self.c
        self.remember()
        c.toggle_jev(False)
        self.assertIsNone(c.jev_frames.latest())
        c.toggle_jev(True)
        self.remember()
        c.set_jev_full_screen(False)
        self.assertIsNone(c.jev_frames.latest())

    def test_change_prompts_keep_local_hints_but_skip_full_screen_jev(self):
        c = self.c
        c.jev_enabled, c.jev_full_screen = True, False
        c.running = True
        c.session = hunted_session()
        c.jev_frames = Mock()
        c.session.exp_buff_intervals = {'coupon': [(60.0, 300.0)]}
        self.assertEqual(c.change_suggestion({'minute': 1}), '경험치 버프 변화')
        self.assertIsNone(c.change_suggestion({'minute': 9}))
        c.meso_change_stamps = {(c.session.session_id, 0): 50.0}
        with patch.object(c.session.potions, 'has_restock_near', return_value=True):
            self.assertEqual(c.meso_change_suggestion(0, -100_000), '물약 구매')
        self.assertIsNone(c.meso_change_suggestion(1, 300_000))
        c.jev_frames.before.assert_not_called()
        c.jev_frames.latest.assert_not_called()

    def test_finishing_or_resetting_the_session_clears_frames(self):
        c = self.c
        c.running = True
        c.session = hunted_session()
        self.remember()
        self.assertTrue(c.finish_measurement('사용자 정지'))
        self.assertIsNone(c.jev_frames.latest())
        self.remember()
        self.assertTrue(c.reset())
        self.assertIsNone(c.jev_frames.latest())

    def test_failed_save_keeps_frames_for_the_still_open_record(self):
        c = self.c
        c.running = True
        c.session = hunted_session()
        self.remember()
        with patch.object(c, 'save_observation', side_effect=OSError('disk full')):
            self.assertFalse(c.finish_measurement('사용자 정지'))
        self.assertIsNotNone(c.jev_frames.latest())


# ---- #22: window-selection dialogs are released when closed ----

class WindowSelectionLifetimeTests(ControllerCase):
    def present(self):
        c = self.c
        with patch.object(c, 'native_overlay'):
            c.present_window_selection(c.selection_generation, Image.new('RGB', (320, 180)))
        return c.overlays[-1]

    def flush_deletes(self):
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def test_closed_dialog_drops_its_image_and_leaves_the_overlay_list(self):
        dialog = self.present()
        self.assertTrue(dialog.testAttribute(Qt.WidgetAttribute.WA_DeleteOnClose))
        destroyed = []
        dialog.destroyed.connect(lambda *_: destroyed.append(True))
        dialog.close()
        self.assertIsNone(dialog.image)
        self.assertEqual(self.c.overlays, [])
        self.flush_deletes()
        self.assertEqual(destroyed, [True])

    def test_cancel_selection_closes_and_survives_an_already_deleted_dialog(self):
        dialog = self.present()
        gone = Mock(close=Mock(side_effect=RuntimeError('Internal C++ object already deleted.')))
        self.c.overlays.append(gone)
        destroyed = []
        dialog.destroyed.connect(lambda *_: destroyed.append(True))
        self.c.cancel_selection()
        self.assertEqual(self.c.overlays, [])
        self.flush_deletes()
        self.assertEqual(destroyed, [True])


if __name__ == '__main__':
    unittest.main()
