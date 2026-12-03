"""HUD visual tokens, native blur helpers and widgets.

Every card, pill and button is a solid surface so text stays readable over any
game scene. In the dark theme, when the platform blurs what is behind the window,
only the outer frame turns into glass; the light theme keeps a solid frame.
"""
import sys

from PySide6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QRectF,
    QSize,
    Qt,
    QVariantAnimation,
)
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QCheckBox, QWidget

VALID_THEMES = ('dark', 'light', 'system')
THEME_LABELS = (
    ('dark', '다크'),
    ('light', '라이트'),
    ('system', '시스템 연동'),
)


def _rgba(rgba):
    return QColor(*rgba)


def _lerp_color(start, end, t):
    return QColor(
        round(start.red() + (end.red() - start.red()) * t),
        round(start.green() + (end.green() - start.green()) * t),
        round(start.blue() + (end.blue() - start.blue()) * t),
        round(start.alpha() + (end.alpha() - start.alpha()) * t),
    )


DARK_TOKENS = {
    'shell_bg': (16, 18, 22),
    'shell_border': (255, 255, 255, 40),
    'card_neutral_bg': (22, 24, 27, 255),
    'card_neutral_border': (42, 46, 51, 255),
    'card_summary_bg': (22, 24, 27, 255),
    'card_summary_border': (42, 46, 51, 255),
    'card_summary_accent': (198, 243, 106, 255),
    'pill_bg': (29, 32, 35, 255),
    'pill_border': (48, 52, 58, 255),
    'switch_off_bg': (46, 50, 56, 255),
    'switch_on_bg': (198, 243, 106, 255),
    'switch_off_border': (64, 69, 76, 255),
    'switch_on_border': (222, 250, 160, 255),
    'switch_thumb': (248, 250, 252, 255),
    'switch_thumb_edge': (226, 232, 240, 255),
    'switch_shadow': (0, 0, 0, 110),
    'switch_text': (241, 245, 249, 255),
    'switch_disabled_text': (148, 163, 184, 160),
    'text_primary': '#eef2f7',
    'text_title': '#f8fafc',
    'text_section': '#e6e8eb',
    'text_muted': '#a3a9b0',
    'text_caption': '#8b9198',
    'text_disabled': '#5c6269',
    'primary_stat': '#f4f6f8',
    'stat_value': '#f8fafc',
    'metric': '#dfe6ef',
    'projected': '#8ea3b8',
    'meso': '#fcd34d',
    'eta': '#fbbf77',
    'potion': '#93c5fd',
    'current_exp': '#c6f36a',
    'jev': '#c4b5fd',
    'status_active': '#c6f36a',
    'status_warn': '#fbbf77',
    'status_idle': '#b0b6bd',
    'btn_bg': '#1d2023',
    'btn_border': '#30343a',
    'btn_hover': '#262a2e',
    'btn_pressed': '#2e3237',
    'btn_checked_bg': '#2c3a14',
    'btn_checked_fg': '#d9f99d',
    'btn_checked_border': '#6b8a2a',
    'btn_disabled_bg': '#17191c',
    'btn_disabled_border': '#25282c',
    'pill_btn_hover': '#262a2e',
    'pill_btn_pressed': '#2e3237',
    'cta_bg': '#eef0f2',
    'cta_hover': '#ffffff',
    'cta_fg': '#141618',
    'cta_run_bg': '#f5b762',
    'cta_run_hover': '#fbc980',
    'cta_run_fg': '#321c04',
    'close_fg': '#a3a9b0',
    'spin_bg': '#1d2023',
    'spin_border': '#30343a',
    'prompt_bg': '#2c2316',
    'prompt_fg': '#fde3b5',
    'prompt_border': '#6b4e22',
    'meso_prompt_bg': '#29260f',
    'meso_prompt_fg': '#fef08a',
    'meso_prompt_border': '#6b5f1f',
    'menu_bg': '#17191c',
    'menu_fg': '#f1f5f9',
    'menu_border': '#30343a',
    'menu_selected_bg': '#3a4a1c',
    'menu_selected_fg': '#ffffff',
    'menu_disabled': '#5c6269',
    'menu_sep': '#2a2e33',
    'divider': '#2a2e33',
    'dialog_bg': '#161c26',
    'field_bg': '#25303d',
    'field_border': '#35465b',
    'dialog_card_bg': '#1b2330',
    'dialog_card_border': '#2e3a4a',
    'dialog_hint': '#9aa8b8',
    'best_fg': '#e8d9a8',
    'accent_pos': '#8fe0a8',
    'table_alt_bg': '#18202b',
    'table_grid': '#232c38',
    'table_header_bg': '#25303d',
    'table_header_fg': '#c6d1dc',
    'table_selected_bg': '#2d4a63',
    'seg_bg': '#1f2937',
    'seg_fg': '#a9b6c6',
    'seg_checked_bg': '#123b2f',
    'seg_checked_fg': '#a7f3d0',
    'seg_checked_border': '#2f8a68',
    'bar_fill': '#2a4a38',
    'chart_bg': '#1b2330',
    'chart_grid': '#2b3542',
    'chart_axis': '#94a3b8',
    'chart_line_exp': '#8fe0a8',
    'chart_dot_exp': '#b4e9c6',
    'chart_dot_exp_short': '#4f6b5a',
    'chart_line_meso': '#fde68a',
    'chart_dot_meso_short': '#7a6f45',
    'chart_zero': '#5c6f82',
    'chart_warn': '#f59e0b',
    'rate_warn': '#e7b86e',
    'rate_soft_warn': '#d4b87a',
    'char_inferred': '#94a3b8',
    'delta_up_bg': '#c6f36a',
    'delta_up_fg': '#1b2408',
    'delta_down_bg': '#3a2219',
    'delta_down_fg': '#ff9a6e',
}

LIGHT_TOKENS = {
    'shell_bg': (243, 246, 250),
    'shell_border': (15, 23, 42, 46),
    'card_neutral_bg': (255, 255, 255, 255),
    'card_neutral_border': (221, 227, 236, 255),
    'card_summary_bg': (236, 251, 244, 255),
    'card_summary_border': (167, 233, 204, 255),
    'card_summary_accent': (16, 185, 129, 255),
    'pill_bg': (255, 255, 255, 255),
    'pill_border': (213, 220, 230, 255),
    'switch_off_bg': (203, 213, 225, 255),
    'switch_on_bg': (16, 185, 129, 255),
    'switch_off_border': (182, 194, 209, 255),
    'switch_on_border': (5, 150, 105, 255),
    'switch_thumb': (255, 255, 255, 255),
    'switch_thumb_edge': (226, 232, 240, 255),
    'switch_shadow': (15, 23, 42, 50),
    'switch_text': (11, 19, 32, 255),
    'switch_disabled_text': (100, 116, 139, 170),
    'text_primary': '#0b1320',
    'text_title': '#0b1320',
    'text_section': '#0f172a',
    'text_muted': '#475569',
    'text_caption': '#5b6778',
    'text_disabled': '#94a3b8',
    'primary_stat': '#047857',
    'stat_value': '#0b1320',
    'metric': '#1e293b',
    'projected': '#64748b',
    'meso': '#92400e',
    'eta': '#9a3412',
    'potion': '#1d4ed8',
    'current_exp': '#047857',
    'jev': '#6d28d9',
    'status_active': '#047857',
    'status_warn': '#9a3412',
    'status_idle': '#5b6778',
    'btn_bg': '#ffffff',
    'btn_border': '#cbd4e0',
    'btn_hover': '#f1f4f8',
    'btn_pressed': '#e4e9f0',
    'btn_checked_bg': '#d1fae5',
    'btn_checked_fg': '#065f46',
    'btn_checked_border': '#6ee7b7',
    'btn_disabled_bg': '#f1f4f8',
    'btn_disabled_border': '#e2e7ee',
    'pill_btn_hover': '#f1f4f8',
    'pill_btn_pressed': '#e4e9f0',
    'cta_bg': '#10b981',
    'cta_hover': '#059669',
    'cta_fg': '#ffffff',
    'cta_run_bg': '#f59e0b',
    'cta_run_hover': '#d97706',
    'cta_run_fg': '#ffffff',
    'close_fg': '#5b6778',
    'spin_bg': '#ffffff',
    'spin_border': '#cbd4e0',
    'prompt_bg': '#fef3c7',
    'prompt_fg': '#78350f',
    'prompt_border': '#f5c46b',
    'meso_prompt_bg': '#fef9c3',
    'meso_prompt_fg': '#713f12',
    'meso_prompt_border': '#eab308',
    'menu_bg': '#ffffff',
    'menu_fg': '#0b1320',
    'menu_border': '#d5dce6',
    'menu_selected_bg': '#d1fae5',
    'menu_selected_fg': '#064e3b',
    'menu_disabled': '#94a3b8',
    'menu_sep': '#e2e7ee',
    'divider': '#c4ecd9',
    'dialog_bg': '#f6f9fe',
    'field_bg': '#ffffff',
    'field_border': '#c5cfdb',
    'dialog_card_bg': '#ffffff',
    'dialog_card_border': '#d5dce6',
    'dialog_hint': '#475569',
    'best_fg': '#92400e',
    'accent_pos': '#047857',
    'table_alt_bg': '#f3f6fa',
    'table_grid': '#e2e8f0',
    'table_header_bg': '#e9eff6',
    'table_header_fg': '#334155',
    'table_selected_bg': '#dbeafe',
    'seg_bg': '#eef2f7',
    'seg_fg': '#334155',
    'seg_checked_bg': '#d1fae5',
    'seg_checked_fg': '#065f46',
    'seg_checked_border': '#10b981',
    'bar_fill': '#d1fae5',
    'chart_bg': '#ffffff',
    'chart_grid': '#e2e8f0',
    'chart_axis': '#475569',
    'chart_line_exp': '#059669',
    'chart_dot_exp': '#047857',
    'chart_dot_exp_short': '#6ee7b7',
    'chart_line_meso': '#b45309',
    'chart_dot_meso_short': '#d97706',
    'chart_zero': '#94a3b8',
    'chart_warn': '#d97706',
    'rate_warn': '#9a3412',
    'rate_soft_warn': '#b45309',
    'char_inferred': '#475569',
    'delta_up_bg': '#d1fae5',
    'delta_up_fg': '#065f46',
    'delta_down_bg': '#ffedd5',
    'delta_down_fg': '#9a3412',
}

def get_tokens(theme):
    return LIGHT_TOKENS if theme == 'light' else DARK_TOKENS


def resolve_theme(mode, application=None):
    """Resolve 'dark', 'light', or 'system' to 'dark' or 'light'."""
    if mode in ('dark', 'light'):
        return mode
    app = application or QApplication.instance()
    if app is not None and hasattr(app, 'styleHints'):
        hints = app.styleHints()
        if hints is not None and hasattr(hints, 'colorScheme'):
            scheme = hints.colorScheme()
            if scheme == Qt.ColorScheme.Light:
                return 'light'
            if scheme == Qt.ColorScheme.Dark:
                return 'dark'
    if sys.platform == 'darwin':
        try:
            from Foundation import NSUserDefaults
            style = NSUserDefaults.standardUserDefaults().stringForKey_('AppleInterfaceStyle')
            if style == 'Dark':
                return 'dark'
            if app is not None and app.platformName() == 'cocoa':
                return 'light'
        except Exception:
            pass
    return 'dark'


def rounded_blur_region(width, height, radius):
    """Return flattened [x, y, w, h, ...] scanline rects for KDE KWin blur."""
    width = int(width)
    height = int(height)
    if width <= 0 or height <= 0:
        return []
    radius = max(0, min(int(radius), width // 2, height // 2))
    if radius == 0:
        return [0, 0, width, height]
    rects = []
    r_sq = radius * radius
    for y in range(radius):
        dy = radius - y - 0.5
        dx = int((r_sq - dy * dy) ** 0.5)
        inset = max(0, radius - dx)
        span = width - 2 * inset
        if span > 0:
            rects.extend((inset, y, span, 1))
    middle = height - 2 * radius
    if middle > 0:
        rects.extend((0, radius, width, middle))
    for i in range(radius):
        y = height - radius + i
        dy = i + 0.5
        dx = int((r_sq - dy * dy) ** 0.5)
        inset = max(0, radius - dx)
        span = width - 2 * inset
        if span > 0:
            rects.extend((inset, y, span, 1))
    return rects


GLASS_FRAME_ALPHA = 0.5
GLASS_BACKENDS = ('liquid', 'blur')


def is_glass_frame(theme, backend):
    return theme != 'light' and backend in GLASS_BACKENDS


def paint_window_shell(painter, rect, radius, *, theme='dark', opacity=0.90, backend='solid'):
    """Paint the HUD window frame.

    The frame alpha follows the 배경 투명도 setting. A dark frame over native blur is
    painted at half that alpha with a top sheen so it reads as glass; the cards on
    top stay opaque, so only the frame and header see the blurred game.
    """
    tokens = get_tokens(theme)
    opacity = max(0.2, min(1.0, float(opacity)))
    glass = is_glass_frame(theme, backend)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    outer_rect = QRectF(rect).adjusted(0.5, 0.5, -0.5, -0.5)
    path = QPainterPath()
    path.addRoundedRect(outer_rect, radius, radius)
    alpha = opacity * (GLASS_FRAME_ALPHA if glass else 1.0)
    painter.fillPath(path, QColor(*tokens['shell_bg'], round(alpha * 255)))
    if glass:
        sheen = QLinearGradient(outer_rect.topLeft(), outer_rect.bottomRight())
        sheen.setColorAt(0.0, QColor(255, 255, 255, 38))
        sheen.setColorAt(0.38, QColor(255, 255, 255, 0))
        sheen.setColorAt(1.0, QColor(255, 255, 255, 12))
        painter.fillPath(path, sheen)
        rim = QLinearGradient(outer_rect.topLeft(), outer_rect.bottomLeft())
        rim.setColorAt(0.0, QColor(255, 255, 255, 80))
        rim.setColorAt(0.25, _rgba(tokens['shell_border']))
        painter.setPen(QPen(QBrush(rim), 1.0))
    else:
        painter.setPen(QPen(_rgba(tokens['shell_border']), 1.0))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(path)
    painter.restore()


class GlassCard(QWidget):
    """Opaque HUD surface card; the summary variant carries a left accent bar."""

    ACCENT_WIDTH = 3.0

    def __init__(self, variant='neutral', radius=10, parent=None):
        super().__init__(parent)
        self.variant = variant
        self.radius = radius
        self.theme = 'dark'
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    def set_theme(self, theme):
        if self.theme != theme:
            self.theme = theme
            self.update()

    def paintEvent(self, event):
        tokens = get_tokens(self.theme)
        prefix = 'card_summary_' if self.variant == 'summary' else 'card_neutral_'
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, self.radius, self.radius)
        painter.fillPath(path, _rgba(tokens[prefix + 'bg']))
        if self.variant == 'summary':
            painter.save()
            painter.setClipPath(path)
            painter.fillRect(
                QRectF(rect.left(), rect.top(), self.ACCENT_WIDTH, rect.height()),
                _rgba(tokens['card_summary_accent']),
            )
            painter.restore()
        painter.setPen(QPen(_rgba(tokens[prefix + 'border']), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)


class GlassPillGroup(QWidget):
    """Solid segmented container for the compact header utility actions."""

    RADIUS = 9.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.theme = 'dark'
        self.setObjectName('headerPill')
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    def set_theme(self, theme):
        if self.theme != theme:
            self.theme = theme
            self.update()

    def paintEvent(self, event):
        tokens = get_tokens(self.theme)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = min(self.RADIUS, rect.height() / 2.0)
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        painter.fillPath(path, _rgba(tokens['pill_bg']))
        painter.setPen(QPen(_rgba(tokens['pill_border']), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)


class GlassSwitch(QCheckBox):
    """Animated HUD pill toggle switch compatible with QCheckBox APIs."""

    TRACK_WIDTH = 34
    TRACK_HEIGHT = 19
    GAP = 8

    def __init__(self, text='', parent=None):
        super().__init__(text, parent)
        self.theme = 'dark'
        self._progress = 1.0 if self.isChecked() else 0.0
        self._pressed = False
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(150)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._set_progress)
        self._initialized = True
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def _set_progress(self, value):
        self._progress = float(value)
        self.update()

    def set_theme(self, theme):
        if self.theme != theme:
            self.theme = theme
            self.update()

    def sizeHint(self):
        fm = self.fontMetrics()
        text_width = fm.horizontalAdvance(self.text()) + 4 if self.text() else 0
        width = self.TRACK_WIDTH + (self.GAP + text_width if text_width else 0)
        height = max(self.TRACK_HEIGHT + 2, fm.height() + 4)
        return QSize(width, height)

    def minimumSizeHint(self):
        return self.sizeHint()

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def checkStateSet(self):
        super().checkStateSet()
        target = 1.0 if self.isChecked() else 0.0
        app = QApplication.instance()
        animate = (
            getattr(self, '_initialized', False)
            and self.isVisible()
            and app is not None
            and app.platformName() != 'offscreen'
        )
        if not animate:
            self._anim.stop()
            self._progress = target
            self.update()
            return
        if abs(self._progress - target) > 1e-4:
            self._anim.stop()
            self._anim.setStartValue(self._progress)
            self._anim.setEndValue(target)
            self._anim.start()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if self._pressed:
            self._pressed = False
            self.update()
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        if self._anim.state() != QAbstractAnimation.State.Running:
            self._progress = 1.0 if self.isChecked() else 0.0
        tokens = get_tokens(self.theme)
        t = max(0.0, min(1.0, self._progress))
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        track_y = (self.height() - self.TRACK_HEIGHT) / 2.0
        track_rect = QRectF(0.5, track_y + 0.5, self.TRACK_WIDTH - 1.0, self.TRACK_HEIGHT - 1.0)
        track_radius = track_rect.height() / 2.0

        track_bg = _lerp_color(_rgba(tokens['switch_off_bg']), _rgba(tokens['switch_on_bg']), t)
        track_border = _lerp_color(_rgba(tokens['switch_off_border']), _rgba(tokens['switch_on_border']), t)
        if not self.isEnabled():
            track_bg.setAlpha(max(20, round(track_bg.alpha() * 0.45)))
            track_border.setAlpha(max(20, round(track_border.alpha() * 0.45)))

        painter.setBrush(track_bg)
        painter.setPen(QPen(track_border, 1.0))
        painter.drawRoundedRect(track_rect, track_radius, track_radius)

        # Capsule thumb that stretches subtly while pressed.
        pad = 2.0
        thumb_h = track_rect.height() - 2.0 * pad
        thumb_w = thumb_h + (2.5 if self._pressed else 0.0)
        travel = track_rect.width() - 2.0 * pad - thumb_w
        thumb_x = track_rect.left() + pad + travel * t
        thumb_y = track_rect.top() + pad
        thumb_rect = QRectF(thumb_x, thumb_y, thumb_w, thumb_h)
        thumb_r = thumb_h / 2.0

        shadow_rect = thumb_rect.translated(0.0, 0.8)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(_rgba(tokens['switch_shadow']))
        painter.drawRoundedRect(shadow_rect, thumb_r, thumb_r)

        painter.setBrush(_rgba(tokens['switch_thumb']))
        painter.setPen(QPen(_rgba(tokens['switch_thumb_edge']), 0.8))
        painter.drawRoundedRect(thumb_rect, thumb_r, thumb_r)

        if self.text():
            text_rect = QRectF(
                self.TRACK_WIDTH + self.GAP,
                0.0,
                max(0.0, self.width() - (self.TRACK_WIDTH + self.GAP)),
                self.height(),
            )
            text_color = _rgba(tokens['switch_text'] if self.isEnabled() else tokens['switch_disabled_text'])
            painter.setPen(text_color)
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.text())


def build_stylesheet(theme, *, compact=False):
    """Build complete QSS for the main overlay panel in the dark or light solid HUD."""
    t = get_tokens(theme)
    btn_pad = '3px 10px' if compact else '5px 12px'
    btn_radius = '7px' if compact else '8px'
    btn_font = '10px' if compact else '12px'
    pill_pad = '2px 8px' if compact else '4px 10px'
    pill_font = '10px' if compact else '11px'
    cta_pad = '4px 13px' if compact else '6px 17px'
    cta_radius = '7px' if compact else '8px'
    cta_font = '11px' if compact else '12px'
    close_radius = '6px'
    close_font = '12px' if compact else '13px'

    return f"""
        QWidget {{ color: {t['text_primary']}; font-size: 12px; }}
        QWidget#panel, QWidget#body, QWidget#summaryCard, QWidget#metricsCard, QWidget#mesoCard, QWidget#recognitionCard, QWidget#headerPill {{
            background: transparent; border: none;
        }}
        QLabel {{ background: transparent; border: none; }}
        QLabel#titleLabel {{ color: {t['text_title']}; font-size: {'14px' if compact else '15px'}; font-weight: 700; }}
        QLabel#versionLabel {{ color: {t['text_caption']}; font-size: 11px; font-weight: 600; }}
        QLabel#sectionTitle {{ color: {t['text_section']}; font-size: 13px; font-weight: 700; }}
        QLabel#muted {{ color: {t['text_muted']}; }}
        QLabel#detailSubtle {{ color: {t['text_muted']}; font-size: 10px; }}
        QLabel#statCaption {{ color: {t['text_caption']}; font-size: 11px; font-weight: 600; letter-spacing: 0.2px; }}
        QLabel#metric {{ color: {t['metric']}; font-size: 19px; font-weight: 600; }}
        QLabel#primaryStat {{ color: {t['primary_stat']}; font-size: {'23px' if compact else '24px'}; font-weight: 700; }}
        QLabel#kvValue {{ color: {t['stat_value']}; font-size: 15px; font-weight: 650; }}
        QLabel#kvValueMeso {{ color: {t['meso']}; font-size: 15px; font-weight: 650; }}
        QFrame#divider {{ background: {t['divider']}; border: none; }}
        QLabel#statValue {{ color: {t['stat_value']}; font-size: {'19px' if compact else '20px'}; font-weight: 650; }}
        QLabel#mesoHighlight {{ color: {t['meso']}; font-size: 10px; font-weight: 600; }}
        QLabel#etaLabel {{ color: {t['eta']}; font-size: {'10px' if compact else '11px'}; font-weight: 600; }}
        QLabel#potionLabel {{ color: {t['potion']}; font-size: 10px; font-weight: 600; }}
        QLabel#potionLabel[tone="low"] {{ color: {t['eta']}; }}
        QLabel#currentExpLabel {{ color: {t['current_exp']}; font-weight: 600; }}
        QLabel#jevStatusLabel {{ color: {t['jev']}; font-size: 10px; font-weight: 600; }}
        QLabel#stallLabel {{ color: {t['eta']}; font-size: 10px; font-weight: 600; }}
        QLabel#deltaBadge {{ border-radius: 5px; padding: 1px 5px; font-size: 10px; font-weight: 700; }}
        QLabel#deltaBadge[tone="up"] {{ background: {t['delta_up_bg']}; color: {t['delta_up_fg']}; }}
        QLabel#deltaBadge[tone="down"] {{ background: {t['delta_down_bg']}; color: {t['delta_down_fg']}; }}

        QPushButton {{
            background: {t['btn_bg']};
            color: {t['text_primary']};
            border: 1px solid {t['btn_border']};
            border-radius: {btn_radius};
            padding: {btn_pad};
            min-height: {'12px' if compact else '14px'};
            font-size: {btn_font};
            font-weight: 600;
        }}
        QPushButton:hover {{ background: {t['btn_hover']}; }}
        QPushButton:pressed {{ background: {t['btn_pressed']}; }}
        QPushButton:checked {{
            background: {t['btn_checked_bg']};
            color: {t['btn_checked_fg']};
            border-color: {t['btn_checked_border']};
        }}
        QPushButton:disabled {{
            color: {t['text_disabled']};
            background: {t['btn_disabled_bg']};
            border-color: {t['btn_disabled_border']};
        }}

        QPushButton#headerPillBtn {{
            background: transparent;
            color: {t['text_primary']};
            border: none;
            border-radius: 6px;
            padding: {pill_pad};
            min-height: 0px;
            font-size: {pill_font};
            font-weight: 600;
        }}
        QPushButton#headerPillBtn:hover {{ background: {t['pill_btn_hover']}; }}
        QPushButton#headerPillBtn:pressed {{ background: {t['pill_btn_pressed']}; }}
        QPushButton#headerPillBtn:checked {{ background: {t['btn_checked_bg']}; color: {t['btn_checked_fg']}; }}

        QPushButton#toggle {{
            background: {t['cta_bg']};
            color: {t['cta_fg']};
            font-weight: 700;
            font-size: {cta_font};
            border: none;
            border-radius: {cta_radius};
            padding: {cta_pad};
            min-height: {'12px' if compact else '14px'};
        }}
        QPushButton#toggle:hover {{ background: {t['cta_hover']}; }}
        QPushButton#toggle[running="true"] {{
            background: {t['cta_run_bg']};
            color: {t['cta_run_fg']};
        }}
        QPushButton#toggle[running="true"]:hover {{ background: {t['cta_run_hover']}; }}

        QPushButton#close {{
            background: transparent;
            border: none;
            color: {t['close_fg']};
            border-radius: {close_radius};
            padding: 0;
            font-size: {close_font};
            font-weight: 600;
        }}
        QPushButton#close:hover {{ background: #ff5f57; color: #ffffff; }}

        QPushButton#changePrompt {{
            background: {t['prompt_bg']};
            color: {t['prompt_fg']};
            border: 1px solid {t['prompt_border']};
            border-radius: 8px;
            text-align: left;
            padding: 5px 10px;
            font-size: 11px;
        }}
        QPushButton#mesoChangePrompt {{
            background: {t['meso_prompt_bg']};
            color: {t['meso_prompt_fg']};
            border: 1px solid {t['meso_prompt_border']};
            border-radius: 8px;
            text-align: left;
            padding: 5px 10px;
            font-size: 11px;
        }}

        QSpinBox {{
            background: {t['spin_bg']};
            color: {t['text_primary']};
            border: 1px solid {t['spin_border']};
            border-radius: 7px;
            padding: 3px 6px;
        }}

        QMenu {{
            background: {t['menu_bg']};
            color: {t['menu_fg']};
            border: 1px solid {t['menu_border']};
            border-radius: 8px;
            padding: 5px;
        }}
        QMenu::item {{ padding: 6px 26px 6px 22px; border-radius: 5px; }}
        QMenu::item:selected {{ background: {t['menu_selected_bg']}; color: {t['menu_selected_fg']}; }}
        QMenu::item:disabled {{ color: {t['menu_disabled']}; }}
        QMenu::separator {{ height: 1px; background: {t['menu_sep']}; margin: 4px 8px; }}

        QDialog {{ background: {t['dialog_bg']}; }}
        QLineEdit, QComboBox, QComboBox QAbstractItemView {{
            background: {t['field_bg']};
            color: {t['text_primary']};
            border: 1px solid {t['field_border']};
            border-radius: 6px;
            padding: 3px 6px;
        }}
    """


def dialog_theme(source):
    """Resolve 'dark' or 'light' from a controller, dialog, parent widget, or explicit theme name."""
    if isinstance(source, str):
        return 'light' if source == 'light' else 'dark'
    current = source
    for _ in range(8):
        if current is None:
            break
        theme = getattr(current, 'resolved_theme', None)
        if theme in ('dark', 'light'):
            return theme
        controller = getattr(current, 'controller', None)
        ctrl_theme = getattr(controller, 'resolved_theme', None)
        if ctrl_theme in ('dark', 'light'):
            return ctrl_theme
        parent_fn = getattr(current, 'parentWidget', None)
        current = parent_fn() if callable(parent_fn) else None
    return 'dark'


def build_dialog_stylesheet(theme):
    """Build complete QSS for auxiliary dialogs, charts, and tables in dark or light theme."""
    t = get_tokens('light' if theme == 'light' else 'dark')
    return f"""
        QDialog {{ background: {t['dialog_bg']}; color: {t['text_primary']}; }}
        QLabel {{ color: {t['text_primary']}; border: none; background: transparent; }}
        QLabel#title {{ color: {t['text_title']}; font-size: 17px; font-weight: 600; }}
        QLabel#cardTitle, QLabel#hint, QLabel#statName, QLabel#infoMuted {{ color: {t['dialog_hint']}; }}
        QLabel#statMain {{ color: {t['accent_pos']}; font-size: 22px; font-weight: 600; }}
        QLabel#stat {{ color: {t['text_title']}; font-size: 16px; font-weight: 600; }}
        QLabel#statName {{ font-size: 11px; }}
        QLabel#best {{ color: {t['best_fg']}; }}
        QLabel#infoTitle {{ color: {t['text_title']}; font-size: 13px; font-weight: 700; }}
        QFrame#card, QFrame#infoCard {{
            background: {t['dialog_card_bg']};
            border: 1px solid {t['dialog_card_border']};
            border-radius: 10px;
        }}
        QCheckBox {{ color: {t['text_primary']}; spacing: 8px; padding: 3px 0; background: transparent; }}
        QPushButton {{
            background: {t['field_bg']};
            color: {t['text_primary']};
            border: 1px solid {t['field_border']};
            border-radius: 6px;
            padding: 5px 12px;
        }}
        QPushButton:hover {{ background: {t['btn_hover']}; }}
        QPushButton:pressed {{ background: {t['btn_pressed']}; }}
        QPushButton:disabled {{
            color: {t['text_disabled']};
            background: {t['btn_disabled_bg']};
            border-color: {t['btn_disabled_border']};
        }}
        QPushButton#seg {{
            background: {t['seg_bg']};
            color: {t['seg_fg']};
            border: 1px solid {t['field_border']};
            border-radius: 6px;
            padding: 3px 10px;
        }}
        QPushButton#seg:checked {{
            background: {t['seg_checked_bg']};
            color: {t['seg_checked_fg']};
            border-color: {t['seg_checked_border']};
        }}
        QLineEdit, QSpinBox, QComboBox, QComboBox QAbstractItemView {{
            background: {t['field_bg']};
            color: {t['text_primary']};
            border: 1px solid {t['field_border']};
            border-radius: 6px;
            padding: 4px 8px;
        }}
        QTabWidget::pane {{ border: none; border-top: 1px solid {t['table_grid']}; }}
        QTabBar {{ background: transparent; }}
        QTabBar::tab {{ background: transparent; color: {t['dialog_hint']}; padding: 7px 16px; border: none; }}
        QTabBar::tab:selected {{ color: {t['text_title']}; border-bottom: 2px solid {t['accent_pos']}; }}
        QTableWidget {{
            background: {t['dialog_card_bg']};
            alternate-background-color: {t['table_alt_bg']};
            color: {t['text_primary']};
            gridline-color: {t['table_grid']};
            border: 1px solid {t['dialog_card_border']};
            border-radius: 10px;
        }}
        QTableWidget::item {{ padding: 4px 6px; }}
        QTableWidget::item:selected {{ background: {t['table_selected_bg']}; color: {t['text_title']}; }}
        QHeaderView::section {{
            background: {t['table_header_bg']};
            color: {t['table_header_fg']};
            border: none;
            padding: 6px;
        }}
        QMenu {{
            background: {t['menu_bg']};
            color: {t['menu_fg']};
            border: 1px solid {t['menu_border']};
            border-radius: 8px;
            padding: 5px;
        }}
        QMenu::item {{ padding: 6px 26px 6px 22px; border-radius: 5px; }}
        QMenu::item:selected {{ background: {t['menu_selected_bg']}; color: {t['menu_selected_fg']}; }}
        QMenu::item:disabled {{ color: {t['menu_disabled']}; }}
        QMenu::separator {{ height: 1px; background: {t['menu_sep']}; margin: 4px 8px; }}
    """
