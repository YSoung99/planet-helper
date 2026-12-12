"""Compact and detailed views share one controller, session and input engine."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QGridLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)
from key_repeat import KeyRepeatBridge
import liquid_glass
from liquid_glass import (
    ChipRowLayout,
    GlassCard,
    GlassPillGroup,
    GlassSwitch,
    LevelRuler,
    MiniBars,
    PillFitter,
    PotionDonut,
    StatusPill,
    build_stylesheet,
)


COMPACT_WIDTH = 320
DETAILED_WIDTH = 640


def _disconnect_signal(signal, slot):
    try:
        signal.disconnect(slot)
    except (RuntimeError, TypeError):
        pass


def delta_badge(c):
    """Hidden pill that shows how the recent 6 minutes compare with the average."""
    badge = c.label('', 'deltaBadge')
    badge.setProperty('tone', 'up')
    _tabular(badge)
    badge.hide()
    return badge


def add_strip_cell(c, grid, column, title, value, *, unit=None, badge=None, note=None, edge=None):
    """One vitals-strip column: small caption on top, large light number, small unit."""
    cell = QVBoxLayout()
    cell.setSpacing(0)
    cell.setContentsMargins(0 if edge == 'first' else 12, 0, 0 if edge == 'last' else 12, 0)
    heading = c.label(title, 'statCaption')
    value.setAccessibleName(title)
    _tabular(value)
    top = QHBoxLayout()
    top.setSpacing(6)
    top.addWidget(heading)
    for extra in (badge, note):
        if extra is not None:
            top.addWidget(extra)
    top.addStretch()
    cell.addLayout(top)
    number = QHBoxLayout()
    number.setSpacing(3)
    number.addWidget(value)
    if unit is not None:
        unit.setContentsMargins(0, 0, 0, 5)
        number.addWidget(unit, 0, Qt.AlignmentFlag.AlignBottom)
    number.addStretch()
    cell.addLayout(number)
    grid.addLayout(cell, 0, column)
    return heading


def strip_divider(grid, column):
    line = QFrame()
    line.setObjectName('vdivider')
    line.setFixedWidth(1)
    grid.addWidget(line, 0, column)


def unit_label(c, text):
    unit = c.label(text, 'statUnit')
    unit.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    return unit


def chip_frame(c, key, value):
    """Glass chip with a dim key and a value label, e.g. '사냥 00:37:17'."""
    frame = QFrame()
    frame.setObjectName('chip')
    row = QHBoxLayout(frame)
    row.setContentsMargins(9, 2, 9, 2)
    row.setSpacing(5)
    row.addWidget(c.label(key, 'chipKey'))
    row.addWidget(value)
    return frame


def _tabular(widget):
    font = widget.font()
    font.setFeature(QFont.Tag('tnum'), 1)
    widget.setFont(font)


def add_row(c, box, title, value):
    """Add a 'caption ···· value' row with the value right-aligned in tabular digits."""
    row = QHBoxLayout()
    row.setSpacing(8)
    heading = c.label(title, 'statCaption')
    value.setAccessibleName(title)
    value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    _tabular(value)
    row.addWidget(heading)
    row.addStretch()
    row.addWidget(value)
    box.addLayout(row)
    return heading


def apply_theme(c):
    """Apply the resolved dark/light HUD stylesheet and widget tones."""
    c.resolved_theme = liquid_glass.resolve_theme(getattr(c, 'theme', 'dark'), c.application)
    c.window.setStyleSheet(build_stylesheet(c.resolved_theme, compact=c.compact))
    for name in (
        'compact_body',
        'summary_card',
        'metrics_card',
        'meso_card',
        'recognition_card',
        'header_pill',
        'auto_checkbox',
        'level_ruler',
        'compact_ruler',
        'exp_bars',
        'potion_donut',
    ):
        widget = getattr(c, name, None)
        if widget is not None and hasattr(widget, 'set_theme'):
            widget.set_theme(c.resolved_theme)
    if hasattr(c, 'refresh_dynamic_tones'):
        c.refresh_dynamic_tones()
    c.window.update()


def build(c, config, application, level_value, repeat_bridge=KeyRepeatBridge):
    c.compact = config.get('compact', True)
    c.always_on_top = config.get('always_on_top', True)
    c.window_opacity = config.get('window_opacity', .90)
    c.theme = config.get('theme', 'dark')
    c.resolved_theme = liquid_glass.resolve_theme(c.theme, application)
    c.rate_display_key = None
    c.window_display_key = None
    c.minute_display_key = None
    c.minute_gain_held = False
    c.minute_gain_asof = c.recent_rate_asof = ''
    c.recent_rate_period = 0.0
    c.rate_inputs_key = None
    c.window.setWindowTitle(c.APP_TITLE)
    c.window.setObjectName('panel')
    # Children must be polished with the theme fonts before resize() measures them.
    c.window.setStyleSheet(build_stylesheet(c.resolved_theme, compact=c.compact))
    c.window.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    c.window.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, c.always_on_top)

    hints = application.styleHints() if hasattr(application, 'styleHints') else None
    if hints is not None and hasattr(hints, 'colorSchemeChanged'):
        hints.colorSchemeChanged.connect(c.on_system_theme_changed)
        c.window.destroyed.connect(
            lambda _=None, h=hints, cb=c.on_system_theme_changed: _disconnect_signal(h.colorSchemeChanged, cb)
        )

    # Labels that still carry data for tooltips, dialogs and tests but have no spot in the
    # redesigned views live under this hidden parent instead of in a layout.
    diagnostics = QWidget(c.window)
    diagnostics.hide()

    layout = QVBoxLayout(c.window)
    layout.setContentsMargins(14, 10, 14, 10)
    layout.setSpacing(6)
    header = QHBoxLayout()
    header.setSpacing(6)
    c.header_layout = header
    title = c.label('플래닛 도우미', 'titleLabel')
    c.title_label = title
    title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    c.version_label = c.label(__import__('tracker').APP_VERSION, 'versionLabel')
    c.version_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    # The live status pill: lime while measuring, glass when idle, orange on warnings.
    c.footer = StatusPill('● 측정 대기')

    c.level_prefix = c.label('Lv.')
    c.level_picker = QSpinBox()
    c.level_picker.setRange(1, 219)
    c.level_picker.setEnabled(not c.auto_hud)
    c.level_picker.setValue(c.session.level)
    c.level_picker.setFixedWidth(54)
    c.level_picker.setAccessibleName('캐릭터 레벨')
    c.level_var = level_value(c.level_picker)
    c.level_picker.valueChanged.connect(c.change_level)

    c.jev_button = QPushButton()
    c.jev_button.setObjectName('chipBtn')
    c.jev_button.setCheckable(True)
    c.jev_button.setAccessibleName('JEV 사냥터 이름 확인')
    c.update_jev_button()
    c.jev_button.toggled.connect(c.toggle_jev)

    c.header_pill = GlassPillGroup()
    pill_layout = QHBoxLayout(c.header_pill)
    pill_layout.setContentsMargins(3, 3, 3, 3)
    pill_layout.setSpacing(2)
    c.pin_button = QPushButton('고정')
    c.pin_button.setObjectName('headerPillBtn')
    c.pin_button.setCheckable(True)
    c.pin_button.setChecked(c.always_on_top)
    c.pin_button.setAccessibleName('항상 맨 위 고정')
    c.pin_button.setToolTip('다른 창보다 항상 위에 표시')
    c.pin_button.toggled.connect(c.toggle_pin)
    pill_layout.addWidget(c.pin_button)
    c.mode_button = QPushButton()
    c.mode_button.setObjectName('headerPillBtn')
    c.mode_button.setAccessibleName('간단 화면 전환')
    c.mode_button.clicked.connect(c.toggle_display)
    pill_layout.addWidget(c.mode_button)
    c.history_button = QPushButton('기록')
    c.history_button.setObjectName('headerPillBtn')
    c.history_button.setAccessibleName('사냥 기록 비교')
    c.history_button.clicked.connect(c.show_history)
    pill_layout.addWidget(c.history_button)
    c.options_button = QPushButton('설정')
    c.options_button.setObjectName('headerPillBtn')
    c.options_button.clicked.connect(
        lambda: c.context_menu(c.options_button.mapTo(c.window, c.options_button.rect().bottomLeft()))
    )
    pill_layout.addWidget(c.options_button)
    close = QPushButton('✕')
    c.close_button = close
    close.setObjectName('close')
    close.setAccessibleName('종료')
    close.clicked.connect(c.close)
    layout.addLayout(header)

    # ---- Compact view: two live numbers, the level ruler, and a chips row.
    c.compact_body = GlassCard(variant='summary', radius=12)
    c.compact_body.setObjectName('metricsCard')
    compact_box = QVBoxLayout(c.compact_body)
    compact_box.setContentsMargins(12, 7, 12, 7)
    compact_box.setSpacing(5)
    grid = QGridLayout()
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setHorizontalSpacing(0)
    grid.setColumnStretch(0, 1)
    grid.setColumnStretch(2, 1)
    c.compact_average = c.label('—', 'primaryStat')
    c.compact_recent_six = c.label('—', 'primaryStat')
    c.compact_average_unit = unit_label(c, '/분')
    add_strip_cell(c, grid, 0, '분당 평균', c.compact_average, unit=c.compact_average_unit, edge='first')
    strip_divider(grid, 1)
    c.compact_six_badge = delta_badge(c)
    c.compact_six_heading = add_strip_cell(
        c, grid, 2, '최근 6분', c.compact_recent_six, badge=c.compact_six_badge, edge='last')
    compact_box.addLayout(grid)
    compact_ruler_row = QHBoxLayout()
    compact_ruler_row.setSpacing(8)
    c.compact_level_text = c.label('Lv.—', 'rulerLevel')
    c.compact_ruler = LevelRuler(ticks=30)
    c.compact_ruler.setFixedHeight(16)
    c.compact_level_eta = c.label('레벨업 예상 —', 'etaLabel')
    c.compact_level_eta.setAccessibleName('레벨업 예상 시간')
    compact_ruler_row.addWidget(c.compact_level_text)
    compact_ruler_row.addWidget(c.compact_ruler, 1)
    compact_ruler_row.addWidget(c.compact_level_eta)
    compact_box.addLayout(compact_ruler_row)
    layout.addWidget(c.compact_body)

    c.compact_chips = QWidget()
    c.compact_chips.setObjectName('chipRow')
    compact_chips = ChipRowLayout(c.compact_chips, spacing=4)
    c.compact_chips_layout = compact_chips
    c.compact_time = c.label('00:00:00', 'chipValue')
    c.compact_time.setAccessibleName('사냥 시간')
    _tabular(c.compact_time)
    compact_chips.add_chip(chip_frame(c, '사냥', c.compact_time), 3)
    c.compact_meso_chip = c.label('메소 대기', 'chip')
    c.compact_meso_chip.setAccessibleName('간단 화면 메소 지표')
    _tabular(c.compact_meso_chip)
    compact_chips.add_chip(c.compact_meso_chip, 6)
    c.compact_potion_chip = c.label('', 'chip')
    c.compact_potion_chip.setProperty('tone', 'warn')
    c.compact_potion_chip.setAccessibleName('물약 부족 경고')
    c.compact_potion_chip.hide()
    compact_chips.add_chip(c.compact_potion_chip, 2)
    c.compact_goal_chip = c.label('', 'chip')
    c.compact_goal_chip.setAccessibleName('목표 EXP 진행')
    _tabular(c.compact_goal_chip)
    c.compact_goal_chip.hide()
    compact_chips.add_chip(c.compact_goal_chip, 4)
    c.compact_buff_warn_chip = c.label('', 'chip')
    c.compact_buff_warn_chip.setProperty('tone', 'warn')
    c.compact_buff_warn_chip.setAccessibleName('버프 1분 미만 경고')
    c.compact_buff_warn_chip.hide()
    compact_chips.add_chip(c.compact_buff_warn_chip, 1)
    c.compact_map_chip = c.label('', 'chip')
    c.compact_map_chip.setAccessibleName('간단 화면 이 맵 평소 대비')
    c.compact_map_chip.hide()
    compact_chips.add_chip(c.compact_map_chip, 5)
    c.compact_overflow_chip = c.label('', 'chip')
    c.compact_overflow_chip.setAccessibleName('간단 화면 가려진 칩 수')
    compact_chips.set_overflow_chip(c.compact_overflow_chip)
    layout.addWidget(c.compact_chips)
    # Hidden carriers: the old compact lines keep their text (tooltips, dialogs, tests).
    c.compact_recent_minute = c.label('—', 'kvValue')
    c.compact_meso = c.label('메소 대기 · 인벤토리 열면 측정', 'mesoHighlight')
    c.compact_meso.setAccessibleName('간단 화면 메소 지표 상세')
    for widget in (c.compact_recent_minute, c.compact_meso):
        widget.setParent(diagnostics)

    c.full_body = QWidget()
    c.full_body.setObjectName('body')
    detail = QVBoxLayout(c.full_body)
    detail.setContentsMargins(0, 0, 0, 0)
    detail.setSpacing(8)

    # 1) Hero: vitals strip (time | average | recent 6 min | progress) over the level ruler.
    summary = GlassCard(variant='summary', radius=12)
    summary.setObjectName('summaryCard')
    c.summary_card = summary
    hero = QVBoxLayout(summary)
    hero.setContentsMargins(16, 11, 16, 11)
    hero.setSpacing(8)
    strip = QGridLayout()
    strip.setContentsMargins(0, 0, 0, 0)
    strip.setHorizontalSpacing(0)
    for column, weight in ((0, 21), (2, 26), (4, 28), (6, 18)):
        strip.setColumnStretch(column, weight)
    c.timer_label = c.label('00:00:00', 'primaryStat')
    c.minute_label = c.label('—', 'primaryStat')
    c.recent_six = c.label('—', 'primaryStat')
    c.progress_label = c.label('—', 'progressStat')
    c.time_info = c.label('', 'detailSubtle')
    c.minute_unit = unit_label(c, '/분')
    c.progress_unit = unit_label(c, '%')
    add_strip_cell(c, strip, 0, '사냥 시간', c.timer_label, note=c.time_info, edge='first')
    strip_divider(strip, 1)
    add_strip_cell(c, strip, 2, '누적 분당 평균', c.minute_label, unit=c.minute_unit)
    strip_divider(strip, 3)
    c.six_badge = delta_badge(c)
    c.six_heading = add_strip_cell(c, strip, 4, '최근 6분 획득', c.recent_six, badge=c.six_badge)
    strip_divider(strip, 5)
    add_strip_cell(c, strip, 6, '진행도', c.progress_label, unit=c.progress_unit, edge='last')
    hero.addLayout(strip)
    hero_divider = QFrame()
    hero_divider.setObjectName('divider')
    hero_divider.setFixedHeight(1)
    hero.addWidget(hero_divider)
    ruler_row = QHBoxLayout()
    ruler_row.setSpacing(10)
    c.level_text = c.label('Lv.—', 'rulerLevel')
    c.level_ruler = LevelRuler(ticks=50)
    c.level_eta_value = c.label('', 'etaLabel')
    c.level_eta_value.setAccessibleName('레벨업까지 남은 시간')
    c.level_eta_sub = c.label('레벨업 예상 · 평균 집계 후 표시', 'rulerSub')
    c.level_eta_sub.setAccessibleName('레벨업 도착 시각과 시간당 경험치')
    ruler_row.addWidget(c.level_text)
    ruler_row.addWidget(c.level_ruler, 1)
    ruler_row.addWidget(c.level_eta_value)
    ruler_row.addWidget(c.level_eta_sub)
    hero.addLayout(ruler_row)
    # The long outlook sentence stays available as a tooltip and for the recognition dialog.
    c.level_eta = c.label('레벨업 예상 · 평균 집계 후 표시', 'etaLabel')
    c.level_eta.setAccessibleName('시간당 경험치와 레벨업 예상 시간')
    c.level_eta.setParent(diagnostics)
    detail.addWidget(summary)

    # 2) Chips row: recognition value, toggles, sync time and warnings, all on the glass.
    recognition_card = QWidget()
    recognition_card.setObjectName('recognitionCard')
    c.recognition_card = recognition_card
    side = QVBoxLayout(recognition_card)
    side.setContentsMargins(0, 0, 0, 0)
    side.setSpacing(4)
    chips = ChipRowLayout(spacing=6)
    c.chips_layout = chips
    c.current_label = c.label(c.value.get(), 'currentExpLabel')
    c.current_label.setAccessibleName('인식한 경험치')
    chips.add_chip(c.current_label, 5)
    c.auto_checkbox = GlassSwitch('자동 인식')
    c.auto_checkbox.setAccessibleName('레벨·경험치 자동 인식')
    c.auto_checkbox.setToolTip('레벨·경험치 자동 인식')
    c.auto_checkbox.setChecked(c.auto_hud)
    c.auto_checkbox.toggled.connect(c.toggle_auto_hud)
    auto_chip = QFrame()
    auto_chip.setObjectName('chip')
    auto_row = QHBoxLayout(auto_chip)
    auto_row.setContentsMargins(8, 1, 10, 1)
    auto_row.addWidget(c.auto_checkbox)
    chips.add_chip(auto_chip, 6)
    chips.add_chip(c.jev_button, 7)
    c.drive_chip = c.label('', 'chip')
    c.drive_chip.setAccessibleName('구글 드라이브 동기화 시각')
    c.drive_chip.hide()
    chips.add_chip(c.drive_chip, 8)
    c.potion_chip = c.label('', 'chip')
    c.potion_chip.setProperty('tone', 'warn')
    c.potion_chip.setAccessibleName('물약 부족 경고')
    c.potion_chip.hide()
    chips.add_chip(c.potion_chip, 2)
    c.goal_chip = c.label('', 'chip')
    c.goal_chip.setAccessibleName('목표 EXP 진행')
    _tabular(c.goal_chip)
    c.goal_chip.hide()
    chips.add_chip(c.goal_chip, 3)
    c.buff_warn_chip = c.label('', 'chip')
    c.buff_warn_chip.setProperty('tone', 'warn')
    c.buff_warn_chip.setAccessibleName('버프 1분 미만 경고')
    c.buff_warn_chip.hide()
    chips.add_chip(c.buff_warn_chip, 1)
    c.map_compare_chip = c.label('', 'chip')
    c.map_compare_chip.setAccessibleName('이 맵 평소 대비 분당 경험치')
    c.map_compare_chip.hide()
    chips.add_chip(c.map_compare_chip, 4)
    c.overflow_chip = c.label('', 'chip')
    c.overflow_chip.setAccessibleName('가려진 칩 수')
    chips.set_overflow_chip(c.overflow_chip)
    c.info_button = QPushButton('인식 정보 ›')
    c.info_button.setObjectName('chipMore')
    c.info_button.setAccessibleName('인식 정보')
    c.info_button.clicked.connect(c.show_information)
    chips.add_chip(c.info_button, None, tail=True)
    side.addLayout(chips)
    # Long text that used to fill the recognition card now lives in tooltips.
    c.source_label = c.label('게임 창 확인 대기', 'muted')
    c.detail_label = c.label(c.status.get(), 'detailSubtle')
    c.ui_label = c.label('인식 UI: 확인 전')
    c.ui_label.setAccessibleName('현재 인식 UI')
    c.source_label.setParent(diagnostics)
    c.detail_label.setParent(diagnostics)
    # Lines that appear only while they have something to say.
    c.jev_status = c.label('', 'jevStatusLabel')
    c.jev_status.setWordWrap(True)
    c.jev_status.hide()
    c.stall_label = c.label('', 'stallLabel')
    c.stall_label.setWordWrap(True)
    c.stall_label.hide()
    c.buff_label = c.label('경험치 버프 · 아이콘 미등록', 'detailSubtle')
    c.buff_label.setVisible(c.buff_has_templates)
    for line in (c.jev_status, c.stall_label, c.buff_label):
        side.addWidget(line)
    c.manual_controls = QWidget()
    manual_controls = QHBoxLayout(c.manual_controls)
    manual_controls.setContentsMargins(0, 0, 0, 0)
    manual_controls.addWidget(c.level_prefix)
    manual_controls.addWidget(c.level_picker)
    c.region_button = QPushButton('영역 지정')
    c.region_button.clicked.connect(c.select)
    manual_controls.addWidget(c.region_button)
    manual_controls.addStretch()
    side.addWidget(c.manual_controls)
    detail.addWidget(recognition_card)

    # 3) Detail cards: EXP (with a per-minute sparkline) and meso (with a potion donut).
    columns = QHBoxLayout()
    columns.setSpacing(8)
    detail.addLayout(columns)

    metrics_card = GlassCard(variant='neutral', radius=12)
    metrics_card.setObjectName('metricsCard')
    c.metrics_card = metrics_card
    rates = QVBoxLayout(metrics_card)
    rates.setContentsMargins(14, 10, 14, 10)
    rates.setSpacing(5)
    exp_title = QHBoxLayout()
    exp_title.addWidget(c.label('경험치', 'sectionTitle'))
    exp_title.addStretch()
    c.exp_bars = MiniBars()
    c.exp_bars.setToolTip('분당 획득 · 최근 12분')
    exp_title.addWidget(c.exp_bars)
    rates.addLayout(exp_title)
    c.recent_minute = c.label('—', 'kvValue')
    c.six_label = c.label('—', 'kvValue')
    c.total_label = c.label('0', 'kvValue')
    add_row(c, rates, '직전 1분 획득', c.recent_minute)
    add_row(c, rates, '최근 3분 분당 평균', c.six_label)
    add_row(c, rates, '총 획득 EXP', c.total_label)
    rates.addStretch()
    columns.addWidget(metrics_card, 1)

    meso_card = GlassCard(variant='neutral', radius=12)
    meso_card.setObjectName('mesoCard')
    c.meso_card = meso_card
    meso_box = QVBoxLayout(meso_card)
    meso_box.setContentsMargins(14, 10, 14, 10)
    meso_box.setSpacing(4)
    meso_main = QHBoxLayout()
    meso_main.setSpacing(10)
    meso_left = QVBoxLayout()
    meso_left.setSpacing(2)
    meso_head = QHBoxLayout()
    meso_head.setSpacing(6)
    meso_head.addWidget(c.label('메소 순증감', 'statCaption'))
    c.meso_rate_pill = c.label('', 'mesoRatePill')
    c.meso_rate_pill.setAccessibleName('실시간 메소 효율과 구간 흐름')
    c.meso_rate_pill.hide()
    meso_head.addWidget(c.meso_rate_pill)
    meso_head.addStretch()
    meso_left.addLayout(meso_head)
    meso_big = QHBoxLayout()
    meso_big.setSpacing(3)
    c.meso_delta_label = c.label('—', 'kvValueMeso')
    c.meso_delta_label.setAccessibleName('메소 순증감')
    c.meso_delta_label.setToolTip('시작 잔액과 마지막 확인 잔액의 차이에서 분류한 거래·구매를 제외한 값입니다.')
    _tabular(c.meso_delta_label)
    meso_big.addWidget(c.meso_delta_label)
    c.meso_unit = c.label('메소', 'mesoUnit')
    c.meso_unit.setContentsMargins(0, 0, 0, 3)
    meso_big.addWidget(c.meso_unit, 0, Qt.AlignmentFlag.AlignBottom)
    meso_big.addStretch()
    meso_left.addLayout(meso_big)
    c.meso_label = c.label('메소 · 측정 중 인벤토리를 열면 기록', 'detailSubtle')
    c.meso_label.setAccessibleName('인벤토리 메소 잔액')
    c.meso_label.setToolTip('대기 중이나 측정 중 인벤토리를 열면 잔액을 읽고 사냥 시간 기준으로 시급을 계산합니다.')
    c.meso_label.setWordWrap(True)
    meso_left.addWidget(c.meso_label)
    c.potion_cost_row = QWidget()
    cost_row = QHBoxLayout(c.potion_cost_row)
    cost_row.setContentsMargins(0, 0, 0, 0)
    c.potion_cost_value = c.label('—', 'kvValue')
    c.potion_cost_value.setAccessibleName('물약 비용')
    _tabular(c.potion_cost_value)
    cost_row.addWidget(c.label('물약 비용', 'statCaption'))
    cost_row.addStretch()
    cost_row.addWidget(c.potion_cost_value)
    c.potion_cost_row.hide()
    meso_left.addWidget(c.potion_cost_row)
    meso_main.addLayout(meso_left, 1)
    c.potion_donut = PotionDonut()
    meso_main.addWidget(c.potion_donut, 0, Qt.AlignmentFlag.AlignVCenter)
    meso_box.addLayout(meso_main)
    c.potion_label = c.label('', 'potionLabel')
    c.potion_label.setAccessibleName('단축키 포션 소모량과 물약비')
    c.potion_label.setWordWrap(True)
    _tabular(c.potion_label)
    c.potion_label.setVisible(bool(getattr(c, 'potion_slots', ())))
    meso_box.addWidget(c.potion_label)
    meso_box.addStretch()
    columns.addWidget(meso_card, 1)
    c.meso_status_label = c.label('시작 잔액 대기 · 종료 잔액 대기', 'detailSubtle')
    c.meso_status_label.setAccessibleName('시작과 종료 메소 잔액 확인 상태')
    c.meso_rate_label = c.label('시간당 메소 · 측정 중 인벤토리를 열면 집계', 'mesoHighlight')
    c.meso_rate_label.setAccessibleName('메소 효율 요약 문장')
    for widget in (c.meso_status_label, c.meso_rate_label):
        widget.setParent(diagnostics)

    layout.addWidget(c.full_body)

    # These live values are shown together in the recognition dialog.
    c.minute_info = c.label('첫 증가 후 1분마다 집계')
    c.rate_info = c.label('평균은 60초 관측 후 표시 · 10초마다 갱신')
    c.baseline_label = c.label('시작 기준 —')
    c.table_label = c.label('')
    c.activity_label = c.label('사냥 신호 · 측정 대기')
    c.repeat_status = c.label('연타 꺼짐 · 준비 중')
    for widget in (
        c.minute_info,
        c.rate_info,
        c.baseline_label,
        c.table_label,
        c.activity_label,
        c.repeat_status,
        c.ui_label,
    ):
        widget.setParent(diagnostics)
    c.preview = QLabel(diagnostics)
    c.preview.setFixedSize(290, 34)
    c.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
    c.meso_preview = QLabel(diagnostics)
    c.meso_preview.setFixedSize(290, 34)
    c.meso_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)

    c.change_prompt = QPushButton()
    c.change_prompt.setObjectName('changePrompt')
    c.change_prompt.hide()
    c.change_prompt.setAccessibleName('효율 변화 태그 달기')
    c.change_prompt.clicked.connect(c.answer_change_prompt)
    layout.addWidget(c.change_prompt)
    c.meso_change_prompt = QPushButton()
    c.meso_change_prompt.setObjectName('mesoChangePrompt')
    c.meso_change_prompt.hide()
    c.meso_change_prompt.setAccessibleName('큰 메소 변동 분류')
    c.meso_change_prompt.clicked.connect(c.classify_meso_change)
    layout.addWidget(c.meso_change_prompt)

    buttons = QHBoxLayout()
    c.measurement_controls = buttons
    buttons.setSpacing(5)
    c.reset_button = QPushButton('새 측정')
    c.reset_button.clicked.connect(c.reset)
    c.toggle_button = QPushButton('측정 시작')
    c.toggle_button.setObjectName('toggle')
    c.toggle_button.clicked.connect(c.toggle)
    c.recent_button = QPushButton('최근 5분 포함')
    c.recent_button.clicked.connect(c.start_with_recent)
    c.recent_button.setEnabled(False)
    c.recent_button.setVisible(c.auto_hud and c.recent_recording)
    for button in (c.toggle_button, c.reset_button, c.recent_button):
        buttons.addWidget(button)
    controls = QHBoxLayout()
    controls.setSpacing(10)
    controls.addLayout(buttons)
    layout.addLayout(controls)

    c.key_repeat = repeat_bridge(__import__('tracker').BASE, parent=c.window)
    repeat = QHBoxLayout()
    c.repeat_controls = repeat
    repeat.setSpacing(5)
    repeat.addStretch()
    c.repeat_button = QPushButton('연타 켜기')
    c.repeat_button.setEnabled(False)
    c.repeat_button.clicked.connect(c.toggle_repeat)
    repeat.addWidget(c.repeat_button)
    c.repeat_settings_button = QPushButton('연타 설정')
    c.repeat_settings_button.setAccessibleName('연타 설정과 권한')
    c.repeat_settings_button.clicked.connect(c.repeat_settings)
    repeat.addWidget(c.repeat_settings_button)
    controls.addLayout(repeat, 1)
    c.footer_buttons = (c.toggle_button, c.reset_button, c.recent_button, c.repeat_button, c.repeat_settings_button)
    c.key_repeat.changed.connect(c.update_repeat)
    application.aboutToQuit.connect(c.key_repeat.shutdown)
    c.window.move(*config.get('position', [application.primaryScreen().availableGeometry().right() - 640, 90]))
    resize(c)


def sync_update_indicator(c):
    update_btn = getattr(c, 'update_button', None)
    compact = getattr(c, 'compact', True)
    has_release = getattr(getattr(c, 'updates', None), 'release', None) is not None
    if update_btn is not None:
        update_btn.setVisible(not compact)
    if hasattr(c, 'options_button'):
        if compact and update_btn is not None and has_release:
            c.options_button.setText('설정•')
            c.options_button.setToolTip('새 업데이트 가능 · 설정 → 도움말·권한 → 업데이트 및 롤백')
        else:
            c.options_button.setText('설정')
            c.options_button.setToolTip('')


def attach_update_button(c, button):
    c.update_button = button
    resize(c)


def refit_if_clipped(c):
    """Wrapped lines can grow after the height was fixed; refit once they need more room."""
    layout = c.window.layout()
    if layout.hasHeightForWidth() and layout.totalHeightForWidth(c.window.width()) > c.window.height():
        resize(c)


def _arrange_header(c):
    """Order the header row for the current view; the stretch (None) pushes the tabs right."""
    update_btn = getattr(c, 'update_button', None)
    if c.compact:
        wanted = [c.footer, None, c.header_pill, c.close_button]
    else:
        wanted = [c.title_label, c.version_label, c.footer, None]
        if update_btn is not None:
            wanted.append(update_btn)
        wanted += [c.header_pill, c.close_button]
    layout = c.header_layout
    current = [layout.itemAt(i).widget() for i in range(layout.count())]
    if current == wanted:
        return
    while layout.count():
        layout.takeAt(0)
    for widget in wanted:
        if widget is None:
            layout.addStretch(1)
        else:
            layout.addWidget(widget)


PILL_NAMES = {'chip', 'currentExpLabel', 'chipBtn', 'chipMore', 'headerPillBtn', 'close', 'toggle'}


def apply_pills(c):
    """Round every pill/chip/circle control to half its real height (see PillFitter)."""
    widgets = [w for w in c.window.findChildren(QWidget) if w.objectName() in PILL_NAMES]
    widgets += list(c.footer_buttons)
    update_btn = getattr(c, 'update_button', None)
    if update_btn is not None:
        widgets.append(update_btn)
    for widget in widgets:
        PillFitter.attach(widget)


def resize(c):
    c.title_label.setText('플래닛 도우미')
    c.mode_button.setText('상세' if c.compact else '접기')
    c.version_label.setVisible(not c.compact)
    c.manual_controls.setVisible(not c.auto_hud)
    c.close_button.setFixedSize(22, 22) if c.compact else c.close_button.setFixedSize(26, 26)
    c.window.layout().setContentsMargins(
        10 if c.compact else 14,
        8 if c.compact else 10,
        10 if c.compact else 14,
        8 if c.compact else 10,
    )
    c.window.layout().setSpacing(4 if c.compact else 8)
    c.header_layout.setSpacing(5 if c.compact else 8)
    if c.compact:
        c.repeat_controls.insertWidget(0, c.toggle_button)
        c.repeat_controls.insertWidget(1, c.reset_button)
        c.repeat_controls.insertWidget(2, c.recent_button)
    else:
        for column, button in enumerate((c.toggle_button, c.reset_button, c.recent_button)):
            c.measurement_controls.insertWidget(column, button)

    # The status pill sits beside the title in the detailed view and replaces the title in
    # the compact view, so the narrow window needs no separate status row.
    _arrange_header(c)
    c.title_label.setVisible(not c.compact)
    c.history_button.setVisible(not c.compact)
    c.compact_body.setVisible(c.compact)
    c.compact_chips.setVisible(c.compact)
    c.full_body.setVisible(not c.compact)
    c.time_info.setVisible(not c.compact)
    c.repeat_settings_button.setVisible(not c.compact)
    c.repeat_button.setToolTip('A·Enter 반복 입력. 자세한 설정은 상세 화면에서 열 수 있습니다.')
    sync_update_indicator(c)
    apply_pills(c)

    apply_theme(c)
    c.window.ensurePolished()
    for child in c.window.findChildren(QWidget):
        child.ensurePolished()
        child.updateGeometry()

    c.window.setMinimumSize(0, 0)
    c.window.setMaximumSize(16777215, 16777215)
    c.window.setFixedWidth(COMPACT_WIDTH if c.compact else DETAILED_WIDTH)
    c.window.layout().activate()
    c.window.adjustSize()
    layout = c.window.layout()
    # sizeHint guesses a width for wrapped labels (too many or too few lines);
    # measure them at the real width whenever the layout can.
    if layout.hasHeightForWidth():
        height = layout.totalHeightForWidth(c.window.width())
    else:
        height = c.window.sizeHint().height()
    c.window.setFixedHeight(max(128, height) if c.compact else height)
    screen = c.application.screenAt(c.window.pos()) or c.application.primaryScreen()
    rect = screen.availableGeometry()
    c.window.move(
        max(rect.left(), min(c.window.x(), rect.right() - c.window.width() + 1)),
        max(rect.top(), min(c.window.y(), rect.bottom() - c.window.height() + 1)),
    )
    if c.window.isVisible() and hasattr(c, 'refresh_glass'):
        c.refresh_glass()
