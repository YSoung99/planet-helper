"""Native Qt Quick (QML) HUD.

  python qml_proto/run_compact.py                  # live capture, detailed B layout
  python qml_proto/run_compact.py --compact        # live capture, compact B layout
  python qml_proto/run_compact.py --demo           # fake data every 250 ms
  python qml_proto/run_compact.py --demo --seconds 60
  python qml_proto/run_compact.py --shot out.png   # offscreen render at 2x, then exit
  python qml_proto/run_compact.py --variant a      # earlier compact A preview
  flags: --running (static running state), --maxwidth (99,999,999), --extra-chips
"""
import argparse
import math
import os
import signal
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def parse():
    p = argparse.ArgumentParser()
    p.add_argument('--check-ocr', action='store_true', help='verify both OCR paths with a bundled EXP sample')
    p.add_argument('--start-measurement', action='store_true')
    p.add_argument('--demo', action='store_true')
    p.add_argument('--shot')
    p.add_argument('--seconds', type=float, default=0)
    p.add_argument('--compact', action='store_true', help='start in the compact B layout')
    p.add_argument('--variant', choices=('a', 'rail'), help='open a legacy compact preview (a = header, rail = B)')
    p.add_argument('--running', action='store_true', help='static running sample state (no updates)')
    p.add_argument('--maxwidth', action='store_true', help='show 99,999,999 in every big number')
    p.add_argument('--extra-chips', action='store_true', help='show map and buff chips (exercise +N overflow)')
    p.add_argument('--pos', help='override the saved window x,y when shown on screen')
    return p.parse_args()


from PySide6.QtCore import Property, QObject, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QGuiApplication, QIcon
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow


class HudModel(QObject):
    changed = Signal()
    preferencesChanged = Signal()
    skinChanged = Signal()
    liveChanged = Signal()
    runningChanged = Signal()
    statusChanged = Signal()
    observedExpChanged = Signal()
    expRatesChanged = Signal()
    levelChanged = Signal()
    clockChanged = Signal()
    mesoChanged = Signal()
    potionChanged = Signal()
    potionCardsChanged = Signal()
    expBarsChanged = Signal()
    extraChipsChanged = Signal()

    _FIELD_SIGNALS = {
        'live': 'liveChanged',
        'running': 'runningChanged',
        'statusText': 'statusChanged',
        'statusTone': 'statusChanged',
        'statusDetail': 'statusChanged',
        'recognitionDetail': 'statusChanged',
        'staleAge': 'statusChanged',
        'observedExp': 'observedExpChanged',
        'expRemaining': 'observedExpChanged',
        'expRemainingShort': 'observedExpChanged',
        'expRemainingPercent': 'observedExpChanged',
        'average': 'expRatesChanged',
        'averageTip': 'expRatesChanged',
        'recentSix': 'expRatesChanged',
        'recentFull': 'expRatesChanged',
        'recentHeading': 'expRatesChanged',
        'recentTip': 'expRatesChanged',
        'deltaText': 'expRatesChanged',
        'deltaDown': 'expRatesChanged',
        'recentHasUnit': 'expRatesChanged',
        'recentProjected': 'expRatesChanged',
        'minuteGain': 'expRatesChanged',
        'minuteGainHeld': 'expRatesChanged',
        'minuteGainTip': 'expRatesChanged',
        'minuteGainAsOf': 'expRatesChanged',
        'threeMinuteTip': 'expRatesChanged',
        'threeMinuteAsOf': 'expRatesChanged',
        'threeMinutePeriod': 'expRatesChanged',
        'threeMinuteAverage': 'expRatesChanged',
        'totalExp': 'expRatesChanged',
        'level': 'levelChanged',
        'progress': 'levelChanged',
        'progressKnown': 'levelChanged',
        'eta': 'levelChanged',
        'etaDetail': 'levelChanged',
        'huntTime': 'clockChanged',
        'huntTimeDetail': 'clockChanged',
        'mesoChip': 'mesoChanged',
        'mesoTone': 'mesoChanged',
        'mesoRate': 'mesoChanged',
        'mesoTip': 'mesoChanged',
        'mesoNet': 'mesoChanged',
        'mesoStatus': 'mesoChanged',
        'mesoPrompt': 'mesoChanged',
        'potionChip': 'potionChanged',
        'potionTip': 'potionChanged',
        'potionSummary': 'potionChanged',
        'potionCost': 'potionChanged',
        'potionCards': 'potionCardsChanged',
        'expBars': 'expBarsChanged',
        'goalChip': 'extraChipsChanged',
        'buffChip': 'extraChipsChanged',
        'mapChip': 'extraChipsChanged',
        'recentAvailable': 'extraChipsChanged',
    }
    DARK = {
        'text': '#f4f6f8', 'sub': '#abb4bf', 'muted': '#7f8995', 'shell': '#0a0b0e',
        'rail': '#0e1012', 'surface': '#141619', 'card': '#191d23', 'line': '#343a44',
        'field': '#14181d', 'hover': '#292e36', 'accent': '#c6f36a', 'softAccent': '#2f4422',
        'warning': '#ffb066', 'negative': '#ff8a6a', 'meso': '#ffd36a',
    }
    LIGHT = {
        'text': '#1a2631', 'sub': '#465469', 'muted': '#687486', 'shell': '#e9edf2',
        'rail': '#dce3ec', 'surface': '#f4f7fb', 'card': '#f9fbfd', 'line': '#b9c4d0',
        'field': '#e9eef4', 'hover': '#d6e0ed', 'accent': '#426600', 'softAccent': '#dcecbf',
        'warning': '#974800', 'negative': '#a43327', 'meso': '#805304',
    }

    FIELDS = {
        'live': False, 'running': False, 'statusText': '측정 대기', 'observedExp': '',
        'expRemaining': '', 'expRemainingShort': '', 'expRemainingPercent': '',
        'statusTone': '', 'statusDetail': '', 'recognitionDetail': '',
        'average': '8,557,654', 'averageTip': '', 'staleAge': 0, 'etaDetail': '',
        'recentSix': '—', 'recentFull': '—', 'recentHeading': '', 'recentTip': '',
        'deltaText': '', 'deltaDown': False,
        'recentHasUnit': False, 'recentProjected': False, 'recentAvailable': False,
        'level': 'Lv.171', 'progress': 12.9, 'progressKnown': True, 'eta': '46분',
        'huntTime': '00:00', 'huntTimeDetail': '', 'mesoChip': '메소 대기', 'mesoTone': '',
        'mesoRate': '', 'mesoTip': '', 'potionTip': '',
        'potionChip': '⚠ 엘릭서 8분', 'goalChip': '', 'buffChip': '', 'mapChip': '',
        'minuteGain': '—', 'minuteGainHeld': False, 'minuteGainTip': '',
        'minuteGainAsOf': '',
        'threeMinuteTip': '',
        'threeMinuteAsOf': '',
        'threeMinutePeriod': 0,
        'threeMinuteAverage': '—', 'totalExp': '—',
        'mesoNet': '—', 'mesoStatus': '', 'mesoPrompt': '', 'potionSummary': '',
        'potionCost': '—', 'potionCards': [], 'expBars': [],
    }

    def __init__(self):
        super().__init__()
        self._v = dict(self.FIELDS)
        self._preferences = {
            'pinned': True, 'opacity': 88, 'autoMeasure': False, 'recent': True,
            'burning': False, 'buffWarning': True, 'breakMinutes': 0,
            'breakChoices': [0, 30, 50, 60, 90], 'goal': '', 'character': '',
            'autoHud': True, 'manualLevel': 169, 'theme': 'dark', 'resolvedTheme': 'dark',
            'jev': False, 'jevFullScreen': True,
            'nativeGlass': False, 'repeatEnabled': False, 'repeatReady': False,
            'repeatStatus': '', 'updateSupported': False, 'updateAvailable': False,
        }
        self.backend = None

    def _get(self, key):
        return self._v[key]

    def set(self, **kw):
        dirty_signals = set()
        for k, v in kw.items():
            if self._v[k] != v:
                self._v[k] = v
                dirty_signals.add(self._FIELD_SIGNALS[k])
        if dirty_signals:
            for name in dirty_signals:
                getattr(self, name).emit()
            self.changed.emit()

    @Slot()
    def toggleRunning(self):
        if self.backend is not None:
            self.backend.toggle()
            return
        running = not self._v['running']
        self.set(running=running, statusText='측정 중' if running else '측정 대기')

    @Slot()
    def resetMeasurement(self):
        if self.backend is not None:
            self.backend.reset()

    @Slot()
    def includeRecent(self):
        if self.backend is not None:
            self.backend.include_recent()

    def set_preferences(self, **values):
        theme_changed = values.get('resolvedTheme', self._preferences['resolvedTheme']) != self._preferences['resolvedTheme']
        updated = {**self._preferences, **values}
        if updated != self._preferences:
            self._preferences = updated
            self.preferencesChanged.emit()
            if theme_changed:
                self.skinChanged.emit()

    @Slot(str, 'QVariant')
    def changePreference(self, name, value):
        if self.backend is not None:
            self.backend.set_preference(name, value)
        elif name in ('pinned', 'opacity'):
            self.set_preferences(**{name: value})
        elif name == 'theme':
            self.set_preferences(theme=value, resolvedTheme=value)

    @Slot(str, bool, result=str)
    def changeGoal(self, value, reusable):
        return self.backend.set_goal(value, reusable) if self.backend is not None else ''

    @Slot(str, QObject)
    def openUtility(self, action, anchor):
        if self.backend is not None:
            self.backend.open_utility(action, anchor)

    @Slot(result='QVariantList')
    def advancedActions(self):
        return self.backend.advanced_actions() if self.backend is not None else []

    @Slot(str, QObject)
    def runAdvanced(self, key, anchor):
        if self.backend is not None:
            self.backend.run_advanced(key, anchor)

    @Slot(QObject, QObject)
    def presentPanel(self, panel, anchor):
        screen = anchor.screen()
        if not panel.isVisible() and screen is not None:
            area = screen.availableGeometry()
            panel.setScreen(screen)
            panel.resize(min(area.width(), panel.width()), min(area.height(), panel.height()))
            panel.setPosition(area.left() + (area.width() - panel.width()) // 2,
                              area.top() + (area.height() - panel.height()) // 2)
        panel.show()
        panel.raise_()
        panel.requestActivate()

    @Slot(str, str, str, bool, result='QVariantMap')
    def history(self, query, period, character, reload):
        return self.backend.history(query, period, character, reload) if self.backend is not None else {}

    @Slot(QObject, str, str, str, str)
    def openHistoryEditor(self, panel, query, period, character, session_id):
        if self.backend is not None:
            QTimer.singleShot(0, panel, lambda: self.backend.open_history_editor(
                panel, query, period, character, session_id))

    @Slot(QObject, str)
    def openHistoryDetail(self, panel, session_id):
        if self.backend is not None:
            # Hiding the panel unloads the delegate before the modal dialog runs.
            QTimer.singleShot(0, panel, lambda: self.backend.open_history_detail(panel, session_id))

    @Slot(str)
    def releasePanelCache(self, panel_name):
        if self.backend is not None:
            self.backend.release_panel_cache(panel_name)

    @Slot(result=bool)
    def prepareClose(self):
        return self.backend is None or self.backend.prepare_close()

    chat = Property(QObject, lambda s: getattr(s.backend, 'chat', None), constant=True)
    live = Property(bool, lambda s: s._get('live'), notify=liveChanged)
    preferences = Property('QVariantMap', lambda s: s._preferences, notify=preferencesChanged)
    skin = Property('QVariantMap', lambda s: s.LIGHT if s._preferences['resolvedTheme'] == 'light' else s.DARK,
                    notify=skinChanged)
    running = Property(bool, lambda s: s._get('running'), notify=runningChanged)
    staleAge = Property(int, lambda s: s._get('staleAge'), notify=statusChanged)
    statusText = Property(str, lambda s: s._get('statusText'), notify=statusChanged)
    statusTone = Property(str, lambda s: s._get('statusTone'), notify=statusChanged)
    statusDetail = Property(str, lambda s: s._get('statusDetail'), notify=statusChanged)
    recognitionDetail = Property(str, lambda s: s._get('recognitionDetail'), notify=statusChanged)
    observedExp = Property(str, lambda s: s._get('observedExp'), notify=observedExpChanged)
    expRemaining = Property(str, lambda s: s._get('expRemaining'), notify=observedExpChanged)
    expRemainingShort = Property(str, lambda s: s._get('expRemainingShort'), notify=observedExpChanged)
    expRemainingPercent = Property(str, lambda s: s._get('expRemainingPercent'), notify=observedExpChanged)
    average = Property(str, lambda s: s._get('average'), notify=expRatesChanged)
    averageTip = Property(str, lambda s: s._get('averageTip'), notify=expRatesChanged)
    recentSix = Property(str, lambda s: s._get('recentSix'), notify=expRatesChanged)
    recentFull = Property(str, lambda s: s._get('recentFull'), notify=expRatesChanged)
    recentHeading = Property(str, lambda s: s._get('recentHeading'), notify=expRatesChanged)
    recentTip = Property(str, lambda s: s._get('recentTip'), notify=expRatesChanged)
    recentHasUnit = Property(bool, lambda s: s._get('recentHasUnit'), notify=expRatesChanged)
    recentProjected = Property(bool, lambda s: s._get('recentProjected'), notify=expRatesChanged)
    recentAvailable = Property(bool, lambda s: s._get('recentAvailable'), notify=extraChipsChanged)
    deltaText = Property(str, lambda s: s._get('deltaText'), notify=expRatesChanged)
    deltaDown = Property(bool, lambda s: s._get('deltaDown'), notify=expRatesChanged)
    level = Property(str, lambda s: s._get('level'), notify=levelChanged)
    progress = Property(float, lambda s: s._get('progress'), notify=levelChanged)
    progressKnown = Property(bool, lambda s: s._get('progressKnown'), notify=levelChanged)
    eta = Property(str, lambda s: s._get('eta'), notify=levelChanged)
    etaDetail = Property(str, lambda s: s._get('etaDetail'), notify=levelChanged)
    huntTime = Property(str, lambda s: s._get('huntTime'), notify=clockChanged)
    huntTimeDetail = Property(str, lambda s: s._get('huntTimeDetail'), notify=clockChanged)
    mesoChip = Property(str, lambda s: s._get('mesoChip'), notify=mesoChanged)
    mesoTone = Property(str, lambda s: s._get('mesoTone'), notify=mesoChanged)
    mesoRate = Property(str, lambda s: s._get('mesoRate'), notify=mesoChanged)
    mesoTip = Property(str, lambda s: s._get('mesoTip'), notify=mesoChanged)
    potionChip = Property(str, lambda s: s._get('potionChip'), notify=potionChanged)
    potionTip = Property(str, lambda s: s._get('potionTip'), notify=potionChanged)
    goalChip = Property(str, lambda s: s._get('goalChip'), notify=extraChipsChanged)
    buffChip = Property(str, lambda s: s._get('buffChip'), notify=extraChipsChanged)
    mapChip = Property(str, lambda s: s._get('mapChip'), notify=extraChipsChanged)
    minuteGain = Property(str, lambda s: s._get('minuteGain'), notify=expRatesChanged)
    minuteGainHeld = Property(bool, lambda s: s._get('minuteGainHeld'), notify=expRatesChanged)
    minuteGainTip = Property(str, lambda s: s._get('minuteGainTip'), notify=expRatesChanged)
    minuteGainAsOf = Property(str, lambda s: s._get('minuteGainAsOf'), notify=expRatesChanged)
    threeMinuteTip = Property(str, lambda s: s._get('threeMinuteTip'), notify=expRatesChanged)
    threeMinuteAsOf = Property(str, lambda s: s._get('threeMinuteAsOf'), notify=expRatesChanged)
    threeMinutePeriod = Property(int, lambda s: s._get('threeMinutePeriod'), notify=expRatesChanged)
    threeMinuteAverage = Property(str, lambda s: s._get('threeMinuteAverage'), notify=expRatesChanged)
    totalExp = Property(str, lambda s: s._get('totalExp'), notify=expRatesChanged)
    mesoNet = Property(str, lambda s: s._get('mesoNet'), notify=mesoChanged)
    mesoStatus = Property(str, lambda s: s._get('mesoStatus'), notify=mesoChanged)
    mesoPrompt = Property(str, lambda s: s._get('mesoPrompt'), notify=mesoChanged)
    potionSummary = Property(str, lambda s: s._get('potionSummary'), notify=potionChanged)
    potionCost = Property(str, lambda s: s._get('potionCost'), notify=potionChanged)
    potionCards = Property('QVariantList', lambda s: s._get('potionCards'), notify=potionCardsChanged)
    expBars = Property('QVariantList', lambda s: s._get('expBars'), notify=expBarsChanged)


def demo_tick(model, t):
    """Fake live numbers; t is seconds since start."""
    if not model.running:
        return
    avg = 8_557_654 + int(180_000 * math.sin(t / 3))
    six = 48_478_882 + int(900_000 * math.sin(t / 5))
    pct = 100 * (six - 51_500_000) / 51_500_000
    hunt = int(2237 + t)
    clock = f'{hunt // 3600}:{hunt % 3600 // 60:02d}:{hunt % 60:02d}' if hunt >= 3600 else f'{hunt // 60:02d}:{hunt % 60:02d}'
    progress = min(99.0, 12.9 + t * 0.02)
    model.set(
        average=f'{avg:,}', recentSix=f'{six // 10000:,}', recentFull=f'{six:,}', recentHasUnit=True,
        deltaText=f'{"▼" if pct < 0 else "▲"} {abs(pct):.0f}%', deltaDown=pct < 0,
        progress=progress, eta=f'{max(1, int(46 - t / 60))}분',
        huntTime=clock,
        mesoChip=f'+{629 + int(t) % 7}만/시', mesoTone='meso',
        mesoRate=f'시간당 +{629 + int(t) % 7}만',
        potionChip='⚠ 엘릭서 9분',
        minuteGain=f'{9_702_510 + int(180_000 * math.sin((hunt // 60 - 37) / 6)):,}',
        minuteGainAsOf=f'{hunt // 60}:00', threeMinutePeriod=180,
        threeMinuteAsOf=f'{hunt // 60}:{hunt % 60:02d}',
        threeMinuteAverage=f'{9_124_330 + int(100_000 * math.sin(t / 8)):,}',
        totalExp=f'{319_315_897 + int(avg * t / 60):,}',
        mesoNet=f'+{4_163_738 + int(6_290_000 * t / 3600):,}',
        mesoStatus='메소 38,441,615 · 잔액 확인 중',
        potionSummary='포션 · 물약 1 33개 · 엘릭서 57개',
        etaDetail='· 16:17쯤 · 시간당 5.00억',
        potionCost='−10만', observedExp='EXP 61,436,090 · 12.90%',
        expRemaining='414,812,670 EXP', expRemainingShort='4.15억', expRemainingPercent='87.10%',
        potionCards=[
            {'name': 'HP 물약', 'icon': '', 'count': '1,240', 'detail': '사용 33개', 'low': False},
            {'name': 'MP 물약', 'icon': '', 'count': '31', 'detail': '9분 남음', 'low': True},
        ],
        expBars=[
            {'height': height, 'low': height < 8, 'recent': index >= 6}
            for index, height in enumerate([15, 16, 14, 17, 7, 5, 13, 15, 13, 16, 13, 15])
        ],
    )


def keep_window_on_screen(app, window):
    screen = app.screenAt(window.position()) or window.screen()
    if screen is None:
        return
    area = screen.availableGeometry()
    window.setPosition(
        max(area.left(), min(window.x(), area.right() - window.width() + 1)),
        max(area.top(), min(window.y(), area.bottom() - window.height() + 1)),
    )


def main():
    if sys.platform == 'darwin' and Path(sys.executable).name == 'PlanetHelper' and '--widgets' in sys.argv:
        sys.argv.remove('--widgets')
        from mac_app import main as widgets
        return widgets()
    if sys.platform == 'darwin' and any(arg.partition('=')[0] in (
            '--offline-test-report', '--self-test-report', '--auto-test-report') for arg in sys.argv[1:]):
        sys.path.insert(0, str(HERE.parent))
        from mac_app import main as diagnostics
        return diagnostics()
    args = parse()
    if args.check_ocr:
        # No screen access, input hooks, settings or record writes during package QA.
        from PIL import Image
        sys.path.insert(0, str(HERE.parent))
        import map_name, native_ocr, tracker
        engine = native_ocr.open_recognizer(tracker.RESOURCES)
        map_name._get_engine()
        with Image.open(tracker.RESOURCES / 'tests/fixtures/exp-bar-edge-8vs3.png') as image:
            value = engine.read_exp(image.convert('RGB'), tracker.EXP_TABLE[162], allow_fast=False)[0]
        print('Native EXP + RapidOCR', value)
        return 0 if value == (226519981, 81.09) else 1
    if args.shot:
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        os.environ.setdefault('QT_SCALE_FACTOR', '2')
    elif sys.platform.startswith('linux') and os.environ.get('XDG_SESSION_TYPE') == 'wayland' and os.environ.get('DISPLAY'):
        # Qt's native Wayland window does not expose keep-above hints on KWin; use XWayland.
        os.environ.setdefault('QT_QPA_PLATFORM', 'xcb')
    preview = any((args.demo, args.shot, args.running, args.maxwidth, args.extra_chips, args.variant))
    model = HudModel()
    if preview:
        app = QGuiApplication(sys.argv[:1])
        return show_hud(app, model, args)

    if sys.platform != 'darwin' and not sys.platform.startswith('linux'):
        print('실시간 QML 측정은 macOS와 Linux에서 실행할 수 있어요.', file=sys.stderr)
        return 1
    from PySide6.QtWidgets import QApplication
    from live_hud import LiveHud, trial_data_dir, production_channel

    app = QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName('플래닛 도우미' if production_channel() else '플래닛 도우미 QML')
    if sys.platform.startswith('linux'):
        app.setDesktopFileName('planet-helper' if production_channel() else 'planet-helper-qml')
        icon = HERE.parent / 'planet-helper-icon.png'
        if icon.is_file():
            app.setWindowIcon(QIcon(str(icon)))
    try:
        model.set(live=True)
        model.backend = LiveHud(app, model, trial_data_dir())
    except (OSError, RuntimeError) as exc:
        print(exc, file=sys.stderr)
        if app.platformName() not in ('offscreen', 'minimal'):
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(None, app.applicationName(), str(exc))
        return 1
    old_hook = sys.excepthook
    def report_error(kind, exc, tb):
        import tracker
        tracker.log_error('QML 화면 동작', exc)
        old_hook(kind, exc, tb)
    sys.excepthook = report_error
    try:
        return show_hud(app, model, args)
    finally:
        sys.excepthook = old_hook
        model.backend.dispose()
        model.backend = None


def show_hud(app, model, args):
    if args.extra_chips:
        model.set(goalChip='목표 72%', buffChip='⚠ 버프 40초', mapChip='이 맵 +12%')
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty('hud', model)
    engine.rootContext().setContextProperty('variant', args.variant or 'rail')
    saved = model.backend.window_state() if model.backend is not None else {}
    engine.setInitialProperties({
        'wide': saved.get('wide', False),
        'compact': args.compact or args.variant is not None or saved.get('compact', False),
    })
    engine.load(QUrl.fromLocalFile(str(HERE / 'CompactHud.qml')))
    if not engine.rootObjects():
        return 1
    win = engine.rootObjects()[0]
    if not args.shot:
        x, y = (int(v) for v in args.pos.split(',')) if args.pos else saved.get('position') or (40, 60)
        win.setPosition(x, y)
        def fit_width(*_):
            screen = win.screen()
            if screen:
                win.setProperty('wideWidth', min(1200, screen.availableGeometry().width()))

        fit_width()
        win.screenChanged.connect(fit_width)
        previous_position = None

        def place_wide():
            nonlocal previous_position
            if win.property('horizontal'):
                previous_position = win.position()
                area = win.screen().availableGeometry()
                win.setPosition(area.left() + (area.width() - win.width()) // 2,
                                area.bottom() + 1 - win.height())
            elif previous_position is not None:
                win.setPosition(previous_position)
            keep_window_on_screen(app, win)

        win.toggleWide.connect(place_wide)
        keep_window_on_screen(app, win)
        resize_timer = QTimer(win)
        resize_timer.setSingleShot(True)
        resize_timer.timeout.connect(lambda: keep_window_on_screen(app, win))
        win.widthChanged.connect(lambda: resize_timer.start(0))
        win.heightChanged.connect(lambda: resize_timer.start(0))
    signal_handlers = {}
    if model.backend is not None:
        model.backend.attach_window(win)
        model.backend.start()
        if args.start_measurement and not model.backend.controller.running:
            model.backend.toggle()
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal_handlers[sig] = signal.signal(sig, lambda *_: win.close())
    if args.running or args.maxwidth:
        model.set(running=True, statusText='측정 중')
        demo_tick(model, 0)
    if args.maxwidth:
        model.set(average='99,999,999', recentSix='9,999', recentFull='99,999,999')
    if args.demo:
        model.set(running=True, statusText='측정 중')
        clock = QTimer()
        elapsed = [0.0]

        def tick():
            elapsed[0] += 0.25
            if not args.maxwidth:
                demo_tick(model, elapsed[0])
        clock.timeout.connect(tick)
        clock.start(250)
        app._clock = clock
    if args.shot:
        def shoot():
            image = QQuickWindow.grabWindow(win)
            if image.isNull() or not image.save(args.shot):
                print(f'HUD 이미지를 저장할 수 없습니다. {args.shot}', file=sys.stderr)
                app.exit(1)
                return
            print(f'saved {args.shot} {image.width()}x{image.height()} dpr={image.devicePixelRatio()}')
            app.quit()
        QTimer.singleShot(1500 if args.demo else 700, shoot)
    elif args.seconds:
        QTimer.singleShot(int(args.seconds * 1000), win.close)
    try:
        return app.exec()
    finally:
        for sig, handler in signal_handlers.items():
            signal.signal(sig, handler)
        del win, engine  # tear QML down before the model, or bindings log null errors


if __name__ == '__main__':
    sys.exit(main())
