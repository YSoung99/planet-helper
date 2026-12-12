import json
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QAbstractButton, QCheckBox, QComboBox, QDialog, QInputDialog, QLabel,
    QLineEdit, QMessageBox, QPushButton, QSpinBox, QTableWidget, QWidget,
)

import display_panel
import liquid_glass
import linux_app
import mac_app
import tracker
from tests.controller_case import ControllerCase


def _luminance(color):
    def channel(value):
        value /= 255
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4
    return 0.2126 * channel(color.red()) + 0.7152 * channel(color.green()) + 0.0722 * channel(color.blue())


def _contrast(first, second):
    high, low = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _text_contrasts(dialog):
    """Contrast of each visible text widget's stylesheet text color against its rendered fill.

    The text color comes from the polished palette, not from glyph pixels, so font
    fallback and antialiasing on CI runners cannot change the result.
    """
    dialog.adjustSize()
    image = dialog.grab().toImage()
    results = []
    for widget in dialog.findChildren(QWidget):
        if not isinstance(widget, (QLabel, QAbstractButton, QComboBox, QLineEdit, QSpinBox)):
            continue
        if not widget.isVisibleTo(dialog) or isinstance(widget, QLabel) and not widget.text():
            continue
        origin = widget.mapTo(dialog, widget.rect().topLeft())
        inner = widget.rect().adjusted(3, 3, -3, -3).translated(origin)
        counts = {}
        for y in range(inner.top(), inner.bottom() + 1):
            for x in range(inner.left(), inner.right() + 1):
                rgb = image.pixel(x, y) & 0xFFFFFF
                counts[rgb] = counts.get(rgb, 0) + 1
        if not counts:
            continue
        background = QColor(max(counts, key=counts.get))
        text_color = widget.palette().color(widget.foregroundRole())
        results.append((type(widget).__name__, widget.objectName() or getattr(widget, 'text', lambda: '')(),
                        _contrast(text_color, background)))
    return results


def _os_palette(dark):
    palette = QPalette()
    window, text, base = ('#1e1e1e', '#ffffff', '#2d2d2d') if dark else ('#ececec', '#000000', '#ffffff')
    for role, color in ((QPalette.ColorRole.Window, window), (QPalette.ColorRole.Button, window),
                        (QPalette.ColorRole.Base, base), (QPalette.ColorRole.WindowText, text),
                        (QPalette.ColorRole.Text, text), (QPalette.ColorRole.ButtonText, text)):
        palette.setColor(role, QColor(color))
    return palette


class LiquidGlassSettingsTests(unittest.TestCase):
    def test_theme_setting_validates_survives_relaunch_and_preserves_omitted(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'settings.json'
            path.write_text(json.dumps(dict(level=170, compact=True)), encoding='utf-8')
            clean, warning = tracker.load_settings(path)
            self.assertIsNone(warning)
            self.assertNotIn('theme', clean)

            for theme in ('dark', 'light', 'system'):
                with self.subTest(theme=theme):
                    path.write_text(json.dumps(dict(level=170, theme=theme)), encoding='utf-8')
                    clean, warning = tracker.load_settings(path)
                    self.assertIsNone(warning)
                    self.assertEqual(clean['theme'], theme)

        with tempfile.TemporaryDirectory() as folder, patch.object(tracker, 'log_error'):
            path = Path(folder) / 'settings.json'
            for bad_theme in ('neon', 123, True, None):
                with self.subTest(bad_theme=bad_theme):
                    path.write_text(json.dumps(dict(level=170, theme=bad_theme)), encoding='utf-8')
                    clean, warning = tracker.load_settings(path)
                    self.assertEqual(clean, dict(level=170))
                    self.assertIsNotNone(warning)


class LiquidGlassBlurRegionTests(unittest.TestCase):
    def test_rounded_blur_region_bounds_and_corner_insets(self):
        region = liquid_glass.rounded_blur_region(360, 180, 20)
        self.assertTrue(region)
        self.assertEqual(len(region) % 4, 0)
        rects = [tuple(region[i:i + 4]) for i in range(0, len(region), 4)]
        for x, y, w, h in rects:
            self.assertGreaterEqual(x, 0)
            self.assertGreaterEqual(y, 0)
            self.assertGreater(w, 0)
            self.assertGreater(h, 0)
            self.assertLessEqual(x + w, 360)
            self.assertLessEqual(y + h, 180)
        top_x, top_y, top_w, _ = rects[0]
        self.assertEqual(top_y, 0)
        self.assertGreater(top_x, 0)
        self.assertLess(top_w, 360)
        mid_x, mid_y, mid_w, mid_h = next(r for r in rects if r[1] == 20)
        self.assertEqual((mid_x, mid_w, mid_h), (0, 360, 140))
        self.assertEqual(liquid_glass.rounded_blur_region(0, 100, 10), [])
        self.assertEqual(liquid_glass.rounded_blur_region(100, 100, 0), [0, 0, 100, 100])


class LiquidGlassPlatformHooksTests(unittest.TestCase):
    def _fake_objc(self, frame):
        content = types.SimpleNamespace(frame=lambda: (0, 0, 360, 180), superview=lambda: frame)
        window = types.SimpleNamespace(
            contentView=lambda: content,
            setAppearance_=lambda app: setattr(window, 'appearance', app),
            setOpaque_=lambda flag: setattr(window, 'opaque', flag),
            setBackgroundColor_=lambda color: setattr(window, 'bg', color),
            setHasShadow_=lambda flag: setattr(window, 'shadow', flag),
        )
        view = types.SimpleNamespace(window=lambda: window)
        fake_objc = types.SimpleNamespace(objc_object=lambda c_void_p: view)
        return fake_objc, window

    def test_mac_apply_glass_uses_ns_glass_effect_view_and_falls_back(self):
        class FakeFrame:
            def __init__(self):
                self._subs = []
                self.wants_layer = False
                self._layer = types.SimpleNamespace(
                    radius=None,
                    masked=None,
                    setCornerRadius_=lambda r: setattr(self._layer, 'radius', r),
                    setMasksToBounds_=lambda b: setattr(self._layer, 'masked', b),
                )

            def subviews(self):
                return list(self._subs)

            def addSubview_positioned_relativeTo_(self, sub, pos, rel):
                self._subs.append(sub)

            def setWantsLayer_(self, flag):
                self.wants_layer = flag

            def layer(self):
                return self._layer

        class FakeGlassView:
            @classmethod
            def alloc(cls):
                return cls()

            def initWithFrame_(self, rect):
                self.frame = rect
                return self

            def setAutoresizingMask_(self, mask):
                self.mask = mask

            def setFrame_(self, rect):
                self.frame = rect

            def setStyle_(self, style):
                self.style = style

            def setCornerRadius_(self, radius):
                self.corner_radius = radius

            def setTintColor_(self, color):
                self.tint = color

        class FakeVisualView:
            @classmethod
            def alloc(cls):
                return cls()

            def initWithFrame_(self, rect):
                self.frame = rect
                self._layer = types.SimpleNamespace(
                    setCornerRadius_=lambda r: setattr(self._layer, 'radius', r),
                    setMasksToBounds_=lambda b: setattr(self._layer, 'masked', b),
                )
                return self

            def setBlendingMode_(self, mode):
                self.blending = mode

            def setState_(self, state):
                self.state = state

            def setAutoresizingMask_(self, mask):
                self.mask = mask

            def setWantsLayer_(self, flag):
                self.wants_layer = flag

            def setFrame_(self, rect):
                self.frame = rect

            def setMaterial_(self, material):
                self.material = material

            def layer(self):
                return self._layer

        widget = types.SimpleNamespace(winId=lambda: 12345)

        frame1 = FakeFrame()
        fake_objc1, win1 = self._fake_objc(frame1)
        fake_appkit_liquid = types.SimpleNamespace(
            NSAppearanceNameAqua='Aqua',
            NSAppearanceNameDarkAqua='DarkAqua',
            NSAppearance=types.SimpleNamespace(appearanceNamed_=lambda name: f'Appearance({name})'),
            NSColor=types.SimpleNamespace(
                colorWithSRGBRed_green_blue_alpha_=lambda r, g, b, a: ('rgba', r, g, b, round(a, 3)),
                clearColor=lambda: 'clear',
            ),
            NSWindowBelow=-1,
            NSGlassEffectView=FakeGlassView,
            NSGlassEffectViewStyleRegular=0,
            NSVisualEffectView=FakeVisualView,
        )
        with patch.dict(sys.modules, {'AppKit': fake_appkit_liquid, 'objc': fake_objc1}):
            backend = mac_app.apply_glass(widget, 20, theme='light', opacity=0.8)
            self.assertEqual(backend, 'liquid')
            self.assertEqual(win1.appearance, 'Appearance(Aqua)')
            effect = frame1.subviews()[0]
            self.assertIsInstance(effect, FakeGlassView)
            self.assertEqual(effect.style, 0)
            self.assertEqual(effect.corner_radius, 20.0)
            self.assertEqual(effect.tint[0], 'rgba')
            self.assertFalse(win1.opaque)
            self.assertTrue(win1.shadow)
            self.assertTrue(frame1.wants_layer)
            self.assertEqual(frame1.layer().radius, 20.0)
            self.assertTrue(frame1.layer().masked)

            # Re-applying dark theme reuses the same NSGlassEffectView without duplicating subviews.
            backend2 = mac_app.apply_glass(widget, 20, theme='dark', opacity=0.9)
            self.assertEqual(backend2, 'liquid')
            self.assertEqual(len(frame1.subviews()), 1)
            self.assertEqual(win1.appearance, 'Appearance(DarkAqua)')

        frame2 = FakeFrame()
        fake_objc2, win2 = self._fake_objc(frame2)
        fake_appkit_legacy = types.SimpleNamespace(
            NSAppearanceNameAqua='Aqua',
            NSAppearanceNameDarkAqua='DarkAqua',
            NSAppearance=types.SimpleNamespace(appearanceNamed_=lambda name: f'Appearance({name})'),
            NSColor=fake_appkit_liquid.NSColor,
            NSWindowBelow=-1,
            NSVisualEffectView=FakeVisualView,
        )
        with patch.dict(sys.modules, {'AppKit': fake_appkit_legacy, 'objc': fake_objc2}):
            backend3 = mac_app.apply_glass(widget, 18, theme='dark', opacity=0.9)
            self.assertEqual(backend3, 'blur')
            effect3 = frame2.subviews()[0]
            self.assertIsInstance(effect3, FakeVisualView)
            self.assertEqual(effect3.material, 13)
            self.assertEqual(effect3.layer().radius, 18.0)

    def test_linux_apply_kwin_blur_sets_cardinal_region_property(self):
        recorded = {}

        class FakeWindow:
            def change_property(self, atom, prop_type, fmt, data):
                recorded['call'] = (atom, prop_type, fmt, list(data))

        class FakeDisplay:
            def create_resource_object(self, kind, wid):
                recorded['resource'] = (kind, wid)
                return FakeWindow()

            def intern_atom(self, name):
                return f'ATOM:{name}'

            def sync(self):
                recorded['synced'] = True

            def close(self):
                recorded['closed'] = True

        fake_xlib = types.SimpleNamespace(
            Xatom=types.SimpleNamespace(CARDINAL='CARDINAL'),
            display=types.SimpleNamespace(Display=FakeDisplay),
        )
        widget = types.SimpleNamespace(winId=lambda: 777, width=lambda: 360, height=lambda: 180)
        with patch.dict(sys.modules, {'Xlib': fake_xlib, 'Xlib.Xatom': fake_xlib.Xatom, 'Xlib.display': fake_xlib.display}):
            ok = linux_app.apply_kwin_blur(widget, 20)
        self.assertTrue(ok)
        self.assertEqual(recorded['resource'], ('window', 777))
        self.assertEqual(recorded['call'][0], 'ATOM:_KDE_NET_WM_BLUR_BEHIND_REGION')
        self.assertEqual(recorded['call'][1], 'CARDINAL')
        self.assertEqual(recorded['call'][2], 32)
        self.assertTrue(recorded['synced'])
        self.assertTrue(recorded['closed'])


class LiquidGlassWidgetAndThemeTests(ControllerCase):

    def test_theme_switching_persists_survives_restart_and_updates_menu(self):
        c = self.c
        self.assertEqual(c.theme, 'dark')
        self.assertEqual(c.resolved_theme, 'dark')

        menu = c.build_context_menu()
        self.addCleanup(menu.deleteLater)
        top_labels = [a.text() for a in menu.actions() if not a.isSeparator()]
        self.assertEqual(top_labels, ['사냥 기록 비교', '측정·화면', '게임 인식', '메소·버프', '기록·백업', '도움말·권한', '종료'])
        screen_menu = next(a for a in menu.actions() if a.text() == '측정·화면').menu()
        theme_menu = next(a for a in screen_menu.actions() if a.text() == '테마').menu()
        theme_actions = {a.text(): a for a in theme_menu.actions()}
        self.assertTrue(theme_actions['다크'].isChecked())
        self.assertFalse(theme_actions['라이트'].isChecked())

        theme_actions['라이트'].trigger()
        self.assertEqual(c.theme, 'light')
        self.assertEqual(c.resolved_theme, 'light')
        clean, warning = tracker.load_settings(tracker.BASE / 'settings.json')
        self.assertIsNone(warning)
        self.assertEqual(clean['theme'], 'light')

        restored = mac_app.Controller(self.app, start_worker=False, restore=True)
        restored.timer.stop()
        try:
            self.assertEqual(restored.theme, 'light')
            self.assertEqual(restored.resolved_theme, 'light')
            menu2 = restored.build_context_menu()
            self.addCleanup(menu2.deleteLater)
            screen2 = next(a for a in menu2.actions() if a.text() == '측정·화면').menu()
            theme2 = next(a for a in screen2.actions() if a.text() == '테마').menu()
            actions2 = {a.text(): a for a in theme2.actions()}
            self.assertTrue(actions2['라이트'].isChecked())
        finally:
            restored.key_repeat.shutdown()
            restored.start_captures.close()
            restored.window.hide()
            restored.window.deleteLater()
            self.app.processEvents()

        # System theme live sync updates only when mode == 'system'.
        c.set_theme('system')
        with patch('liquid_glass.resolve_theme', return_value='light'):
            c.on_system_theme_changed()
            self.assertEqual(c.resolved_theme, 'light')
        c.set_theme('dark')
        with patch('liquid_glass.resolve_theme', return_value='light'):
            c.on_system_theme_changed()
            self.assertEqual(c.resolved_theme, 'dark')

    def test_only_a_blurred_dark_frame_turns_into_glass(self):
        from PySide6.QtCore import QRect
        from PySide6.QtGui import QImage, QPainter

        def center_alpha(theme, backend):
            image = QImage(200, 120, QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(0)
            painter = QPainter(image)
            liquid_glass.paint_window_shell(
                painter, QRect(0, 0, 200, 120), 14, theme=theme, opacity=0.9, backend=backend,
            )
            painter.end()
            return image.pixelColor(100, 60).alpha()

        solid = center_alpha('dark', 'solid')
        self.assertAlmostEqual(solid, round(0.9 * 255), delta=1)
        for backend in liquid_glass.GLASS_BACKENDS:
            glass = center_alpha('dark', backend)
            # The glass frame keeps 80% of the solid alpha (darker than the old 50%).
            self.assertLess(glass, solid * 0.9)
            self.assertGreater(glass, solid * 0.7)
            self.assertAlmostEqual(glass, solid * liquid_glass.GLASS_FRAME_ALPHA, delta=2)
            self.assertEqual(center_alpha('light', backend), center_alpha('light', 'solid'))

    def test_glass_switch_behaves_like_qcheckbox_and_renders(self):
        c = self.c
        self.assertIsInstance(c.auto_checkbox, QCheckBox)
        self.assertIsInstance(c.auto_checkbox, liquid_glass.GlassSwitch)
        self.assertTrue(c.auto_checkbox.isChecked())

        prev = c.auto_checkbox.blockSignals(True)
        c.auto_checkbox.setChecked(False)
        c.auto_checkbox.blockSignals(prev)
        self.assertTrue(c.auto_hud)
        self.assertFalse(c.auto_checkbox.isChecked())
        self.assertEqual(c.auto_checkbox._progress, 0.0)

        c.auto_checkbox.setChecked(True)
        self.assertTrue(c.auto_hud)
        c.auto_checkbox.click()
        self.assertFalse(c.auto_hud)
        if c.compact:
            c.toggle_display()
        c.window.show()
        self.app.processEvents()
        pix = c.auto_checkbox.grab()
        self.assertFalse(pix.isNull())

    def test_pill_controls_are_fully_rounded_in_both_views_and_themes(self):
        c = self.c
        c.potion_label.setVisible(True)
        c.compact_potion_chip.setText('물약 8분')
        c.compact_potion_chip.show()
        c.potion_chip.setText('물약 8분')
        c.potion_chip.show()
        c.drive_chip.setText('드라이브 09:19')
        c.drive_chip.show()
        from PySide6.QtWidgets import QPushButton
        update = QPushButton('업데이트')
        display_panel.attach_update_button(c, update)
        self.addCleanup(update.deleteLater)
        for theme in ('dark', 'light'):
            c.set_theme(theme)
            for compact in (True, False):
                if c.compact != compact:
                    c.toggle_display()
                c.window.show()
                self.app.processEvents()
                shown = [w for w in c.window.findChildren(QWidget)
                         if w.objectName() in display_panel.PILL_NAMES and w.isVisibleTo(c.window)]
                shown += [b for b in c.footer_buttons if b.isVisibleTo(c.window)]
                shown += [w for w in (c.compact_meso_chip, c.compact_potion_chip, c.potion_chip, c.drive_chip, update)
                          if w.isVisibleTo(c.window)]
                self.assertGreater(len(shown), 8)
                for widget in shown:
                    key = (theme, compact, widget.objectName(), widget.text() if hasattr(widget, 'text') else '')
                    self.assertGreater(widget.height(), 8, key)
                    self.assertIn(f'border-radius: {widget.height() // 2}px', widget.styleSheet(), key)
                self.assertEqual(c.close_button.width(), c.close_button.height())
                for button in (b for b in c.footer_buttons if b.isVisibleTo(c.window)):
                    self.assertEqual(button.height(), c.toggle_button.height(), (theme, compact, button.text()))

    def test_compact_and_detailed_geometry_and_cards_in_both_themes(self):
        c = self.c
        c.potion_slots = [{'name': '맑은물', 'unit_cost': 1600}]
        c.potion_label.setVisible(True)
        c.potion_label.setText('물약 · 맑은물 12개 (-19,200)')
        c.set_jev_status('JEV로 확인 · 사자왕의 성 · 낮은 성벽3')
        c.set_card_line(c.stall_label, '경험치 멈춤 1분 · JEV 판단: 사냥 중')
        c.buff_has_templates = True
        c.apply_buff_results(0)

        for theme in ('dark', 'light'):
            c.set_theme(theme)
            # Compact view
            if not c.compact:
                c.toggle_display()
            c.window.show()
            self.app.processEvents()
            self.assertEqual(c.window.width(), display_panel.COMPACT_WIDTH)
            self.assertLessEqual(display_panel.COMPACT_WIDTH, 320)
            self.assertLess(c.window.height(), 205)
            self.assertFalse(c.window.grab().isNull())

            # Detailed view
            c.toggle_display()
            self.app.processEvents()
            self.assertEqual(c.window.width(), 640)
            self.assertLess(c.window.height(), 480)
            for line in (c.jev_status, c.stall_label, c.buff_label):
                self.assertTrue(line.isVisibleTo(c.window))
                card = line.parentWidget()
                self.assertTrue(card.rect().contains(line.geometry()), (theme, line.text()))
                self.assertLessEqual(card.mapTo(c.window, card.rect().bottomLeft()).y(), c.window.height())
            self.assertFalse(c.window.grab().isNull())

    def test_first_compact_layout_is_not_shorter_than_its_minimum_size(self):
        # v1.4.49 sized the window before the theme QSS fonts applied, squeezing the big numbers.
        c = self.c
        self.assertTrue(c.compact)
        c.window.show()
        self.app.processEvents()
        self.assertGreaterEqual(c.window.height(), c.window.minimumSizeHint().height())
        self.assertGreaterEqual(c.compact_time.height(), c.compact_time.sizeHint().height())

        (tracker.BASE / 'settings.json').write_text(json.dumps(dict(level=170, theme='light')), encoding='utf-8')
        light = mac_app.Controller(self.app, start_worker=False, restore=True)
        light.timer.stop()
        try:
            self.assertEqual(light.resolved_theme, 'light')
            light.window.show()
            self.app.processEvents()
            self.assertGreaterEqual(light.window.height(), light.window.minimumSizeHint().height())
        finally:
            light.key_repeat.shutdown()
            light.start_captures.close()
            light.window.hide()
            light.window.deleteLater()
            self.app.processEvents()

    def _capture_dialog(self, open_dialog):
        captured = []

        def fake_exec(dialog):
            captured.append((dialog.windowTitle(), _text_contrasts(dialog)))
            return QDialog.DialogCode.Rejected

        with patch.object(QDialog, 'exec', fake_exec):
            open_dialog()
        self.assertEqual(len(captured), 1)
        return captured[0]

    def test_dark_custom_dialogs_keep_readable_text_in_both_themes(self):
        c = self.c
        c.potion_slots = [{'name': '맑은물', 'unit_cost': 1600}]
        for theme in ('dark', 'light'):
            c.set_theme(theme)
            for open_dialog in (c.repeat_settings, c.manage_potion_slots):
                title, contrasts = self._capture_dialog(open_dialog)
                self.assertTrue(contrasts)
                for kind, text, ratio in contrasts:
                    self.assertGreaterEqual(ratio, 4.5, (theme, title, kind, text, round(ratio, 2)))

    def test_standard_dialogs_stay_readable_when_theme_and_os_appearance_differ(self):
        c = self.c
        original = self.app.palette()
        self.addCleanup(self.app.setPalette, original)
        for theme, os_dark in (('light', True), ('dark', False)):
            self.app.setPalette(_os_palette(os_dark))
            c.set_theme(theme)
            message = QMessageBox(QMessageBox.Icon.Information, '사냥 기록 내보내기',
                                  '기록 3개를 저장했어요.', QMessageBox.StandardButton.Ok, c.window)
            text_input = QInputDialog(c.window)
            text_input.setLabelText('닉네임')
            text_input.setTextValue('곰곰스렁')
            number_input = QInputDialog(c.window)
            number_input.setInputMode(QInputDialog.InputMode.IntInput)
            number_input.setLabelText('배경 불투명도 (%)')
            number_input.setIntValue(90)
            for dialog in (message, text_input, number_input):
                self.addCleanup(dialog.deleteLater)
                contrasts = _text_contrasts(dialog)
                self.assertTrue(contrasts)
                for kind, text, ratio in contrasts:
                    self.assertGreaterEqual(ratio, 4.5, (theme, os_dark, kind, text, round(ratio, 2)))

    def test_update_button_layout_in_compact_and_detailed_modes(self):
        c = self.c
        btn = QPushButton('업데이트')
        c.updates = types.SimpleNamespace(release=None)
        display_panel.attach_update_button(c, btn)
        self.assertTrue(c.compact)
        c.window.show()
        self.app.processEvents()
        self.assertEqual(c.window.width(), display_panel.COMPACT_WIDTH)
        self.assertFalse(btn.isVisibleTo(c.window))
        self.assertTrue(c.window.rect().contains(c.header_pill.geometry()))
        self.assertEqual(c.options_button.text(), '설정')

        c.updates.release = object()
        display_panel.sync_update_indicator(c)
        self.assertEqual(c.options_button.text(), '설정•')

        c.toggle_display()
        self.app.processEvents()
        self.assertEqual(c.window.width(), display_panel.DETAILED_WIDTH)
        self.assertTrue(btn.isVisibleTo(c.window))
        self.assertEqual(c.options_button.text(), '설정')
        header_widgets = [c.header_layout.itemAt(i).widget() for i in range(c.header_layout.count())]
        # None is the stretch that pushes the update button, tabs and close button to the right.
        self.assertEqual(header_widgets, [c.title_label, c.version_label, c.footer, None, btn,
                                          c.header_pill, c.close_button])
        self.assertTrue(c.window.rect().contains(c.close_button.geometry()))
        self.assertTrue(c.window.rect().contains(btn.geometry()))
        self.assertTrue(c.window.rect().contains(c.header_pill.geometry()))

    def test_all_custom_dialogs_keep_readable_text_in_both_themes(self):
        from datetime import datetime
        import hud_information
        import meso
        import record_history

        c = self.c
        c.potion_slots = [{'name': '맑은물', 'unit_cost': 1600}]
        balance = meso.SessionMeso()
        balance.observe(10_000_000, active_seconds=0.0)
        balance.observe(13_000_000, threshold=1_000_000, active_seconds=600.0)
        sample_row = dict(
            session_id='20261202-120000-1',
            started=datetime(2026, 12, 2, 12, 0),
            level=169,
            active=600.0,
            idle=0.0,
            character_name='곰곰스렁',
            detected_character='곰곰스렁',
            exp_buff_intervals={},
            level_ups=0,
            meso=3_000_000,
            meso_trade=0,
            meso_large_changes=1,
            meso_seconds=600.0,
            potions={},
            gained=600_000,
            per_minute=1_000.0,
            rate_gain=600_000,
            rate_seconds=600.0,
            gap=0.0,
            gap_gain=0,
            blocked=False,
            stop_reason='',
            suspect_jump=False,
            start_level=169,
            end_level=169,
            start_exp_raw=None,
            end_exp_raw=None,
            changes=[],
            memo='사자왕의 성 · 낮은 성벽2',
            stalls={},
            blocked_ack=False,
            character_inferred=False,
        )
        original = self.app.palette()
        self.addCleanup(self.app.setPalette, original)
        for theme, os_dark in (('dark', False), ('light', True)):
            self.app.setPalette(_os_palette(os_dark))
            c.set_theme(theme)
            for open_dialog in (
                c.repeat_settings,
                c.manage_potion_slots,
                lambda: record_history.classify_meso_dialog(c.window, balance),
                lambda: record_history.show_session_detail(c.window, sample_row),
            ):
                with patch('record_history.load_session_meso', return_value=balance):
                    title, contrasts = self._capture_dialog(open_dialog)
                self.assertTrue(contrasts)
                for kind, text, ratio in contrasts:
                    self.assertGreaterEqual(ratio, 4.5, (theme, title, kind, text, round(ratio, 2)))

            with patch('mac_app.native_overlay'):
                info_dlg = hud_information.build_dialog(c)
            try:
                self.app.processEvents()
                info_contrasts = _text_contrasts(info_dlg)
                self.assertTrue(info_contrasts)
                for kind, text, ratio in info_contrasts:
                    self.assertGreaterEqual(ratio, 4.5, (theme, '인식 정보', kind, text, round(ratio, 2)))
            finally:
                info_dlg.close()
                info_dlg.deleteLater()

            with patch('record_history.collect', return_value=[dict(sample_row)]):
                hist_dlg = record_history.build_dialog(c)
            try:
                hist_dlg.show()
                self.app.processEvents()
                table = hist_dlg.findChild(QTableWidget, 'records')
                self.assertEqual(table.columnCount(), 8)
                hist_contrasts = _text_contrasts(hist_dlg)
                self.assertTrue(hist_contrasts)
                for kind, text, ratio in hist_contrasts:
                    self.assertGreaterEqual(ratio, 4.5, (theme, '사냥 기록 비교', kind, text, round(ratio, 2)))
            finally:
                hist_dlg.close()
                hist_dlg.deleteLater()


if __name__ == '__main__':
    unittest.main()
