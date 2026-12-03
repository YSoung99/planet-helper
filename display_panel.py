"""Compact and detailed views share one controller, session and input engine."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QGridLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)
from key_repeat import KeyRepeatBridge
import liquid_glass
from liquid_glass import (
    GlassCard,
    GlassPillGroup,
    GlassSwitch,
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


def add_stat(c, grid, row, column, title, value, badge=None):
    cell = QVBoxLayout()
    cell.setSpacing(1)
    heading = c.label(title, 'statCaption')
    value.setAccessibleName(title)
    font = value.font()
    font.setFeature(QFont.Tag('tnum'), 1)
    value.setFont(font)
    if badge is None:
        cell.addWidget(heading)
    else:
        top = QHBoxLayout()
        top.setSpacing(6)
        top.addWidget(heading)
        top.addWidget(badge)
        top.addStretch()
        cell.addLayout(top)
    cell.addWidget(value)
    grid.addLayout(cell, row, column)
    return heading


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

    layout = QVBoxLayout(c.window)
    layout.setContentsMargins(14, 10, 14, 10)
    layout.setSpacing(6)
    header = QHBoxLayout()
    header.setSpacing(5)
    c.header_layout = header
    title = c.label('플래닛 도우미', 'titleLabel')
    c.title_label = title
    title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    header.addWidget(title)
    c.version_label = c.label(__import__('tracker').APP_VERSION, 'versionLabel')
    c.version_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    header.addWidget(c.version_label)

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
    c.jev_button.setCheckable(True)
    c.jev_button.setAccessibleName('JEV 사냥터 이름 확인')
    c.update_jev_button()
    c.jev_button.toggled.connect(c.toggle_jev)

    c.header_pill = GlassPillGroup()
    pill_layout = QHBoxLayout(c.header_pill)
    pill_layout.setContentsMargins(3, 2, 3, 2)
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
    close.setFixedSize(22, 22)
    close.setAccessibleName('종료')
    close.clicked.connect(c.close)
    pill_layout.addWidget(close)
    header.addWidget(c.header_pill)
    layout.addLayout(header)

    c.compact_body = GlassCard(variant='summary', radius=10)
    c.compact_body.setObjectName('metricsCard')
    grid = QGridLayout(c.compact_body)
    grid.setContentsMargins(13, 6, 11, 6)
    grid.setHorizontalSpacing(14)
    grid.setVerticalSpacing(3)
    grid.setColumnStretch(0, 1)
    grid.setColumnStretch(1, 1)
    c.compact_time = c.label('00:00:00', 'primaryStat')
    c.compact_recent_six = c.label('—', 'primaryStat')
    c.compact_average = c.label('—', 'kvValue')
    c.compact_recent_minute = c.label('—', 'kvValue')
    add_stat(c, grid, 0, 0, '사냥 시간', c.compact_time)
    c.compact_six_badge = delta_badge(c)
    c.compact_six_heading = add_stat(c, grid, 0, 1, '최근 6분 획득', c.compact_recent_six, c.compact_six_badge)
    compact_divider = QFrame()
    compact_divider.setObjectName('divider')
    compact_divider.setFixedHeight(1)
    grid.addWidget(compact_divider, 1, 0, 1, 2)
    for column, (title, value) in enumerate((('분당 평균', c.compact_average),
                                             ('직전 1분', c.compact_recent_minute))):
        cell = QVBoxLayout()
        add_row(c, cell, title, value)
        grid.addLayout(cell, 2, column)
    c.compact_meso = c.label('메소 대기 · 인벤토리 열면 측정', 'mesoHighlight')
    c.compact_meso.setAccessibleName('간단 화면 메소 지표')
    compact_meso_font = c.compact_meso.font()
    compact_meso_font.setFeature(QFont.Tag('tnum'), 1)
    c.compact_meso.setFont(compact_meso_font)
    grid.addWidget(c.compact_meso, 3, 0, 1, 2)
    c.compact_level_eta = c.label('레벨업 예상 —', 'etaLabel')
    c.compact_level_eta.setAccessibleName('레벨업 예상 시간')
    grid.addWidget(c.compact_level_eta, 4, 0, 1, 2)
    layout.addWidget(c.compact_body)

    c.full_body = QWidget()
    c.full_body.setObjectName('body')
    detail = QVBoxLayout(c.full_body)
    detail.setContentsMargins(0, 0, 0, 0)
    detail.setSpacing(8)

    # 1) Hero: the three live numbers watched while hunting, plus the level-up outlook.
    summary = GlassCard(variant='summary', radius=10)
    summary.setObjectName('summaryCard')
    c.summary_card = summary
    hero = QGridLayout(summary)
    hero.setContentsMargins(18, 11, 16, 11)
    hero.setHorizontalSpacing(18)
    hero.setVerticalSpacing(4)
    for column in range(3):
        hero.setColumnStretch(column, 1)
    c.timer_label = c.label('00:00:00', 'primaryStat')
    c.minute_label = c.label('—', 'primaryStat')
    c.recent_six = c.label('—', 'primaryStat')
    add_stat(c, hero, 0, 0, '사냥 시간', c.timer_label)
    add_stat(c, hero, 0, 1, '누적 분당 평균', c.minute_label)
    c.six_badge = delta_badge(c)
    c.six_heading = add_stat(c, hero, 0, 2, '최근 6분 획득', c.recent_six, c.six_badge)
    hero_divider = QFrame()
    hero_divider.setObjectName('divider')
    hero_divider.setFixedHeight(1)
    hero.addWidget(hero_divider, 1, 0, 1, 3)
    c.level_eta = c.label('레벨업 예상 · 평균 집계 후 표시', 'etaLabel')
    c.level_eta.setWordWrap(True)
    c.level_eta.setAccessibleName('시간당 경험치와 레벨업 예상 시간')
    hero.addWidget(c.level_eta, 2, 0, 1, 2)
    c.time_info = c.label('', 'detailSubtle')
    c.time_info.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    hero.addWidget(c.time_info, 2, 2)
    detail.addWidget(summary)

    # 2) Detail cards: EXP and meso, each as aligned "항목 ···· 값" rows.
    columns = QHBoxLayout()
    columns.setSpacing(8)
    detail.addLayout(columns)

    metrics_card = GlassCard(variant='neutral', radius=10)
    metrics_card.setObjectName('metricsCard')
    c.metrics_card = metrics_card
    rates = QVBoxLayout(metrics_card)
    rates.setContentsMargins(14, 10, 14, 10)
    rates.setSpacing(5)
    rates.addWidget(c.label('경험치', 'sectionTitle'))
    c.recent_minute = c.label('—', 'kvValue')
    c.six_label = c.label('—', 'kvValue')
    c.total_label = c.label('0', 'kvValue')
    add_row(c, rates, '직전 1분 획득', c.recent_minute)
    add_row(c, rates, '최근 3분 분당 평균', c.six_label)
    add_row(c, rates, '총 획득 EXP', c.total_label)
    rates.addStretch()
    columns.addWidget(metrics_card, 1)

    meso_card = GlassCard(variant='neutral', radius=10)
    meso_card.setObjectName('mesoCard')
    c.meso_card = meso_card
    meso_box = QVBoxLayout(meso_card)
    meso_box.setContentsMargins(14, 10, 14, 10)
    meso_box.setSpacing(5)
    meso_title = QHBoxLayout()
    meso_title.addWidget(c.label('메소', 'sectionTitle'))
    meso_title.addStretch()
    c.meso_status_label = c.label('시작 잔액 대기 · 종료 잔액 대기', 'detailSubtle')
    c.meso_status_label.setAccessibleName('시작과 종료 메소 잔액 확인 상태')
    c.meso_status_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    meso_title.addWidget(c.meso_status_label)
    meso_box.addLayout(meso_title)
    c.meso_delta_label = c.label('—', 'kvValueMeso')
    c.meso_delta_label.setToolTip('시작 잔액과 마지막 확인 잔액의 차이에서 분류한 거래·구매를 제외한 값입니다.')
    add_row(c, meso_box, '메소 순증감', c.meso_delta_label)
    c.meso_rate_label = c.label('시간당 메소 · 측정 중 인벤토리를 열면 집계', 'mesoHighlight')
    c.meso_rate_label.setAccessibleName('실시간 메소 효율과 구간 흐름')
    c.meso_rate_label.setWordWrap(True)
    _tabular(c.meso_rate_label)
    meso_box.addWidget(c.meso_rate_label)
    c.meso_label = c.label('메소 · 측정 중 인벤토리를 열면 기록', 'detailSubtle')
    c.meso_label.setAccessibleName('인벤토리 메소 잔액')
    c.meso_label.setToolTip('대기 중이나 측정 중 인벤토리를 열면 잔액을 읽고 사냥 시간 기준으로 시급을 계산합니다.')
    c.meso_label.setWordWrap(True)
    meso_box.addWidget(c.meso_label)
    c.potion_label = c.label('', 'potionLabel')
    c.potion_label.setAccessibleName('단축키 포션 소모량과 물약비')
    c.potion_label.setWordWrap(True)
    _tabular(c.potion_label)
    c.potion_label.setVisible(bool(getattr(c, 'potion_slots', ())))
    meso_box.addWidget(c.potion_label)
    meso_box.addStretch()
    columns.addWidget(meso_card, 1)

    # 3) Recognition strip: secondary, so it is one slim full-width card.
    recognition_card = GlassCard(variant='neutral', radius=10)
    recognition_card.setObjectName('recognitionCard')
    c.recognition_card = recognition_card
    side = QVBoxLayout(recognition_card)
    side.setContentsMargins(14, 8, 10, 9)
    side.setSpacing(4)
    recognition_header = QHBoxLayout()
    recognition_header.setSpacing(6)
    recognition_header.addWidget(c.label('게임 인식', 'sectionTitle'))
    recognition_header.addSpacing(4)
    c.current_label = c.label(c.value.get(), 'currentExpLabel')
    recognition_header.addWidget(c.current_label)
    recognition_header.addStretch()
    c.auto_checkbox = GlassSwitch('자동 인식')
    c.auto_checkbox.setAccessibleName('레벨·경험치 자동 인식')
    c.auto_checkbox.setToolTip('레벨·경험치 자동 인식')
    c.auto_checkbox.setChecked(c.auto_hud)
    c.auto_checkbox.toggled.connect(c.toggle_auto_hud)
    recognition_header.addWidget(c.auto_checkbox)
    recognition_header.addWidget(c.jev_button)
    c.info_button = QPushButton('인식 정보')
    c.info_button.clicked.connect(c.show_information)
    recognition_header.addWidget(c.info_button)
    side.addLayout(recognition_header)
    c.source_label = c.label('게임 창 확인 대기', 'muted')
    c.source_label.setWordWrap(True)
    side.addWidget(c.source_label)
    c.ui_label = c.label('인식 UI: 확인 전')
    c.ui_label.setAccessibleName('현재 인식 UI')
    c.detail_label = c.label(c.status.get(), 'detailSubtle')
    c.detail_label.setWordWrap(True)
    side.addWidget(c.detail_label)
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

    layout.addWidget(c.full_body)

    # These live values are shown together in the recognition dialog.
    diagnostics = QWidget(c.window)
    diagnostics.hide()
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
    status = QHBoxLayout()
    c.status_layout = status
    status.addStretch()
    c.footer = c.label('● 측정 대기')
    # Long warnings clip instead of pushing the header buttons off a narrow window.
    c.footer.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    c.footer.setMinimumWidth(60)
    status.addWidget(c.footer)
    layout.addLayout(status)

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


def resize(c):
    c.title_label.setText('플래닛 도우미')
    c.mode_button.setText('상세' if c.compact else '접기')
    c.version_label.setVisible(not c.compact)
    c.manual_controls.setVisible(not c.auto_hud)
    c.close_button.setFixedSize(20, 20) if c.compact else c.close_button.setFixedSize(22, 22)
    c.window.layout().setContentsMargins(
        10 if c.compact else 14,
        8 if c.compact else 10,
        10 if c.compact else 14,
        8 if c.compact else 10,
    )
    c.window.layout().setSpacing(4 if c.compact else 8)
    if c.compact:
        c.repeat_controls.insertWidget(0, c.toggle_button)
        c.repeat_controls.insertWidget(1, c.reset_button)
        c.repeat_controls.insertWidget(2, c.recent_button)
    else:
        for column, button in enumerate((c.toggle_button, c.reset_button, c.recent_button)):
            c.measurement_controls.insertWidget(column, button)

    # Detailed view shows the status beside the title; compact keeps it above the buttons.
    # The live status sits in the header: beside the title in the detailed view, and in
    # place of the title in the compact view so the narrow window needs no status row.
    header_widgets = [c.title_label, c.version_label, c.footer]
    update_btn = getattr(c, 'update_button', None)
    if update_btn is not None:
        header_widgets.append(update_btn)
    header_widgets.append(c.header_pill)
    for index, widget in enumerate(header_widgets):
        stretch = 1 if widget is c.footer else 0
        if c.header_layout.indexOf(widget) != index:
            c.header_layout.removeWidget(widget)
            c.header_layout.insertWidget(index, widget, stretch)
        else:
            c.header_layout.setStretch(index, stretch)
    c.title_label.setVisible(not c.compact)
    c.compact_body.setVisible(c.compact)
    c.full_body.setVisible(not c.compact)
    c.level_eta.setVisible(not c.compact)
    c.compact_level_eta.setVisible(c.compact)
    c.time_info.setVisible(not c.compact)
    c.repeat_settings_button.setVisible(not c.compact)
    c.repeat_button.setToolTip('A·Enter 반복 입력. 자세한 설정은 상세 화면에서 열 수 있습니다.')
    sync_update_indicator(c)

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
