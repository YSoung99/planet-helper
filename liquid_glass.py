"""HUD visual tokens, native blur helpers and widgets.

Every card, pill and button is a solid surface so text stays readable over any
game scene. In the dark theme, when the platform blurs what is behind the window,
only the outer frame turns into glass; the light theme keeps a solid frame.
"""
import sys

from PySide6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QEvent,
    QObject,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    QVariantAnimation,
)
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QAbstractButton, QApplication, QCheckBox, QLabel, QLayout, QSizePolicy, QWidget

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
    'card_neutral_bg': (20, 22, 25, 255),
    'card_neutral_border': (42, 46, 51, 255),
    'card_summary_bg': (20, 22, 25, 255),
    'card_summary_border': (42, 46, 51, 255),
    'card_summary_accent': (198, 243, 106, 0),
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
    'text_muted': '#aab1b9',
    'text_caption': '#aab1b9',
    'text_disabled': '#5c6269',
    'primary_stat': '#f4f6f8',
    'stat_value': '#f8fafc',
    'metric': '#dfe6ef',
    'projected': '#8ea3b8',
    'meso': '#ffd36a',
    'eta': '#ffb066',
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
    'delta_up_bg': 'rgba(198, 243, 106, 41)',
    'delta_up_fg': '#c6f36a',
    'delta_down_bg': 'rgba(255, 110, 80, 41)',
    'delta_down_fg': '#ff8a6a',
    'text_faint': '#737a83',
    'accent': '#c6f36a',
    'accent_ink': '#18210a',
    'down': '#ff8a6a',
    'chip_bg': 'rgba(20, 22, 25, 210)',
    'chip_border': 'rgba(255, 255, 255, 36)',
    'chip_warn_bg': 'rgba(60, 34, 14, 217)',
    'chip_warn_border': 'rgba(255, 176, 102, 115)',
    'chip_ok_border': 'rgba(198, 243, 106, 90)',
    'seg_glass_bg': (255, 255, 255, 13),
    'seg_glass_border': (255, 255, 255, 26),
    'seg_on_top': 'rgba(198, 243, 106, 82)',
    'seg_on_bottom': 'rgba(198, 243, 106, 41)',
    'seg_on_fg': '#e7ffc0',
    'round_bg': 'rgba(255, 255, 255, 13)',
    'round_border': 'rgba(255, 255, 255, 26)',
    'glass_btn_bg': 'rgba(20, 22, 25, 200)',
    'glass_btn_border': 'rgba(255, 255, 255, 41)',
    'glass_btn_hover': 'rgba(42, 46, 51, 225)',
    'cta_top': '#d9ff8a',
    'cta_bottom': '#b6e75a',
    'cta_hover_top': '#e6ffa8',
    'cta_hover_bottom': '#c6f36a',
    'cta_ink': '#18210a',
    'cta_border': 'rgba(255, 255, 255, 115)',
    'pill_active_bg': (198, 243, 106, 255),
    'pill_active_fg': (24, 33, 10, 255),
    'pill_idle_bg': (255, 255, 255, 26),
    'pill_idle_fg': (170, 177, 185, 255),
    'pill_warn_bg': (255, 176, 102, 46),
    'pill_warn_fg': (255, 176, 102, 255),
    'tick_off': (255, 255, 255, 46),
    'tick_long': (255, 255, 255, 82),
    'tick_on': (198, 243, 106, 255),
    'marker': (255, 255, 255, 255),
    'marker_halo': (198, 243, 106, 90),
    'bar_off': (255, 255, 255, 51),
    'bar_recent': (198, 243, 106, 255),
    'bar_low': (255, 138, 106, 255),
    'donut_track': (255, 255, 255, 26),
    'donut_fill': (255, 176, 102, 255),
    'donut_text': (255, 176, 102, 255),
    'donut_sub': (170, 177, 185, 255),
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
    'text_faint': '#64748b',
    'accent': '#10b981',
    'accent_ink': '#ffffff',
    'down': '#9a3412',
    'chip_bg': '#ffffff',
    'chip_border': '#cbd4e0',
    'chip_warn_bg': '#fef3c7',
    'chip_warn_border': '#f5c46b',
    'chip_ok_border': '#6ee7b7',
    'seg_glass_bg': (255, 255, 255, 255),
    'seg_glass_border': (213, 220, 230, 255),
    'seg_on_top': '#d1fae5',
    'seg_on_bottom': '#d1fae5',
    'seg_on_fg': '#065f46',
    'round_bg': '#ffffff',
    'round_border': '#d5dce6',
    'glass_btn_bg': '#ffffff',
    'glass_btn_border': '#cbd4e0',
    'glass_btn_hover': '#f1f4f8',
    'cta_top': '#10b981',
    'cta_bottom': '#10b981',
    'cta_hover_top': '#059669',
    'cta_hover_bottom': '#059669',
    'cta_ink': '#ffffff',
    'cta_border': '#059669',
    'pill_active_bg': (16, 185, 129, 255),
    'pill_active_fg': (255, 255, 255, 255),
    'pill_idle_bg': (226, 232, 240, 255),
    'pill_idle_fg': (71, 85, 105, 255),
    'pill_warn_bg': (254, 243, 199, 255),
    'pill_warn_fg': (154, 52, 18, 255),
    'tick_off': (15, 23, 42, 40),
    'tick_long': (15, 23, 42, 90),
    'tick_on': (16, 185, 129, 255),
    'marker': (11, 19, 32, 255),
    'marker_halo': (16, 185, 129, 80),
    'bar_off': (15, 23, 42, 50),
    'bar_recent': (16, 185, 129, 255),
    'bar_low': (194, 65, 12, 255),
    'donut_track': (15, 23, 42, 30),
    'donut_fill': (217, 119, 6, 255),
    'donut_text': (154, 52, 18, 255),
    'donut_sub': (71, 85, 105, 255),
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


GLASS_FRAME_ALPHA = 0.8
GLASS_BACKENDS = ('liquid', 'blur')


def is_glass_frame(theme, backend):
    return theme != 'light' and backend in GLASS_BACKENDS


def paint_window_shell(painter, rect, radius, *, theme='dark', opacity=0.90, backend='solid'):
    """Paint the HUD window frame.

    The frame alpha follows the 배경 투명도 setting. A dark frame over native blur is
    painted at 80% of that alpha with a faint top sheen so it reads as glass; the cards on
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
        sheen.setColorAt(0.0, QColor(255, 255, 255, 19))
        sheen.setColorAt(0.38, QColor(255, 255, 255, 0))
        sheen.setColorAt(1.0, QColor(255, 255, 255, 6))
        painter.fillPath(path, sheen)
        rim = QLinearGradient(outer_rect.topLeft(), outer_rect.bottomLeft())
        rim.setColorAt(0.0, QColor(255, 255, 255, 40))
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


class PillFitter(QObject):
    """Round a widget fully: Qt draws a pill only when border-radius is exactly half its height.

    The radius in the shared stylesheet is just a first guess; once the widget has its real
    height this filter replaces it with a widget-level rule of height // 2.
    """

    def __init__(self, widget):
        super().__init__(widget)
        self._radius = None
        widget.installEventFilter(self)
        self.fit()

    @classmethod
    def attach(cls, widget):
        if getattr(widget, '_pill_fitter', None) is None:
            widget._pill_fitter = cls(widget)

    def fit(self):
        widget = self.parent()
        radius = widget.height() // 2
        if radius < 2 or radius == self._radius:
            return
        self._radius = radius
        widget.setStyleSheet(f'* {{ border-radius: {radius}px; }}')

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self.fit()
        return False


class ChipRowLayout(QLayout):
    """One priority-based pass for a chips row: chips that do not fit collapse into a '+N' pill.

    Owners keep using show()/hide() on their chips. Only chips that are not explicitly hidden
    compete for the row; the most important ones (lowest priority number) are kept whole, the rest
    are folded into the overflow pill and parked at zero size. Chips are never clipped, the row
    never wraps and its width needs are zero, so a fixed-width window never has to grow.
    """

    def __init__(self, parent=None, spacing=6):
        super().__init__(parent)
        self._items = []
        self._priority = {}
        self._tail = set()
        self._overflow = None
        self._spacing = spacing
        self._hidden = []
        self.setContentsMargins(0, 0, 0, 0)

    def add_chip(self, widget, priority, tail=False):
        """priority: lower is kept first. tail: always shown, pinned to the right edge."""
        self._priority[widget] = priority
        if tail:
            self._tail.add(widget)
        self.addWidget(widget)

    def set_overflow_chip(self, widget):
        self._overflow = widget
        widget.hide()
        self.addWidget(widget)

    def hidden_widgets(self):
        """Chips folded into the '+N' pill by the last layout pass, most important first."""
        return list(self._hidden)

    @staticmethod
    def chip_text(widget):
        texts = [widget.text()] if hasattr(widget, 'text') else []
        texts += [child.text() for child in widget.findChildren(QLabel) + widget.findChildren(QAbstractButton)]
        return ' '.join(text.strip() for text in texts if text and text.strip()) or widget.accessibleName()

    # ---- QLayout interface
    def addItem(self, item):
        self._items.append(item)
        self.invalidate()

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        if 0 <= index < len(self._items):
            item = self._items.pop(index)
            self.invalidate()
            return item
        return None

    def expandingDirections(self):
        return Qt.Orientation.Horizontal

    def _row_height(self):
        return max((item.sizeHint().height() for item in self._items if item.widget() is not None), default=0)

    def sizeHint(self):
        wide = [item.sizeHint().width() for item in self._items
                if item.widget() is not None and not item.widget().isHidden() and item.widget() is not self._overflow]
        width = sum(wide) + self._spacing * max(0, len(wide) - 1)
        return QSize(width, self._row_height())

    def minimumSize(self):
        return QSize(0, self._row_height())

    def _plan(self, avail):
        """Return (shown chips in row order, folded chips by priority, overflow pill width)."""
        chips = [item.widget() for item in self._items
                 if item.widget() is not None and item.widget() is not self._overflow
                 and item.widget() not in self._tail and not item.widget().isHidden()]
        width = {w: w.sizeHint().width() for w in chips}
        span = lambda group: sum(width[w] for w in group) + self._spacing * max(0, len(group) - 1)
        if span(chips) <= avail:
            return chips, [], 0
        ranked = sorted(chips, key=lambda w: self._priority.get(w, 99))
        for keep in range(len(ranked) - 1, -1, -1):
            kept, folded = ranked[:keep], ranked[keep:]
            self._set_overflow_text(len(folded))
            pill = self._overflow.sizeHint().width() if self._overflow is not None else 0
            if span(kept) + (self._spacing if kept else 0) + pill <= avail:
                return [w for w in chips if w in kept], folded, pill
        self._set_overflow_text(len(ranked))
        return [], ranked, 0

    def _set_overflow_text(self, count):
        pill = self._overflow
        if pill is not None and pill.text() != f'+{count}':
            pill.setText(f'+{count}')

    def setGeometry(self, rect):
        super().setGeometry(rect)
        tails = [item.widget() for item in self._items if item.widget() in self._tail and not item.widget().isHidden()]
        tail_width = sum(w.sizeHint().width() for w in tails) + self._spacing * len(tails)
        shown, folded, pill_width = self._plan(max(0, rect.width() - tail_width))
        self._hidden = folded
        height = min(rect.height(), self._row_height()) or rect.height()
        top = rect.y() + (rect.height() - height) // 2
        x = rect.x()
        for item in self._items:
            widget = item.widget()
            if widget is None or widget is self._overflow or widget in self._tail or widget.isHidden():
                continue
            if widget in shown:
                width = widget.sizeHint().width()
                widget.setGeometry(QRect(x, top, width, height))
                x += width + self._spacing
            else:
                widget.setGeometry(QRect(0, 0, 0, 0))
        pill = self._overflow
        if pill is not None:
            if folded and pill_width:
                pill.setToolTip('\n'.join(self.chip_text(w) for w in folded))
                pill.setGeometry(QRect(x, top, pill_width, height))
                if pill.isHidden():
                    pill.show()
            else:
                pill.setToolTip('')
                if not pill.isHidden():
                    pill.hide()
        right = rect.x() + rect.width()
        for widget in reversed(tails):
            width = widget.sizeHint().width()
            right -= width
            widget.setGeometry(QRect(right, top, width, height))
            right -= self._spacing


class GlassPillGroup(QWidget):
    """Glass segmented container for the header tabs (fully rounded pill)."""

    RADIUS = 999.0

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
        painter.fillPath(path, _rgba(tokens['seg_glass_bg']))
        painter.setPen(QPen(_rgba(tokens['seg_glass_border']), 1.0))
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


class StatusPill(QLabel):
    """Header status pill; the tone picks lime (running), glass (idle) or orange (warning)."""

    def __init__(self, text='', parent=None):
        super().__init__(text, parent)
        self.theme = 'dark'
        self.tone = 'idle'
        self.setObjectName('statusPill')
        self.setMinimumWidth(60)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

    def set_tone(self, tone, theme=None):
        theme = theme or self.theme
        if (tone, theme) != (self.tone, self.theme):
            self.tone, self.theme = tone, theme
            self.update()

    def sizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance(self.text()) + 22, self.fontMetrics().height() + 8)

    def minimumSizeHint(self):
        return QSize(60, self.sizeHint().height())

    def paintEvent(self, event):
        tokens = get_tokens(self.theme)
        key = {'active': 'pill_active', 'warn': 'pill_warn'}.get(self.tone, 'pill_idle')
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(_rgba(tokens[key + '_bg']))
        painter.drawRoundedRect(rect, rect.height() / 2.0, rect.height() / 2.0)
        painter.setPen(_rgba(tokens[key + '_fg']))
        painter.setFont(self.font())
        text = self.fontMetrics().elidedText(
            self.text(), Qt.TextElideMode.ElideRight, max(0, self.width() - 16))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)


class LevelRuler(QWidget):
    """Level progress drawn as a tick ruler: ticks up to the progress are filled, a dot marks it."""

    MARGIN = 7.0

    def __init__(self, ticks=50, parent=None):
        super().__init__(parent)
        self.theme = 'dark'
        self.ticks = ticks
        self.progress = None
        self.setAccessibleName('레벨 진행도')
        self.setMinimumWidth(40)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(18)

    def set_theme(self, theme):
        if self.theme != theme:
            self.theme = theme
            self.update()

    def set_progress(self, percent):
        if percent is not None:
            percent = max(0.0, min(100.0, float(percent)))
        if percent != self.progress:
            self.progress = percent
            self.update()

    def filled_ticks(self):
        """Number of lime ticks (tick i is lit when i / ticks * 100 <= progress)."""
        if self.progress is None:
            return 0
        return sum(1 for i in range(self.ticks + 1) if i / self.ticks * 100 <= self.progress)

    def sizeHint(self):
        return QSize(160, self.height())

    def paintEvent(self, event):
        tokens = get_tokens(self.theme)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        left, width = self.MARGIN, max(1.0, self.width() - 2 * self.MARGIN)
        bottom = self.height() - 1.0
        short, tall = (6.0, 10.0) if self.height() < 18 else (8.0, 13.0)
        for i in range(self.ticks + 1):
            x = left + width * i / self.ticks
            long = i % 5 == 0
            lit = self.progress is not None and i / self.ticks * 100 <= self.progress
            color = tokens['tick_on'] if lit else tokens['tick_long' if long else 'tick_off']
            painter.setPen(QPen(_rgba(color), 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(x, bottom), QPointF(x, bottom - (tall if long else short)))
        if self.progress is not None:
            x = left + width * self.progress / 100.0
            y = self.height() / 2.0 - 1.0
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(_rgba(tokens['marker_halo']))
            painter.drawEllipse(QPointF(x, y), 7.0, 7.0)
            painter.setBrush(_rgba(tokens['marker']))
            painter.drawEllipse(QPointF(x, y), 4.5, 4.5)


class MiniBars(QWidget):
    """Sparkline of per-minute values: the last six bars are lime, very low ones red."""

    BAR_WIDTH = 5
    GAP = 3
    SLOTS = 12
    RECENT = 6
    LOW_RATIO = 0.5

    def __init__(self, parent=None):
        super().__init__(parent)
        self.theme = 'dark'
        self.values = []
        self.setFixedSize(self.SLOTS * self.BAR_WIDTH + (self.SLOTS - 1) * self.GAP, 24)

    def set_theme(self, theme):
        if self.theme != theme:
            self.theme = theme
            self.update()

    def set_values(self, values):
        values = [max(0, v) for v in values][-self.SLOTS:]
        if len(values) < 2 or max(values) <= 0:
            values = []
        if values != self.values:
            self.values = values
            self.update()

    def low_flags(self):
        if not self.values:
            return []
        ordered = sorted(self.values)
        median = ordered[len(ordered) // 2]
        return [v < median * self.LOW_RATIO for v in self.values]

    def paintEvent(self, event):
        if not self.values:
            return
        tokens = get_tokens(self.theme)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        top = max(self.values)
        flags = self.low_flags()
        first_recent = len(self.values) - self.RECENT
        for i, value in enumerate(self.values):
            height = max(3.0, self.height() * value / top)
            key = 'bar_low' if flags[i] else 'bar_recent' if i >= first_recent else 'bar_off'
            painter.setBrush(_rgba(tokens[key]))
            x = i * (self.BAR_WIDTH + self.GAP)
            painter.drawRoundedRect(QRectF(x, self.height() - height, self.BAR_WIDTH, height), 2, 2)


class PotionDonut(QWidget):
    """Ring showing how much of the lowest potion slot is left, with minutes underneath."""

    SIZE = 58
    RING = 6.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.theme = 'dark'
        self.left = self.total = None
        self.minutes_text = ''
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setAccessibleName('남은 물약')
        self.setVisible(False)

    def set_theme(self, theme):
        if self.theme != theme:
            self.theme = theme
            self.update()

    def set_state(self, left, total, minutes_text=''):
        """Draw the ring for `left` of `total` potions; left=None clears it (the owner hides the widget)."""
        state = (None, None, '') if left is None else (left, max(total or 0, left), minutes_text)
        if state != (self.left, self.total, self.minutes_text):
            self.left, self.total, self.minutes_text = state
            self.update()

    def fraction(self):
        if self.left is None or not self.total:
            return 0.0
        return max(0.0, min(1.0, self.left / self.total))

    def paintEvent(self, event):
        if self.left is None:
            return
        tokens = get_tokens(self.theme)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        inset = self.RING / 2.0 + 1.0
        ring = QRectF(inset, inset, self.width() - 2 * inset, self.height() - 2 * inset)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(_rgba(tokens['donut_track']), self.RING))
        painter.drawEllipse(ring)
        if self.fraction() > 0:
            painter.setPen(QPen(_rgba(tokens['donut_fill']), self.RING, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawArc(ring, 90 * 16, -round(self.fraction() * 360 * 16))
        font = QFont(self.font())
        font.setBold(True)
        size = 15
        text = f'{self.left:,}'
        while size > 8:
            font.setPixelSize(size)
            if QFontMetricsF(font).horizontalAdvance(text) <= ring.width() - self.RING - 4:
                break
            size -= 1
        painter.setFont(font)
        painter.setPen(_rgba(tokens['donut_text']))
        center = self.height() / 2.0
        painter.drawText(QRectF(0, center - 15, self.width(), 18), Qt.AlignmentFlag.AlignCenter, text)
        if self.minutes_text:
            small = QFont(self.font())
            small.setPixelSize(9)
            painter.setFont(small)
            painter.setPen(_rgba(tokens['donut_sub']))
            painter.drawText(QRectF(0, center + 2, self.width(), 12), Qt.AlignmentFlag.AlignCenter, self.minutes_text)


def build_stylesheet(theme, *, compact=False):
    """Build complete QSS for the main overlay panel in the dark or light solid HUD."""
    t = get_tokens(theme)
    btn_pad = '4px 9px' if compact else '6px 15px'
    btn_radius = '12px' if compact else '15px'
    btn_font = '10px' if compact else '12px'
    pill_pad = '3px 9px' if compact else '4px 12px'
    pill_font = '10px' if compact else '11.5px'
    pill_radius = '11px' if compact else '12px'
    cta_font = '11px' if compact else '12px'
    close_radius = '11px' if compact else '13px'
    close_font = '11px' if compact else '12px'
    big_size = '24px' if compact else '28px'
    chip_pad = '2px 8px' if compact else '4px 10px'
    min_h = '12px' if compact else '14px'

    return f"""
        QWidget {{ color: {t['text_primary']}; font-size: 12px; }}
        QWidget#panel, QWidget#body, QWidget#summaryCard, QWidget#metricsCard, QWidget#mesoCard, QWidget#recognitionCard, QWidget#headerPill, QWidget#chipRow {{
            background: transparent; border: none;
        }}
        QLabel {{ background: transparent; border: none; }}
        QLabel#titleLabel {{ color: {t['text_title']}; font-size: {'14px' if compact else '15px'}; font-weight: 700; }}
        QLabel#versionLabel {{ color: {t['text_faint']}; font-size: 11px; font-weight: 600; }}
        QLabel#sectionTitle {{ color: {t['text_section']}; font-size: 13.5px; font-weight: 700; }}
        QLabel#muted {{ color: {t['text_muted']}; }}
        QLabel#detailSubtle {{ color: {t['text_muted']}; font-size: 10px; }}
        QLabel#statCaption {{ color: {t['text_caption']}; font-size: 11px; font-weight: 500; }}
        QLabel#statUnit {{ color: {t['text_caption']}; font-size: 12px; font-weight: 500; }}
        QLabel#metric {{ color: {t['metric']}; font-size: 19px; font-weight: 600; }}
        QLabel#primaryStat {{ color: {t['primary_stat']}; font-size: {big_size}; font-weight: 300; }}
        QLabel#progressStat {{ color: {t['accent']}; font-size: {big_size}; font-weight: 300; }}
        QLabel#kvValue {{ color: {t['stat_value']}; font-size: 14.5px; font-weight: 600; }}
        QLabel#kvValueMeso {{ color: {t['meso']}; font-size: 24px; font-weight: 300; }}
        QLabel#mesoUnit {{ color: {t['text_caption']}; font-size: 11px; font-weight: 500; }}
        QFrame#divider {{ background: {t['divider']}; border: none; }}
        QFrame#vdivider {{ background: {t['divider']}; border: none; }}
        QLabel#statValue {{ color: {t['stat_value']}; font-size: {'19px' if compact else '20px'}; font-weight: 650; }}
        QLabel#mesoHighlight {{ color: {t['meso']}; font-size: 10px; font-weight: 600; }}
        QLabel#etaLabel {{ color: {t['eta']}; font-size: {'10px' if compact else '11.5px'}; font-weight: 600; }}
        QLabel#rulerLevel {{ color: {t['text_title']}; font-size: {'10.5px' if compact else '11.5px'}; font-weight: 700; }}
        QLabel#rulerSub {{ color: {t['text_caption']}; font-size: {'10px' if compact else '11.5px'}; font-weight: 500; }}
        QLabel#potionLabel {{ color: {t['potion']}; font-size: 10px; font-weight: 600; }}
        QLabel#potionLabel[tone="low"] {{ color: {t['eta']}; }}
        QLabel#jevStatusLabel {{ color: {t['jev']}; font-size: 10px; font-weight: 600; }}
        QLabel#stallLabel {{ color: {t['eta']}; font-size: 10px; font-weight: 600; }}
        QLabel#deltaBadge {{ border-radius: 8px; padding: 1px 6px; font-size: 10px; font-weight: 700; }}
        QLabel#deltaBadge[tone="up"] {{ background: {t['delta_up_bg']}; color: {t['delta_up_fg']}; }}
        QLabel#deltaBadge[tone="down"] {{ background: {t['delta_down_bg']}; color: {t['delta_down_fg']}; }}
        QLabel#mesoRatePill {{ border-radius: 8px; padding: 1px 6px; font-size: 10px; font-weight: 700;
            background: {t['delta_up_bg']}; color: {t['delta_up_fg']}; }}
        QLabel#mesoRatePill[tone="down"] {{ background: {t['delta_down_bg']}; color: {t['delta_down_fg']}; }}

        QLabel#chip, QLabel#currentExpLabel, QFrame#chip {{
            background: {t['chip_bg']};
            border: 1px solid {t['chip_border']};
            border-radius: {'10px' if compact else '12px'};
            color: {t['text_primary']};
            padding: {chip_pad};
            font-size: {'10px' if compact else '11.5px'};
            font-weight: 600;
        }}
        QFrame#chip {{ padding: 0px; }}
        QFrame#chip QLabel {{ border: none; background: transparent; padding: 0px; font-size: {'10px' if compact else '11.5px'}; font-weight: 600; }}
        QFrame#chip QLabel#chipKey {{ color: {t['text_caption']}; font-weight: 500; }}
        QLabel#currentExpLabel {{ color: {t['accent']}; border-color: {t['chip_ok_border']}; }}
        QLabel#chip[tone="warn"] {{ background: {t['chip_warn_bg']}; border-color: {t['chip_warn_border']}; color: {t['eta']}; }}
        QLabel#chip[tone="up"] {{ background: {t['delta_up_bg']}; color: {t['delta_up_fg']}; }}
        QLabel#chip[tone="down"] {{ background: {t['delta_down_bg']}; color: {t['delta_down_fg']}; }}
        QLabel#chip[tone="meso"] {{ color: {t['meso']}; }}
        QLabel#chip[tone="ok"] {{ color: {t['accent']}; border-color: {t['chip_ok_border']}; }}
        QFrame#chip QLabel#chipMeso {{ color: {t['meso']}; }}
        QPushButton#chipBtn {{
            background: {t['chip_bg']};
            color: {t['text_caption']};
            border: 1px solid {t['chip_border']};
            border-radius: 12px;
            padding: 4px 10px;
            min-height: 0px;
            font-size: 11.5px;
            font-weight: 600;
        }}
        QPushButton#chipBtn:checked {{ color: {t['accent']}; border-color: {t['chip_ok_border']}; background: {t['chip_bg']}; }}
        QPushButton#chipBtn:hover {{ background: {t['glass_btn_hover']}; }}
        QPushButton#chipMore {{
            background: transparent;
            color: {t['text_caption']};
            border: none;
            padding: 4px 4px;
            min-height: 0px;
            font-size: 11.5px;
            font-weight: 600;
        }}
        QPushButton#chipMore:hover {{ color: {t['text_title']}; background: transparent; }}

        QPushButton {{
            background: {t['glass_btn_bg']};
            color: {t['text_primary']};
            border: 1px solid {t['glass_btn_border']};
            border-radius: {btn_radius};
            padding: {btn_pad};
            min-height: {min_h};
            font-size: {btn_font};
            font-weight: 600;
        }}
        QPushButton:hover {{ background: {t['glass_btn_hover']}; }}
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
            color: {t['text_caption']};
            border: none;
            border-radius: {pill_radius};
            padding: {pill_pad};
            min-height: 0px;
            font-size: {pill_font};
            font-weight: 600;
        }}
        QPushButton#headerPillBtn:hover {{ background: {t['pill_btn_hover']}; }}
        QPushButton#headerPillBtn:pressed {{ background: {t['pill_btn_pressed']}; }}
        QPushButton#headerPillBtn:checked {{
            background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {t['seg_on_top']}, stop:1 {t['seg_on_bottom']});
            color: {t['seg_on_fg']};
        }}

        QPushButton#toggle {{
            background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {t['cta_top']}, stop:1 {t['cta_bottom']});
            color: {t['cta_ink']};
            font-weight: 700;
            font-size: {cta_font};
            border: 1px solid {t['cta_border']};
            border-radius: {btn_radius};
            padding: {btn_pad};
            min-height: {min_h};
        }}
        QPushButton#toggle:hover {{
            background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {t['cta_hover_top']}, stop:1 {t['cta_hover_bottom']});
        }}

        QPushButton#close {{
            background: {t['round_bg']};
            border: 1px solid {t['round_border']};
            color: {t['close_fg']};
            border-radius: {close_radius};
            padding: 0;
            min-height: 0px;
            font-size: {close_font};
            font-weight: 600;
        }}
        QPushButton#close:hover {{ background: #ff5f57; color: #ffffff; border-color: #ff5f57; }}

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
