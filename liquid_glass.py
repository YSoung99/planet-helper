"""Apple Liquid Glass / Glisse visual tokens, native blur helpers and widgets."""
import sys

from PySide6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QPointF,
    QRectF,
    QSize,
    Qt,
    QVariantAnimation,
)
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QCheckBox, QWidget

VALID_THEMES = ('dark', 'light', 'system')
THEME_LABELS = (
    ('dark', '다크 글래스'),
    ('light', '라이트 글래스'),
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
    'shell_top': (16, 23, 35),
    'shell_bottom': (10, 15, 24),
    'shell_sheen_top': (255, 255, 255, 26),
    'shell_sheen_mid': (255, 255, 255, 5),
    'shell_rim_tl': (255, 255, 255, 138),
    'shell_rim_mid': (255, 255, 255, 42),
    'shell_rim_br': (255, 255, 255, 72),
    'shell_inner_top': (255, 255, 255, 34),
    'card_neutral_top': (255, 255, 255, 28),
    'card_neutral_bottom': (255, 255, 255, 12),
    'card_neutral_sheen': (255, 255, 255, 20),
    'card_neutral_rim_tl': (255, 255, 255, 112),
    'card_neutral_rim_mid': (255, 255, 255, 32),
    'card_neutral_rim_br': (255, 255, 255, 56),
    'card_summary_top': (72, 232, 174, 40),
    'card_summary_bottom': (32, 196, 142, 16),
    'card_summary_sheen': (190, 255, 230, 24),
    'card_summary_rim_tl': (167, 243, 208, 138),
    'card_summary_rim_mid': (110, 231, 183, 44),
    'card_summary_rim_br': (110, 231, 183, 76),
    'pill_top': (255, 255, 255, 24),
    'pill_bottom': (255, 255, 255, 12),
    'pill_rim_tl': (255, 255, 255, 96),
    'pill_rim_mid': (255, 255, 255, 32),
    'pill_rim_br': (255, 255, 255, 52),
    'switch_off_bg': (255, 255, 255, 38),
    'switch_on_bg': (52, 211, 153, 215),
    'switch_off_border': (255, 255, 255, 82),
    'switch_on_border': (167, 243, 208, 180),
    'switch_thumb': (250, 252, 255, 248),
    'switch_thumb_edge': (255, 255, 255, 255),
    'switch_shadow': (0, 0, 0, 90),
    'switch_text': (241, 245, 249, 245),
    'switch_disabled_text': (226, 232, 240, 125),
    'text_primary': '#f4f7fb',
    'text_title': '#f8fafc',
    'text_section': '#f5f7fa',
    'text_muted': 'rgba(226,234,244,185)',
    'text_caption': 'rgba(203,214,228,168)',
    'text_disabled': 'rgba(226,234,244,100)',
    'primary_stat': '#8ef5c8',
    'stat_value': '#f8fafc',
    'metric': '#eef3f9',
    'projected': '#9fb5c8',
    'meso': '#fde68a',
    'eta': '#fcd38d',
    'potion': '#93c5fd',
    'current_exp': '#8ef5c8',
    'jev': '#c4b5fd',
    'status_active': '#8ef5c8',
    'status_warn': '#fbbf77',
    'status_idle': '#94a3b8',
    'btn_bg': 'rgba(255,255,255,26)',
    'btn_border': 'rgba(255,255,255,52)',
    'btn_hover': 'rgba(255,255,255,44)',
    'btn_pressed': 'rgba(255,255,255,64)',
    'btn_checked_bg': 'rgba(52,211,153,58)',
    'btn_checked_fg': '#c7f9e3',
    'btn_checked_border': 'rgba(110,231,183,115)',
    'btn_disabled_bg': 'rgba(255,255,255,10)',
    'btn_disabled_border': 'rgba(255,255,255,20)',
    'pill_btn_hover': 'rgba(255,255,255,38)',
    'pill_btn_pressed': 'rgba(255,255,255,58)',
    'cta_bg': '#34d399',
    'cta_hover': '#5eead4',
    'cta_fg': '#04251a',
    'cta_run_bg': '#f5b762',
    'cta_run_hover': '#fbc980',
    'cta_run_fg': '#321c04',
    'close_fg': 'rgba(235,241,247,168)',
    'spin_bg': 'rgba(255,255,255,26)',
    'spin_border': 'rgba(255,255,255,48)',
    'prompt_bg': 'rgba(251,191,119,38)',
    'prompt_fg': '#fde3b5',
    'prompt_border': 'rgba(251,191,119,78)',
    'meso_prompt_bg': 'rgba(253,230,138,32)',
    'meso_prompt_fg': '#fef08a',
    'meso_prompt_border': 'rgba(253,230,138,78)',
    'menu_bg': 'rgba(22,28,38,242)',
    'menu_fg': '#f1f5f9',
    'menu_border': 'rgba(255,255,255,44)',
    'menu_selected_bg': 'rgba(52,211,153,72)',
    'menu_selected_fg': '#ffffff',
    'menu_disabled': 'rgba(226,234,244,110)',
    'menu_sep': 'rgba(255,255,255,28)',
    'dialog_bg': '#161c26',
    'field_bg': '#25303d',
    'field_border': '#35465b',
}

LIGHT_TOKENS = {
    'shell_top': (245, 249, 255),
    'shell_bottom': (230, 238, 250),
    'shell_sheen_top': (255, 255, 255, 58),
    'shell_sheen_mid': (255, 255, 255, 10),
    'shell_rim_tl': (255, 255, 255, 235),
    'shell_rim_mid': (255, 255, 255, 115),
    'shell_rim_br': (255, 255, 255, 165),
    'shell_inner_top': (255, 255, 255, 125),
    'card_neutral_top': (255, 255, 255, 68),
    'card_neutral_bottom': (255, 255, 255, 28),
    'card_neutral_sheen': (255, 255, 255, 42),
    'card_neutral_rim_tl': (255, 255, 255, 215),
    'card_neutral_rim_mid': (255, 255, 255, 92),
    'card_neutral_rim_br': (255, 255, 255, 132),
    'card_summary_top': (52, 211, 153, 52),
    'card_summary_bottom': (16, 185, 129, 22),
    'card_summary_sheen': (255, 255, 255, 48),
    'card_summary_rim_tl': (255, 255, 255, 225),
    'card_summary_rim_mid': (52, 211, 153, 96),
    'card_summary_rim_br': (255, 255, 255, 140),
    'pill_top': (255, 255, 255, 76),
    'pill_bottom': (255, 255, 255, 34),
    'pill_rim_tl': (255, 255, 255, 220),
    'pill_rim_mid': (255, 255, 255, 96),
    'pill_rim_br': (255, 255, 255, 145),
    'switch_off_bg': (15, 23, 42, 46),
    'switch_on_bg': (16, 185, 129, 230),
    'switch_off_border': (255, 255, 255, 150),
    'switch_on_border': (5, 150, 105, 180),
    'switch_thumb': (255, 255, 255, 252),
    'switch_thumb_edge': (255, 255, 255, 255),
    'switch_shadow': (15, 23, 42, 48),
    'switch_text': (11, 19, 32, 245),
    'switch_disabled_text': (51, 65, 85, 120),
    'text_primary': '#0b1320',
    'text_title': '#0b1320',
    'text_section': '#0b1320',
    'text_muted': 'rgba(15,23,42,208)',
    'text_caption': 'rgba(30,41,59,188)',
    'text_disabled': 'rgba(30,41,59,115)',
    'primary_stat': '#065f46',
    'stat_value': '#0b1320',
    'metric': '#111c2d',
    'projected': '#475569',
    'meso': '#92400e',
    'eta': '#92400e',
    'potion': '#1e40af',
    'current_exp': '#065f46',
    'jev': '#5b21b6',
    'status_active': '#065f46',
    'status_warn': '#92400e',
    'status_idle': '#475569',
    'btn_bg': 'rgba(255,255,255,78)',
    'btn_border': 'rgba(255,255,255,155)',
    'btn_hover': 'rgba(255,255,255,126)',
    'btn_pressed': 'rgba(255,255,255,165)',
    'btn_checked_bg': 'rgba(16,185,129,56)',
    'btn_checked_fg': '#064e3b',
    'btn_checked_border': 'rgba(16,185,129,145)',
    'btn_disabled_bg': 'rgba(255,255,255,36)',
    'btn_disabled_border': 'rgba(255,255,255,72)',
    'pill_btn_hover': 'rgba(255,255,255,88)',
    'pill_btn_pressed': 'rgba(255,255,255,130)',
    'cta_bg': '#10b981',
    'cta_hover': '#059669',
    'cta_fg': '#ffffff',
    'cta_run_bg': '#f59e0b',
    'cta_run_hover': '#d97706',
    'cta_run_fg': '#ffffff',
    'close_fg': 'rgba(30,41,59,190)',
    'spin_bg': 'rgba(255,255,255,82)',
    'spin_border': 'rgba(255,255,255,150)',
    'prompt_bg': 'rgba(245,158,11,48)',
    'prompt_fg': '#78350f',
    'prompt_border': 'rgba(217,119,6,110)',
    'meso_prompt_bg': 'rgba(234,179,8,50)',
    'meso_prompt_fg': '#713f12',
    'meso_prompt_border': 'rgba(202,138,4,110)',
    'menu_bg': 'rgba(246,249,254,228)',
    'menu_fg': '#0b1320',
    'menu_border': 'rgba(255,255,255,180)',
    'menu_selected_bg': 'rgba(16,185,129,56)',
    'menu_selected_fg': '#064e3b',
    'menu_disabled': 'rgba(51,65,85,115)',
    'menu_sep': 'rgba(15,23,42,24)',
    'dialog_bg': '#f6f9fe',
    'field_bg': '#ffffff',
    'field_border': '#c5cfdb',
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


def _bevel_pen(rect, tl_rgba, mid_rgba, br_rgba, width=1.0):
    gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
    gradient.setColorAt(0.0, _rgba(tl_rgba))
    gradient.setColorAt(0.45, _rgba(mid_rgba))
    gradient.setColorAt(1.0, _rgba(br_rgba))
    return QPen(gradient, width)


def paint_window_shell(painter, rect, radius, *, theme='dark', opacity=0.90, backend='solid'):
    """Paint translucent outer Liquid Glass glaze, top sheen, and directional bevel."""
    tokens = get_tokens(theme)
    is_light = theme == 'light'
    if backend == 'liquid':
        alpha_scale = 0.08 if is_light else 0.26
    elif backend == 'blur':
        alpha_scale = 0.30 if is_light else 0.54
    else:
        alpha_scale = 0.72 if is_light else 0.88
    opacity = max(0.2, min(1.0, float(opacity)))

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    outer_rect = QRectF(rect).adjusted(0.5, 0.5, -0.5, -0.5)
    path = QPainterPath()
    path.addRoundedRect(outer_rect, radius, radius)

    top_rgb = tokens['shell_top']
    bottom_rgb = tokens['shell_bottom']
    top_alpha = max(14, min(255, round(opacity * 255 * alpha_scale)))
    bottom_alpha = max(12, min(255, round(opacity * 255 * min(1.0, alpha_scale * 1.06))))
    fill_grad = QLinearGradient(outer_rect.topLeft(), outer_rect.bottomLeft())
    fill_grad.setColorAt(0.0, QColor(*top_rgb, top_alpha))
    fill_grad.setColorAt(1.0, QColor(*bottom_rgb, bottom_alpha))
    painter.fillPath(path, fill_grad)

    painter.save()
    painter.setClipPath(path)
    sheen_rect = QRectF(outer_rect.left(), outer_rect.top(), outer_rect.width(), outer_rect.height() * 0.42)
    sheen = QLinearGradient(sheen_rect.topLeft(), sheen_rect.bottomLeft())
    sheen.setColorAt(0.0, _rgba(tokens['shell_sheen_top']))
    sheen.setColorAt(0.55, _rgba(tokens['shell_sheen_mid']))
    sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
    painter.fillRect(sheen_rect, sheen)
    painter.restore()

    inner_rect = outer_rect.adjusted(1.0, 1.0, -1.0, -1.0)
    inner_radius = max(1.0, radius - 1.0)
    inner_grad = QLinearGradient(inner_rect.topLeft(), QPointF(inner_rect.left(), inner_rect.top() + inner_rect.height() * 0.45))
    inner_grad.setColorAt(0.0, _rgba(tokens['shell_inner_top']))
    inner_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
    painter.setPen(QPen(inner_grad, 1.0))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(inner_rect, inner_radius, inner_radius)

    painter.setPen(_bevel_pen(outer_rect, tokens['shell_rim_tl'], tokens['shell_rim_mid'], tokens['shell_rim_br']))
    painter.drawPath(path)
    painter.restore()


class GlassCard(QWidget):
    """Frosted Liquid Glass surface card with luminous top sheen and specular rim."""

    def __init__(self, variant='neutral', radius=14, parent=None):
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

        fill = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        fill.setColorAt(0.0, _rgba(tokens[prefix + 'top']))
        fill.setColorAt(1.0, _rgba(tokens[prefix + 'bottom']))
        painter.fillPath(path, fill)

        painter.save()
        painter.setClipPath(path)
        sheen_rect = QRectF(rect.left(), rect.top(), rect.width(), rect.height() * 0.38)
        sheen = QLinearGradient(sheen_rect.topLeft(), sheen_rect.bottomLeft())
        sheen.setColorAt(0.0, _rgba(tokens[prefix + 'sheen']))
        sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillRect(sheen_rect, sheen)
        painter.restore()

        painter.setPen(_bevel_pen(
            rect,
            tokens[prefix + 'rim_tl'],
            tokens[prefix + 'rim_mid'],
            tokens[prefix + 'rim_br'],
        ))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)


class GlassPillGroup(QWidget):
    """Unified capsule glass container for compact header utility actions."""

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
        radius = rect.height() / 2.0
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)

        fill = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        fill.setColorAt(0.0, _rgba(tokens['pill_top']))
        fill.setColorAt(1.0, _rgba(tokens['pill_bottom']))
        painter.fillPath(path, fill)

        painter.setPen(_bevel_pen(rect, tokens['pill_rim_tl'], tokens['pill_rim_mid'], tokens['pill_rim_br']))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)


class GlassSwitch(QCheckBox):
    """Animated Liquid Glass pill toggle switch compatible with QCheckBox APIs."""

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

        # Glossy capsule thumb (stretches subtly while pressed like Liquid Glass).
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
    """Build complete QSS for the main overlay panel in dark or light Liquid Glass."""
    t = get_tokens(theme)
    btn_pad = '3px 10px' if compact else '5px 12px'
    btn_radius = '9px' if compact else '11px'
    btn_font = '10px' if compact else '12px'
    pill_pad = '2px 8px' if compact else '4px 10px'
    pill_font = '10px' if compact else '11px'
    cta_pad = '4px 13px' if compact else '6px 17px'
    cta_radius = '9px' if compact else '12px'
    cta_font = '11px' if compact else '12px'
    close_radius = '10px' if compact else '11px'
    close_font = '12px' if compact else '13px'

    return f"""
        QWidget {{ color: {t['text_primary']}; font-size: 12px; }}
        QWidget#panel, QWidget#body, QWidget#summaryCard, QWidget#metricsCard, QWidget#recognitionCard, QWidget#headerPill {{
            background: transparent; border: none;
        }}
        QLabel {{ background: transparent; border: none; }}
        QLabel#titleLabel {{ color: {t['text_title']}; font-size: {'14px' if compact else '15px'}; font-weight: 700; }}
        QLabel#versionLabel {{ color: {t['text_caption']}; font-size: 11px; font-weight: 600; }}
        QLabel#sectionTitle {{ color: {t['text_section']}; font-size: 13px; font-weight: 700; }}
        QLabel#muted {{ color: {t['text_muted']}; }}
        QLabel#detailSubtle {{ color: {t['text_muted']}; font-size: 10px; }}
        QLabel#statCaption {{ color: {t['text_caption']}; font-size: 11px; font-weight: 600; }}
        QLabel#metric {{ color: {t['metric']}; font-size: 19px; font-weight: 600; }}
        QLabel#primaryStat {{ color: {t['primary_stat']}; font-size: {'23px' if compact else '24px'}; font-weight: 700; }}
        QLabel#statValue {{ color: {t['stat_value']}; font-size: {'19px' if compact else '20px'}; font-weight: 650; }}
        QLabel#mesoHighlight {{ color: {t['meso']}; font-size: 10px; font-weight: 600; }}
        QLabel#etaLabel {{ color: {t['eta']}; font-size: {'10px' if compact else '11px'}; font-weight: 600; }}
        QLabel#potionLabel {{ color: {t['potion']}; font-size: 10px; font-weight: 600; }}
        QLabel#currentExpLabel {{ color: {t['current_exp']}; font-weight: 600; }}
        QLabel#jevStatusLabel {{ color: {t['jev']}; font-size: 10px; font-weight: 600; }}
        QLabel#stallLabel {{ color: {t['eta']}; font-size: 10px; font-weight: 600; }}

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
            border-radius: 8px;
            padding: {pill_pad};
            min-height: 0px;
            font-size: {pill_font};
            font-weight: 600;
        }}
        QPushButton#headerPillBtn:hover {{ background: {t['pill_btn_hover']}; }}
        QPushButton#headerPillBtn:pressed {{ background: {t['pill_btn_pressed']}; }}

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
            border-radius: 10px;
            text-align: left;
            padding: 5px 10px;
            font-size: 11px;
        }}
        QPushButton#mesoChangePrompt {{
            background: {t['meso_prompt_bg']};
            color: {t['meso_prompt_fg']};
            border: 1px solid {t['meso_prompt_border']};
            border-radius: 10px;
            text-align: left;
            padding: 5px 10px;
            font-size: 11px;
        }}

        QSpinBox {{
            background: {t['spin_bg']};
            color: {t['text_primary']};
            border: 1px solid {t['spin_border']};
            border-radius: 9px;
            padding: 3px 6px;
        }}

        QMenu {{
            background: {t['menu_bg']};
            color: {t['menu_fg']};
            border: 1px solid {t['menu_border']};
            border-radius: 12px;
            padding: 6px;
        }}
        QMenu::item {{ padding: 6px 26px 6px 22px; border-radius: 8px; }}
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
