"""macOS app: only macOS-specific hooks live here.

Shared behaviour is in qt_controller.py so the Linux app gets the same changes.
"""
import ctypes
import subprocess
import sys

import tracker
from qt_controller import (SharedController, Value, LevelValue, TrackerWindow, Selection,  # noqa: F401
                           WindowImage, WindowSelection, level_mismatch, short_exp, level_eta_text, run_app)


def native_overlay(widget, level=3):
    """Qt owns the event loop; Cocoa only supplies Space membership."""
    from PySide6.QtGui import QGuiApplication
    if QGuiApplication.platformName() != 'cocoa':
        return  # e.g. offscreen diagnostics: winId() is not an NSView pointer there
    import objc
    from AppKit import (NSWindowCollectionBehaviorCanJoinAllSpaces,
                        NSWindowCollectionBehaviorFullScreenAuxiliary)
    view = objc.objc_object(c_void_p=ctypes.c_void_p(int(widget.winId())))
    window = view.window()
    window.setLevel_(level)
    window.setHidesOnDeactivate_(False)
    window.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces |
                                  NSWindowCollectionBehaviorFullScreenAuxiliary)


def apply_glass(widget, radius, *, theme='dark', opacity=0.90):
    """Put Apple's NSGlassEffectView (or NSVisualEffectView fallback) behind Qt's view."""
    import AppKit
    import objc
    view = objc.objc_object(c_void_p=ctypes.c_void_p(int(widget.winId())))
    window = view.window()
    if window is None:
        return None
    content = window.contentView()
    if content is None:
        return None
    frame = content.superview()
    if frame is None:
        return None

    appearance_name = (
        getattr(AppKit, 'NSAppearanceNameAqua', 'NSAppearanceNameAqua')
        if theme == 'light'
        else getattr(AppKit, 'NSAppearanceNameDarkAqua', 'NSAppearanceNameDarkAqua')
    )
    appearance_cls = getattr(AppKit, 'NSAppearance', None)
    if appearance_cls is not None:
        appearance = appearance_cls.appearanceNamed_(appearance_name)
        if appearance is not None:
            window.setAppearance_(appearance)

    opacity = max(0.2, min(1.0, float(opacity)))
    ns_color = AppKit.NSColor
    below = AppKit.NSWindowBelow
    glass_cls = getattr(AppKit, 'NSGlassEffectView', None)
    if glass_cls is not None:
        effect = next((sub for sub in frame.subviews() if isinstance(sub, glass_cls)), None)
        if effect is None:
            effect = glass_cls.alloc().initWithFrame_(content.frame())
            effect.setAutoresizingMask_(2 | 16)
            frame.addSubview_positioned_relativeTo_(effect, below, content)
        effect.setFrame_(content.frame())
        effect.setStyle_(getattr(AppKit, 'NSGlassEffectViewStyleRegular', 0))
        effect.setCornerRadius_(float(radius))
        if theme == 'light':
            tint = ns_color.colorWithSRGBRed_green_blue_alpha_(
                0.96, 0.98, 1.0, max(0.02, min(0.16, opacity * 0.12))
            )
        else:
            tint = ns_color.colorWithSRGBRed_green_blue_alpha_(
                0.06, 0.09, 0.14, max(0.08, min(0.52, opacity * 0.40))
            )
        effect.setTintColor_(tint)
        backend = 'liquid'
    else:
        effect_cls = AppKit.NSVisualEffectView
        effect = next((sub for sub in frame.subviews() if isinstance(sub, effect_cls)), None)
        if effect is None:
            effect = effect_cls.alloc().initWithFrame_(content.frame())
            effect.setBlendingMode_(0)     # behind the window
            effect.setState_(1)            # always active, even when another app is in front
            effect.setAutoresizingMask_(2 | 16)  # follow the window's width and height
            effect.setWantsLayer_(True)
            frame.addSubview_positioned_relativeTo_(effect, below, content)
        effect.setFrame_(content.frame())
        effect.setMaterial_(12 if theme == 'light' else 13)
        layer = effect.layer()
        if layer is not None:
            layer.setCornerRadius_(float(radius))
            layer.setMasksToBounds_(True)
        backend = 'blur'

    for target in (frame, content):
        if hasattr(target, 'setWantsLayer_'):
            target.setWantsLayer_(True)
        target_layer = target.layer() if hasattr(target, 'layer') else None
        if target_layer is not None:
            target_layer.setCornerRadius_(float(radius))
            target_layer.setMasksToBounds_(True)

    window.setOpaque_(False)
    window.setBackgroundColor_(ns_color.clearColor())
    window.setHasShadow_(True)
    if hasattr(window, 'invalidateShadow'):
        window.invalidateShadow()
    return backend


def open_privacy_settings(pane):
    subprocess.Popen(['open', f'x-apple.systempreferences:com.apple.preference.security?{pane}'])


class Controller(SharedController):
    NATIVE_MENU_BAR = True
    CAPTURE_MODULE = 'window_capture'
    CAPTURE_OPTIONS = {}
    CAPTURE_BACKENDS = ('sck-window',)
    REPEAT_NEEDS_PERMISSION = True

    def __init__(self, application, start_worker=True, restore=True, start_repeat=None):
        super().__init__(application, start_worker, restore, start_repeat)
        if getattr(sys, 'frozen', False) and restore and start_worker:
            from update_panel import MacUpdateBackend, UpdatePanel
            from PySide6.QtWidgets import QPushButton
            self.update_button = QPushButton('업데이트')
            self.updates = UpdatePanel(self, MacUpdateBackend())
            self.update_button.clicked.connect(self.updates.show)
            import display_panel
            display_panel.attach_update_button(self, self.update_button)
            self.menu_bar.actions()[0].menu().addAction('업데이트 및 롤백', self.updates.show)

    def show(self):
        super().show()
        if getattr(self, '_icon_applied', False):
            return
        from AppKit import NSApplication, NSImage
        from Foundation import NSBundle

        path = NSBundle.mainBundle().pathForResource_ofType_('PlanetEXP', 'icns')
        if path:
            icon = NSImage.alloc().initWithContentsOfFile_(path)
            if icon is not None:
                NSApplication.sharedApplication().setApplicationIconImage_(icon)
                self._icon_applied = True

    def native_overlay(self, widget, level=3):
        native_overlay(widget, level)

    def apply_glass(self, widget):
        if self.application.platformName() != 'cocoa':
            self.glass_backend = 'solid'
            return False
        try:
            backend = apply_glass(
                widget,
                TrackerWindow.RADIUS,
                theme=getattr(self, 'resolved_theme', 'dark'),
                opacity=getattr(self, 'window_opacity', .90),
            )
            self.glass_backend = backend or 'solid'
            return bool(backend)
        except Exception as exc:  # the plain tinted window still works
            tracker.log_error('창 배경 흐림', exc)
            self.glass_backend = 'solid'
            return False

    def open_path(self, path):
        subprocess.Popen(['open', str(path)])

    def open_records(self):
        from macos_support import open_records
        open_records(tracker.BASE/'records')

    def extra_menu_actions(self, menu):
        menu.addAction('화면 기록 권한', self.show_capture_permission)
        if hasattr(self, 'updates'):
            menu.addAction('업데이트 및 롤백', self.updates.show)

    def has_background_capture_permission(self):
        from macos_support import has_capture_permission
        return has_capture_permission()

    def show_capture_permission(self):
        from PySide6.QtWidgets import QMessageBox
        from macos_support import has_capture_permission
        if has_capture_permission():
            QMessageBox.information(self.window, '화면 기록 권한', '화면 기록 권한이 이미 허용돼 있어요.')
        else:
            self.check_permission()

    def open_missing_repeat_permission(self, state):
        # macOS prompts only once per app; afterwards the request is silent.
        from PySide6.QtWidgets import QMessageBox
        if not state.get('inputMonitoring'):
            pane, name = 'Privacy_ListenEvent', '입력 모니터링'
        elif not state.get('accessibility'):
            pane, name = 'Privacy_Accessibility', state.get('postPermissionName', '손쉬운 사용')
        else:
            QMessageBox.information(self.window, '연타 권한', '연타 권한이 이미 모두 허용돼 있어요.')
            return
        open_privacy_settings(pane)
        # System Settings can open behind a full-screen game, so say where it went.
        QMessageBox.information(self.window, '연타 권한',
            f'시스템 설정의 {name} 화면을 열었어요.\n'
            f'{self.APP_TITLE} 옆 ⓘ 또는 스위치를 눌러 허용해 주세요.\n\n'
            '설정 창이 안 보이면 게임 전체 화면 뒤에 있어요. ⌘+Tab으로 시스템 설정을 골라 주세요.')

    def check_permission(self):
        from PySide6.QtWidgets import QMessageBox
        from macos_support import has_capture_permission, request_capture_permission
        if has_capture_permission(): return True
        if request_capture_permission(): return True
        self.status.set('화면 기록 권한 허용 후 앱 다시 실행')
        answer = QMessageBox.question(self.window, '화면 기록 권한',
            '경험치 숫자를 읽으려면 화면 기록 권한이 필요해요.\n\n'
            '시스템 설정 → 개인정보 보호 및 보안 → 화면 및 시스템 오디오 기록에서\n'
            f'{self.APP_TITLE}을 허용한 뒤 앱을 다시 실행해 주세요.\n\n설정 화면을 열까요?')
        if answer == QMessageBox.StandardButton.Yes:
            open_privacy_settings('Privacy_ScreenCapture')
        return False

    def add_repeat_permission_widgets(self, layout):
        from PySide6.QtWidgets import QLabel, QPushButton
        permissions = QLabel(); permissions.setWordWrap(True)
        def update_permissions(state):
            permissions.setText(state.get('postPermissionName', '손쉬운 사용')+': '+('허용' if state.get('accessibility') else '허용 필요')+
                                '\n입력 모니터링: '+('허용' if state.get('inputMonitoring') else '허용 필요'))
        update_permissions(self.key_repeat.state)
        self.key_repeat.changed.connect(update_permissions)
        layout.addWidget(permissions)
        connect = QPushButton('연타 권한 연결')
        def request_permissions():
            from PySide6.QtCore import QTimer
            self.key_repeat.request_permissions()
            # Give the helper a moment to publish the refreshed permission state.
            QTimer.singleShot(1000, lambda: self.open_missing_repeat_permission(self.key_repeat.state))
        connect.clicked.connect(request_permissions)
        layout.addWidget(connect)
        layout.addWidget(QLabel('시스템 설정에서 플래닛 도우미를 허용해 주세요.\n권한을 바꾼 뒤 앱을 다시 실행해야 할 수 있어요.'))
        return lambda: self.key_repeat.changed.disconnect(update_permissions)


def main():
    run_app(Controller)


if __name__ == '__main__': main()
