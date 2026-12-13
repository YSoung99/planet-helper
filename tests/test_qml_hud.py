import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

ROOT = Path(__file__).resolve().parent.parent
QML_DIR = ROOT / 'qml_proto'
if str(QML_DIR) not in sys.path:
    sys.path.insert(0, str(QML_DIR))

from hypothesis import example, given, settings, strategies as st
from PySide6.QtCore import QElapsedTimer, QObject, QPointF, QUrl, Qt
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication


def _find(root, name):
    return root.findChild(QObject, name)


class QmlHudStaleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(['test'])
        from run_compact import HudModel

        cls.HudModel = HudModel

    def _load(self, *, compact=False):
        model = self.HudModel()
        model.set(
            running=True,
            average='6,410,001',
            recentSix='2,215',
            recentFull='22,155,120',
            recentProjected=True,
            minuteGain='6,200,000',
            threeMinuteAverage='6,300,000',
            totalExp='253,891,471',
            eta='1시간 14분',
            etaDetail='· 16:17쯤 · 시간당 5.00억',
        )
        engine = QQmlApplicationEngine()
        engine.rootContext().setContextProperty('hud', model)
        engine.rootContext().setContextProperty('variant', 'rail')
        engine.setInitialProperties({'compact': compact})
        engine.load(QUrl.fromLocalFile(str(QML_DIR / 'CompactHud.qml')))
        self.assertTrue(engine.rootObjects(), 'CompactHud.qml failed to load')
        win = engine.rootObjects()[0]
        return engine, win, model

    def test_compact_stale_labels_and_dimmed_color(self):
        engine, win, model = self._load(compact=True)
        try:
            avg_lbl = _find(win, 'compactAverageLabel')
            avg_val = _find(win, 'compactAverageValue')
            rec_lbl = _find(win, 'compactRecentLabel')
            rec_val = _find(win, 'compactRecentValue')
            eta_txt = _find(win, 'compactEta')
            self.assertIsNotNone(avg_lbl)
            self.assertEqual(avg_lbl.property('text'), '분당 평균')
            self.assertEqual(rec_lbl.property('text'), '6분 예상')
            self.assertEqual(eta_txt.property('text'), '1시간 14분')

            model.set(staleAge=12)
            self.assertEqual(avg_lbl.property('text'), '분당 평균 · 마지막 값')
            self.assertEqual(rec_lbl.property('text'), '6분 예상 · 마지막 값')
            self.assertEqual(eta_txt.property('text'), '1시간 14분 · 마지막')
            self.assertEqual(avg_val.property('color').name().lower(), model.DARK['sub'])
            self.assertEqual(rec_val.property('color').name().lower(), model.DARK['sub'])

            model.set(recentProjected=False, eta='—')
            self.assertEqual(rec_lbl.property('text'), '최근 6분 · 마지막 값')
            self.assertEqual(eta_txt.property('text'), '예상 보류')
        finally:
            del win, engine

    def test_footer_actions_stay_inside_hud_and_clear_mode_button(self):
        for compact, field, value, action_name in (
            (True, "recentAvailable", True, "compactRecent"),
            (False, "mesoPrompt", "분류 대기", "classifyMeso"),
        ):
            with self.subTest(compact=compact):
                engine, win, model = self._load(compact=compact)
                try:
                    model.set(**{field: value})
                    action = _find(win, action_name)
                    mode = _find(win, "displayMode")
                    self.assertTrue(action.isVisible())
                    action.parentItem().forceLayout()
                    self.app.processEvents()
                    action_end = action.mapToScene(QPointF(action.width(), action.height()))
                    mode_start = mode.mapToScene(QPointF())
                    self.assertLessEqual(action_end.x(), mode_start.x())
                    self.assertLessEqual(action_end.y(), win.height())
                finally:
                    del win, engine

    def test_wide_layout_keeps_details_and_survives_folding(self):
        engine, win, model = self._load()
        model.set(mesoRate="시간당 +180만")
        initial = win.size()
        for width in (1200, 1100):
            win.setProperty('wideWidth', width)
            _find(win, 'wideMode').clicked.emit()
            self.app.processEvents()
            self.assertEqual(win.width(), width)
            self.assertLessEqual(win.height(), 206 if width == 1200 else 242)
            self.assertLess(win.height(), initial.height())
            for name in ('detailedMinuteGain', 'detailedThreeMinuteAverage', 'detailedMesoRate'):
                item = _find(win, name)
                self.assertTrue(item.isVisible(), (name, width))
                self.assertGreater(item.mapToScene(QPointF()).x(), width / 2)
            _find(win, 'displayMode').clicked.emit()
            self.assertFalse(_find(win, 'wideMode').isVisible())
            self.assertEqual(win.width(), 334)
            QTest.qWait(10)
            _find(win, 'displayMode').clicked.emit()
            self.assertEqual(win.width(), width)
            model.set(mesoPrompt='분류 대기')
            action = _find(win, 'classifyMeso')
            action.parentItem().forceLayout()
            self.app.processEvents()
            self.assertLessEqual(action.mapToScene(QPointF(action.width(), action.height())).y(), win.height())
            model.set(mesoPrompt='')
            _find(win, 'wideMode').clicked.emit()
            self.app.processEvents()
            self.assertEqual(win.size(), initial)
        del win, engine

    def test_detailed_footer_growth_keeps_window_on_screen(self):
        from run_compact import show_hud

        model = self.HudModel()
        args = SimpleNamespace(
            compact=False, demo=False, extra_chips=False, maxwidth=False,
            pos=None, running=False, seconds=0, shot=None, variant=None,
        )

        existing_windows = self.app.topLevelWindows()

        def exercise_visible_window():
            win = next(window for window in self.app.topLevelWindows()
                       if window not in existing_windows and window.isVisible())
            area = win.screen().availableGeometry()
            original_height = win.height()
            win.setPosition(area.left(), area.bottom() - original_height + 1)
            model.set(
                mesoPrompt="분류 대기",
                potionCards=[
                    {"name": "HP 물약", "icon": "", "count": "1,240", "detail": "사용 33개", "low": False},
                ],
            )
            wait = QElapsedTimer()
            wait.start()
            while wait.elapsed() < 1000:
                if win.height() > original_height and win.y() + win.height() - 1 == area.bottom():
                    break
                QTest.qWait(10)
            self.assertGreater(win.height(), original_height)
            self.assertEqual(win.y() + win.height() - 1, area.bottom())
            win.close()
            return 0

        with patch.object(self.app, "exec", side_effect=exercise_visible_window):
            self.assertEqual(show_hud(self.app, model, args), 0)

    def test_detailed_stale_labels_and_detail_rows(self):
        engine, win, model = self._load(compact=False)
        try:
            avg = _find(win, 'detailedAverage')
            rec = _find(win, 'detailedRecent')
            eta = _find(win, 'detailedEta')
            eta_detail = _find(win, 'detailedEtaDetail')
            min_gain = _find(win, 'detailedMinuteGain')
            three_avg = _find(win, 'detailedThreeMinuteAverage')
            self.assertIsNotNone(min_gain)
            self.assertIsNotNone(three_avg)

            self.assertEqual(avg.property('label'), '누적 분당 평균')
            self.assertEqual(rec.property('label'), '6분 예상')
            self.assertEqual(min_gain.property('label'), '직전 1분 획득')
            self.assertEqual(three_avg.property('label'), '최근 3분 분당 평균')
            self.assertEqual(min_gain.property('ink').name().lower(), model.DARK['text'])

            self.assertEqual(eta.property('text'), '레벨업까지 1시간 14분')
            self.assertTrue(eta_detail.isVisible())
            self.assertEqual(eta_detail.property('text'), model.etaDetail)

            model.set(minuteGainHeld=True, minuteGainTip='사냥 시간 1분~2분 획득량')
            self.assertEqual(min_gain.property('label'), '직전 1분 획득 · 마지막 값')
            self.assertEqual(min_gain.property('value'), '6,200,000')
            self.assertEqual(min_gain.property('detail'), model.minuteGainTip)
            model.set(minuteGainHeld=False)

            model.set(staleAge=9)
            self.assertFalse(eta_detail.isVisible())
            self.assertEqual(avg.property('label'), '분당 평균 · 마지막 값')
            self.assertEqual(rec.property('label'), '6분 예상 · 마지막 값')
            self.assertEqual(eta.property('text'), '1시간 14분 · 마지막 예상')
            self.assertEqual(min_gain.property('label'), '직전 1분 획득 · 마지막 값')
            self.assertEqual(three_avg.property('label'), '최근 3분 분당 평균 · 마지막 값')
            self.assertEqual(avg.property('ink').name().lower(), model.DARK['sub'])
            self.assertEqual(rec.property('ink').name().lower(), model.DARK['sub'])
            self.assertEqual(min_gain.property('ink').name().lower(), model.DARK['sub'])
            self.assertEqual(three_avg.property('ink').name().lower(), model.DARK['sub'])

            model.set(eta='—')
            self.assertEqual(eta.property('text'), '레벨업 예상 보류')
        finally:
            del win, engine

    def test_partial_window_and_held_timestamps_in_both_views(self):
        for compact in (True, False):
            engine, win, model = self._load(compact=compact)
            try:
                prefix = 'compact' if compact else 'detailed'
                minute = _find(win, prefix + 'MinuteGain')
                rolling = _find(win, prefix + 'ThreeMinuteAverage')
                caption = 'caption' if compact else 'label'
                model.set(minuteGainAsOf='2:00', threeMinuteAsOf='2:08', threeMinutePeriod=129)
                self.assertIn('129초', rolling.property(caption))
                if not compact:
                    self.assertEqual(minute.property('stamp'), '2:00 확정')
                    self.assertEqual(rolling.property('stamp'), '2:08 기준')
                model.set(staleAge=10)
                self.assertTrue(minute.property('held'))
                self.assertTrue(rolling.property('held'))
                if not compact:
                    self.assertEqual(minute.property('stamp'), '2:00 마지막')
                    self.assertEqual(rolling.property('stamp'), '2:08 마지막')
                model.set(staleAge=0, minuteGainHeld=True, threeMinutePeriod=180)
                self.assertTrue(minute.property('held'))
                self.assertFalse(rolling.property('held'))
                self.assertIn('3분', rolling.property(caption))
            finally:
                del win, engine

    def test_clock_tick_does_not_recreate_potion_delegates_or_emit_unrelated_signals(self):
        engine, win, model = self._load(compact=False)
        try:
            model.set(
                huntTime='00:05:00',
                potionCards=[
                    {'name': 'HP 물약', 'icon': '', 'count': '120', 'detail': '사용 3개', 'low': False},
                    {'name': 'MP 물약', 'icon': '', 'count': '45', 'detail': '8분 남음', 'low': True},
                ],
                expBars=[{'height': 12, 'low': False, 'recent': True}],
            )
            self.app.processEvents()
            grid = _find(win, 'detailedPotionCards')
            self.assertIsNotNone(grid)
            before = [ch for ch in grid.childItems() if ch.metaObject().className().startswith('QQuickRectangle')]
            self.assertEqual(len(before), 2)

            counts = {
                name: 0 for name in (
                    'clockChanged', 'potionCardsChanged', 'expBarsChanged',
                    'expRatesChanged', 'levelChanged', 'preferencesChanged', 'skinChanged',
                )
            }
            for name in counts:
                getattr(model, name).connect(lambda n=name: counts.__setitem__(n, counts[n] + 1))

            model.set(huntTime='00:05:01')
            self.app.processEvents()
            after = [ch for ch in grid.childItems() if ch.metaObject().className().startswith('QQuickRectangle')]
            self.assertEqual(before, after)
            self.assertEqual(counts['clockChanged'], 1)
            for other in ('potionCardsChanged', 'expBarsChanged', 'expRatesChanged', 'levelChanged'):
                self.assertEqual(counts[other], 0)

            model.set_preferences(pinned=False)
            self.assertEqual(counts['preferencesChanged'], 1)
            self.assertEqual(counts['skinChanged'], 0)
            model.set_preferences(resolvedTheme='light')
            self.assertEqual(counts['preferencesChanged'], 2)
            self.assertEqual(counts['skinChanged'], 1)
        finally:
            del win, engine

    def test_inactive_view_and_tool_windows_are_lazily_loaded(self):
        engine, win, _ = self._load(compact=False)
        try:
            self.assertIsNone(_find(win, 'compactCard'))
            self.assertIsNone(_find(win, 'compactView').property('item'))
            for panel_name in ('hudSettings', 'hudHistory', 'hudAdvanced', 'hudRecognition'):
                self.assertIsNone(_find(win, panel_name))

            win.setProperty('compact', True)
            self.app.processEvents()
            self.assertIsNotNone(_find(win, 'compactCard'))
            self.assertIsNone(_find(win, 'detailedView').property('item'))
        finally:
            del win, engine

    def test_qml_files_do_not_use_multieffect(self):
        for qml_path in sorted(QML_DIR.glob('*.qml')):
            content = qml_path.read_text(encoding='utf-8')
            self.assertNotIn('QtQuick.Effects', content, msg=qml_path.name)
            self.assertNotIn('MultiEffect', content, msg=qml_path.name)

    def test_close_button_centers_over_rail_and_pill_highlight_stays_inside_caps(self):
        for compact, expected_rail_center in ((False, 32.0), (True, 27.0)):
            with self.subTest(compact=compact):
                engine, win, _ = self._load(compact=compact)
                try:
                    close = _find(win, 'close')
                    self.assertAlmostEqual(
                        close.property('x') + close.property('width') / 2.0,
                        expected_rail_center,
                        places=2,
                    )
                    measure = _find(win, 'compactMeasure' if compact else 'detailedMeasure')
                    bg = measure.property('background')
                    sheen = bg.childItems()[-1]
                    btn_h = float(measure.property('height'))
                    btn_w = float(measure.property('width'))
                    self.assertAlmostEqual(float(sheen.property('x')), btn_h / 2.0, places=2)
                    self.assertAlmostEqual(float(sheen.property('width')), max(0.0, btn_w - btn_h), places=2)
                finally:
                    del win, engine


class QmlLiveStatusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(['test'])

    def setUp(self):
        import tracker
        from live_hud import LiveHud
        from run_compact import HudModel

        data_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ))
        self.enterContext(patch.object(tracker, 'BASE', data_dir))
        self.model = HudModel()
        self.live = LiveHud(self.app, self.model, data_dir)
        self.c = self.live.controller
        self.c.timer.stop()
        self.addCleanup(self.live.dispose)
        self.addCleanup(setattr, self.c, 'running', False)

    @settings(max_examples=20, deadline=None)
    @given(st.integers(1, 999_999_999))
    @example(10_001)
    def test_goal_editor_keeps_every_exp_on_reopen(self, goal):
        with patch.object(self.c, 'save_config'):
            self.assertEqual(self.live.set_goal(str(goal), True), '')
            displayed = self.model.preferences['goal']
            self.assertEqual(self.live.set_goal(displayed, True), '')
            self.assertEqual(self.c.goal_alerts.default_goal, goal)

    def test_delayed_reading_preserves_rate_and_its_exact_window_until_recovery(self):
        self.c.running = True
        s = self.c.session
        s.accept((0, 0.), 0, baseline_verified=True)
        for t in range(1, 124):
            s.accept((100*t, round(100*t*100/s.total, 2)), t)

        def refresh(now):
            self.c.update_rate_display(now)
            self.c.update_completed_minute(now - s.started)
            with patch.object(self.c, '_monotonic', return_value=now):
                self.live.sync()
            return (self.model.threeMinuteAverage, self.model.threeMinutePeriod,
                    self.model.threeMinuteAsOf, self.model.threeMinuteTip)

        initial = refresh(123)
        self.assertEqual(initial[:3], ('6,000', 123, '2:02'))
        self.assertIn('2:02.000', initial[3])
        self.assertEqual((self.model.minuteGain, self.model.minuteGainAsOf), ('6,000', '2:00'))
        self.assertEqual(refresh(137), initial)
        self.assertEqual(self.model.staleAge, 14)
        s.accept(s.last, 138)
        self.assertEqual(refresh(138)[:3], ('관측 공백', 0, ''))
        self.assertEqual(self.model.staleAge, 0)

    def test_potion_card_preserves_usage_and_hides_unconfirmed_counts(self):
        session = self.c.session
        session.started = 0.0
        for stamp in range(0, 121, 10):
            session.potions.observe_live('HP', 72-stamp//10, 0, stamp, stamp, auto=False)
        card, = self.live.potion_cards(120)
        self.assertEqual(card['count'], '60')
        self.assertIn('사용 12개', card['detail'])
        self.assertTrue(card['low'])
        self.assertFalse(self.live.potion_cards(121)[0]['low'])
        session.potions.refresh_freshness(140, True)
        card, = self.live.potion_cards(140)
        self.assertEqual(card['count'], '확인 중')
        self.assertEqual(card['detail'], '사용 12개')
        self.assertFalse(card['low'])

    def test_idle_meso_and_potion_are_independent_of_exp(self):
        self.assertIsNone(self.c.session.last)
        self.c.idle_meso = (None, None, None, 12_345_678)
        self.c._refresh_compact_chips(100, '메소 잔액')
        self.c.potion_chip.setText('⚠ 엘릭서 2분')
        self.c.potion_chip.show()
        self.c.session.potions.observe('HP 물약', 12)
        self.c.session.potions.observe('MP 물약', 54)
        self.live.sync()

        self.assertEqual(self.model.observedExp, '')
        self.assertEqual(self.model.mesoChip, '메소 12,345,678')
        self.assertEqual(self.model.potionChip, '⚠ 엘릭서 2분')
        self.assertEqual([(item['name'], item['count']) for item in self.model.potionCards],
                         [('HP 물약', '12'), ('MP 물약', '54')])

    def test_six_minute_projection_and_save_warning_during_a_gap(self):
        self.c.running = True
        session = self.c.session
        session.started = 10
        session.last = (30_000_000, 6.4)
        session.samples.append((353, 30_000_000))
        self.c._six_projected = True
        self.c.compact_average.setText('6,000,000')
        self.c.six_heading.setText('6분 예상 · 5/6분')
        self.c.recent_six.setText('12.45억')
        self.c.recent_six.setToolTip('1,245,678,901 EXP · 사냥 5분 기준 예상치')
        with patch.object(self.c, '_monotonic', return_value=354):
            self.live.sync()
        self.assertTrue(self.model.recentProjected)
        self.assertIn('1,245,678,901 EXP', self.model.recentTip)

        self.c._six_projected = False
        self.c.compact_average.setText('인식 지연')
        self.c.six_heading.setText('최근 6분 획득')
        self.c.recent_six.setText('14.00억')
        self.c.save_warning = '자동 저장 실패 · CSV로 별도 보관'
        self.c.status.set('게임 창 캡처 실패 · 화면 기록 권한 확인')
        with patch.object(self.c, '_monotonic', return_value=365):
            self.live.sync()

        self.assertEqual(self.model.recentHeading, '6분 예상 · 5/6분')
        self.assertEqual(self.model.recentFull, '12.45억')
        self.assertEqual(self.model.average, '6,000,000')
        self.assertTrue(self.model.recentProjected)
        self.assertEqual(self.model.statusText, self.c.save_warning)
        self.assertEqual(self.model.statusTone, 'warn')
        self.assertIn('기록 공백 0:12', self.model.statusDetail)
        self.assertIn('화면 기록 권한', self.model.statusDetail)

        session.last_gap = (353, 373)
        session.samples.append((373, 30_000_000))
        self.c.compact_average.setText('6,100,000')
        self.c.six_badge.setText('▲ 12%')
        with patch.object(self.c, '_monotonic', return_value=373):
            self.live.sync()
        self.assertEqual(self.model.staleAge, 0)
        self.assertEqual(self.model.recentHeading, '6분 참고 · 공백 포함')
        self.assertEqual(self.model.recentFull, '14.00억')
        self.assertEqual(self.model.average, '6,100,000')
        self.assertEqual(self.model.deltaText, '')
        self.assertIn('참고값', self.model.recentTip)

        session.samples.append((734, 30_000_000))
        with patch.object(self.c, '_monotonic', return_value=734):
            self.live.sync()
        self.assertEqual(self.model.recentHeading, '최근 6분 획득')

    def test_eta_reacts_to_recent_pace_and_marks_cumulative_fallback(self):
        session = self.c.session
        session.rate_anchor = (0, 0)
        session.total = 147_000_000
        session.last = (57_000_000, 38.78)
        for stamp in range(0, 211, 5):
            exp = stamp * 400_000 if stamp <= 120 else 48_000_000 + (stamp - 120) * 100_000
            session.samples.append((stamp, exp))
        eta, detail = self.live.level_forecast(session, 210, 0)
        self.assertEqual(eta, '15분')
        self.assertIn('최근 90초 기준', detail)

        session.samples.extend((stamp, 57_000_000) for stamp in range(215, 301, 5))
        eta, detail = self.live.level_forecast(session, 300, 0)
        self.assertEqual((eta, detail), ('—', '최근 구간 EXP 증가 없음'))

        session.samples.append((320, 58_000_000))
        session.last = (58_000_000, 39.46)
        eta, detail = self.live.level_forecast(session, 320, 0)
        self.assertNotEqual(eta, '—')
        self.assertIn('누적 기준', detail)

    def test_memory_hygiene_and_adaptive_timer(self):
        from PIL import Image
        import auto_hud

        full_img = Image.new('RGB', (400, 200), (10, 20, 30))
        full_img.info.update(window_id=1, content_points=(400, 200))
        hud = auto_hud.Hud(
            170, (1000, 10.0),
            {'left': 0.1, 'top': 0.9, 'width': 0.3, 'height': 0.05, 'reference_aspect': 2.0},
            {'left': 0.02, 'top': 0.9, 'width': 0.05, 'height': 0.05, 'reference_aspect': 2.0},
            1, (400, 200), 'new',
        )
        client = SimpleNamespace(snapshot=lambda **_: full_img)
        locator = SimpleNamespace(locate=lambda img, **_: hud)
        clock_now = [10.0]
        auto_cap = auto_hud.AutomaticCapture(client, locator, clock=lambda: clock_now[0])
        with self.assertRaises(auto_hud.HudNotFound):
            auto_cap._rediscover(10.0, 170, False, False)
        clock_now[0] = 10.5
        with self.assertRaises(auto_hud.HudNotFound):
            auto_cap._rediscover(10.5, 170, False, False)
        clock_now[0] = 11.0
        img = auto_cap._rediscover(11.0, 170, False, False)
        self.assertIsNotNone(img)
        self.assertIsNone(auto_cap.last_full)

        self.c.jev_enabled = False
        self.c.meso_reader.read = lambda frame, stamp: 12345
        self.c.meso_capture_lock.acquire()
        self.c.read_meso_frame(self.c.generation, 100.0, full_img, 1, '')
        self.assertIsNone(getattr(self.c, '_last_meso_frame', None))
        queued = self.c.meso_results.get_nowait()
        self.assertIsNone(queued[5])

        self.assertEqual(self.c.timer.timerType(), Qt.TimerType.CoarseTimer)
        self.assertFalse(self.c.timer.isActive())
        self.live.sync()
        self.assertFalse(self.c.timer.isActive())

        self.c.timer.start(200)
        try:
            self.c.running = False
            self.c.session.ended = 1.0
            self.live.sync()
            self.assertEqual(self.c.timer.interval(), 1000)

            self.c.running = True
            self.live.sync()
            self.assertEqual(self.c.timer.interval(), 250)
        finally:
            self.c.timer.stop()

        self.model.backend = self.live
        self.live.history_rows = [{'session_id': 's1'}]
        self.model.releasePanelCache('history')
        self.assertIsNone(self.live.history_rows)


class QmlLinuxSupportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(['test'])

    def test_production_upgrade_uses_visible_window_for_quit_and_rollback(self):
        import json
        import tracker
        from live_hud import LiveHud
        from run_compact import HudModel

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(tracker, 'BASE', root))
        self.enterContext(patch.dict(os.environ))
        self.enterContext(patch('live_hud.production_channel', return_value=True))
        settings = root / 'settings.json'
        settings.write_text('{"position":[45,817],"compact":false,"wide":true,"theme":"light"}')
        trial = root / 'qml-window.json'
        trial.write_text('{"position":[1,2],"compact":false}')
        model = HudModel()
        live = LiveHud(self.app, model, root)
        model.backend = live
        live.controller.timer.stop()
        engine = QQmlApplicationEngine()
        try:
            self.assertEqual(live.window_state(), {'position': [45, 817], 'compact': False, 'wide': True})
            engine.rootContext().setContextProperty('hud', model)
            engine.rootContext().setContextProperty('variant', 'rail')
            engine.setInitialProperties({'compact': True})
            engine.load(QUrl.fromLocalFile(str(QML_DIR / 'CompactHud.qml')))
            window = engine.rootObjects()[0]
            live.attach_window(window)
            window.setPosition(55, 88)
            window.setProperty('compact', False)
            live.controller.window.move(1, 2)  # native dialog anchor
            live.controller.save_config()
            config, warning = tracker.load_settings(settings)
            self.assertIsNone(warning)
            self.assertEqual(config['position'], [55, 88])
            self.assertFalse(config['compact'])
            self.assertEqual(config['theme'], 'light')
            with patch.object(live.controller, 'shutdown', return_value=False) as shutdown:
                live.controller.close()
                shutdown.assert_called_once_with(quit_application=False)
                self.assertTrue(window.isVisible())
            self.assertEqual(json.loads(trial.read_text())['position'], [1, 2])
        finally:
            live.dispose()
            model.backend = None
            del engine

    def test_trial_data_dir_prefers_env_override(self):
        from live_hud import trial_data_dir

        with patch.dict(os.environ, {'PLANET_EXP_DATA_DIR': '/tmp/custom-qml-dir'}, clear=False):
            self.assertEqual(trial_data_dir(), Path('/tmp/custom-qml-dir'))

    def test_mac_updates_supports_custom_repo_for_qml(self):
        import io
        import json
        import mac_updates

        digest = 'a' * 64
        payload = json.dumps({
            'tag_name': 'v9.9.9',
            'assets': [{
                'name': 'planet-helper-qml-linux.tar.gz',
                'browser_download_url': 'https://github.com/YSoung99/planet-helper-qml/releases/download/v9.9.9/planet-helper-qml-linux.tar.gz',
                'digest': f'sha256:{digest}',
                'size': 1234,
            }],
        }).encode('utf-8')
        seen_urls = []

        def fake_urlopen(req, **_):
            seen_urls.append(req.full_url)
            return io.BytesIO(payload)

        with patch('mac_updates.urlopen', side_effect=fake_urlopen):
            release, msg = mac_updates.latest('1.0.0', 'planet-helper-qml-linux.tar.gz', repo='YSoung99/planet-helper-qml')
        self.assertEqual(seen_urls[0], 'https://api.github.com/repos/YSoung99/planet-helper-qml/releases/latest')
        self.assertIsNotNone(release)
        self.assertEqual(release.tag, 'v9.9.9')
        self.assertIn('업데이트 가능', msg)

    def test_qml_linux_updates_switch_prune_and_launch(self):
        import qml_linux_updates

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'qml_proto').mkdir()
            (root / 'qml_proto' / 'run_compact.py').write_text('# stub\n', encoding='utf-8')
            (root / '.venv' / 'bin').mkdir(parents=True)
            (root / '.venv' / 'bin' / 'python').write_text('#!/bin/sh\n', encoding='utf-8')

            for tag in ('v1.4.60-a', 'v1.4.60-stale'):
                ver = root / qml_linux_updates.VERSIONS / tag
                (ver / 'qml_proto').mkdir(parents=True)
                (ver / 'qml_proto' / 'run_compact.py').write_text('# stub\n', encoding='utf-8')
                (ver / '.venv' / 'bin').mkdir(parents=True)
                (ver / '.venv' / 'bin' / 'python').write_text('#!/bin/sh\n', encoding='utf-8')

            qml_linux_updates.switch(root, '.', 'v1.4.60-a')
            self.assertEqual(qml_linux_updates.state(root), {'current': 'v1.4.60-a', 'previous': '.'})
            self.assertFalse((root / qml_linux_updates.VERSIONS / 'v1.4.60-stale').exists())

            with patch.object(qml_linux_updates.os, 'execve') as execve:
                qml_linux_updates.launch(root, 'v1.4.60-a', ['--compact'])
            execve.assert_called_once()
            exe, argv, env = execve.call_args[0]
            self.assertTrue(exe.endswith('v1.4.60-a/.venv/bin/python'))
            self.assertEqual(argv[1:], [str(root / qml_linux_updates.VERSIONS / 'v1.4.60-a' / 'qml_proto' / 'run_compact.py'), '--compact'])
            self.assertEqual(env['PLANET_EXP_DATA_DIR'], str(root))
            self.assertEqual(env['PLANET_HELPER_QML_INSTALL_ROOT'], str(root))

            self.assertTrue(qml_linux_updates.reset_to_checkout(root))
            self.assertEqual(qml_linux_updates.state(root), {'current': '.', 'previous': 'v1.4.60-a'})

    def test_live_hud_xcb_applies_x11_pin_and_kwin_blur_on_resize(self):
        import tracker
        from live_hud import LiveHud
        from run_compact import HudModel

        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            with patch.object(tracker, 'BASE', data_dir), patch.dict(os.environ):
                model = HudModel()
                live = LiveHud(self.app, model, data_dir)
                live.controller.timer.stop()
                try:
                    fake_win = SimpleNamespace(
                        winId=lambda: 98765,
                        width=lambda: 340,
                        height=lambda: 220,
                    )
                    live.window = fake_win
                    with patch.object(sys, 'platform', 'linux'), \
                            patch.object(self.app, 'platformName', return_value='xcb'), \
                            patch('linux_app.apply_x11_pin', return_value=True) as pin_mock, \
                            patch('linux_app.apply_kwin_blur', return_value=True) as blur_mock:
                        live.apply_native_window()
                        pin_mock.assert_called_once_with(fake_win, live.controller.always_on_top)
                        blur_mock.assert_called_once_with(fake_win, 22)
                        self.assertTrue(model.preferences['nativeGlass'])

                        fake_win.width = lambda: 640
                        live.apply_native_window()
                        self.assertEqual(blur_mock.call_count, 2)
                finally:
                    live.dispose()

    def test_install_linux_qml_script_structure(self):
        import subprocess

        script = ROOT / 'install-linux-qml.sh'
        self.assertTrue(script.is_file())
        subprocess.run(['bash', '-n', str(script)], check=True)
        content = script.read_text(encoding='utf-8')
        self.assertIn('qml_linux_updates.py', content)
        self.assertIn('X-KDE-DBUS-Restricted-Interfaces=org.kde.KWin.ScreenShot2', content)


if __name__ == '__main__':
    unittest.main()
