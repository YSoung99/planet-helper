"""Adapt the existing capture controller to the QML HUD."""
import json
import os
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QTimer, Qt

_HUD_KEYS = (
    'running', 'statusText', 'statusTone', 'statusDetail', 'recognitionDetail',
    'staleAge', 'observedExp', 'expRemaining', 'expRemainingShort', 'expRemainingPercent',
    'level', 'progress', 'progressKnown', 'eta', 'etaDetail', 'huntTime', 'huntTimeDetail',
    'totalExp', 'minuteGain', 'minuteGainHeld', 'minuteGainTip', 'minuteGainAsOf',
    'expBars', 'mesoChip', 'mesoTone', 'mesoRate', 'mesoTip', 'mesoNet', 'mesoStatus',
    'mesoPrompt', 'potionSummary', 'potionChip', 'potionTip', 'potionCost', 'potionCards',
    'goalChip', 'buffChip', 'mapChip', 'recentAvailable',
    'average', 'averageTip', 'recentSix', 'recentFull', 'recentHeading', 'recentTip',
    'recentHasUnit', 'recentProjected', 'deltaText', 'deltaDown',
    'threeMinuteAverage', 'threeMinuteTip', 'threeMinutePeriod', 'threeMinuteAsOf',
)


def production_channel():
    if sys.platform == 'darwin':
        return bool(getattr(sys, 'frozen', False) and Path(sys.executable).name == 'PlanetHelper')
    return bool(os.environ.get('PLANET_HELPER_INSTALL_ROOT') and not os.environ.get('PLANET_HELPER_QML_INSTALL_ROOT'))


def trial_data_dir():
    env_dir = os.environ.get('PLANET_EXP_DATA_DIR')
    if env_dir:
        return Path(env_dir)
    if sys.platform == 'darwin':
        folder = 'Maple Planet Helper Auto Trial' if production_channel() else 'Maple Planet Helper QML Trial'
        return Path.home() / 'Library' / 'Application Support' / folder
    local_data = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local' / 'share')
    return local_data / 'maple-planet-helper-qml'


class LiveHud:
    def __init__(self, application, hud, data_dir):
        # Native OCR and the controller both resolve their files from this directory.
        os.environ['PLANET_EXP_DATA_DIR'] = str(data_dir)
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        import goals
        import potions
        import tracker
        from qt_controller import level_outlook, short_exp
        from records_backup import atomic_write_json
        from unified_data import DataLock

        self._goals = goals
        self._potions = potions
        self._tracker = tracker
        self._level_outlook = level_outlook
        self._short_exp = short_exp
        self._atomic_write_json = atomic_write_json

        if sys.platform == 'darwin':
            from mac_app import Controller
        else:
            from linux_app import Controller

        class TrialController(Controller):
            APP_TITLE = '플래닛 도우미' if production_channel() else '플래닛 도우미 QML'

            # The QWidget is an invisible owner for native dialogs. Keep its
            # coordinates out of settings and route the native Quit action to QML.
            hud_window = None
            hud_state = None

            def window_settings(self):
                if self.hud_state is not None:
                    return self.hud_state
                state = super().window_settings()
                if self.saved_hud_position is not None:
                    state['position'] = self.saved_hud_position
                return state

            def close(self):
                if self.hud_window is None:
                    return super().close()
                return self.hud_window.close()

        tracker.BASE = data_dir
        self.hud = hud
        self.application = application
        self.closed = False
        self.history_rows = None
        self._exp_session = None
        self._eta_key = None
        self._eta_rate = None
        self.window = None
        self.updates = None
        self._advanced_menu = None
        self._advanced_actions = {}
        self._native_state = None
        self._pref_state = None
        self._exp_bars_key = None
        self._exp_bars_value = []
        self._icon_uri_cache = {}
        self._potion_cards_key = None
        self._potion_cards_value = []
        self._eta_result = None
        self._last_snap = None
        self._reading_cache_key = None
        self._reading_cache_val = ('', '', '', '', 'Lv. —', 0.0)
        self._status_detail_key = None
        self._status_detail_val = ''
        self._potion_cost_key = None
        self._potion_cost_has = False
        self._production = production_channel()
        self._update_supported = self.update_supported()
        self.lock = DataLock(data_dir)
        if not self.lock.acquire():
            raise RuntimeError('QML이 이미 실행 중이에요.')
        try:
            self.controller = TrialController(application, start_worker=False, restore=True, start_repeat=False)
            # Production and its Widgets rollback share one authoritative settings file.
            self._saved_window = (self.controller.window_settings() if self._production
                                  else self.load_window(data_dir))
            self.controller.timer.setTimerType(Qt.TimerType.CoarseTimer)
            self.controller.potion_reader.capture_previews = True
            self.controller.recent_permission = self.controller.has_background_capture_permission()
            from chat_mirror import ChatMirror
            self.chat = ChatMirror(self.controller, data_dir)
            self.worker = threading.Thread(target=self.controller.worker, name='qml-capture', daemon=True)
            c = self.controller
            self._sync_getters = (
                c.repeat_button.isEnabled,
                c.repeat_status.text,
                c.recent_six.text,
                c.six_heading.text,
                c.recent_six.toolTip,
                c.compact_average.text,
                c.compact_average.toolTip,
                c.six_badge.text,
                c.six_badge.property,
                c.six_label.text,
                c.six_label.toolTip,
                c.meso_delta_label.text,
                c.footer.text,
                c.footer.toolTip,
                c.timer_label.text,
                c.time_info.text,
                c.total_label.text,
                c.recent_minute.text,
                c.recent_minute.toolTip,
                c.compact_meso_chip.text,
                c.compact_meso_chip.property,
                c.meso_rate_pill.isHidden,
                c.meso_rate_pill.text,
                c.compact_meso_chip.toolTip,
                c.meso_label.text,
                c.meso_change_prompt.isHidden,
                c.meso_change_prompt.text,
                c.potion_label.isHidden,
                c.potion_label.text,
                c.potion_chip.isHidden,
                c.potion_chip.text,
                c.potion_chip.toolTip,
                c.potion_cost_value.text,
                c.compact_goal_chip.text,
                c.buff_warn_chip.text,
                c.compact_map_chip.text,
                c.recent_button.isEnabled,
                c.jev_status.isHidden,
                c.jev_status.text,
                c.stall_label.isHidden,
                c.stall_label.text,
                c.buff_label.isHidden,
                c.buff_label.text,
                c.drive_chip.isHidden,
                c.drive_chip.text,
            )
            self.controller.timer.timeout.connect(self.sync)
            self.sync()
        except Exception:
            self.dispose()
            raise

    def start(self):
        self.worker.start()
        self.controller.key_repeat.start(resume_enabled=self.controller.resume_repeat)
        QTimer.singleShot(5000, self.controller.window, self.back_up)
        if self.update_supported():
            self.update_panel()

    def back_up(self):
        if not self.closed:
            self.controller.run_auto_backup()

    @staticmethod
    def update_supported():
        return (
            (sys.platform == 'darwin' and getattr(sys, 'frozen', False))
            or (sys.platform.startswith('linux') and (production_channel() or bool(os.environ.get('PLANET_HELPER_QML_INSTALL_ROOT'))))
        )

    def update_panel(self):
        if self.updates is None:
            from qml_update import UpdateController
            from update_panel import UpdatePanel

            if production_channel():
                if sys.platform == 'darwin':
                    from update_panel import MacUpdateBackend
                    backend = MacUpdateBackend()
                else:
                    from linux_updates import LinuxUpdateBackend
                    backend = LinuxUpdateBackend(os.environ['PLANET_HELPER_INSTALL_ROOT'])
            elif sys.platform == 'darwin':
                from qml_update import QmlUpdateBackend
                backend = QmlUpdateBackend()
            else:
                from qml_linux_updates import QmlLinuxUpdateBackend
                backend = QmlLinuxUpdateBackend(os.environ['PLANET_HELPER_QML_INSTALL_ROOT'])
            self.updates = UpdatePanel(UpdateController(self), backend)
        return self.updates

    @staticmethod
    def load_window(data_dir):
        from pathlib import Path

        try:
            data = json.loads((Path(data_dir) / 'qml-window.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        position = data.get('position')
        if (not isinstance(position, list) or len(position) != 2
                or any(type(value) is not int or abs(value) > 100_000 for value in position)):
            position = None
        return {'position': position, 'compact': data.get('compact') is True,
                **({'wide': True} if data.get('wide') is True else {})}

    def window_state(self):
        return self._saved_window

    def attach_window(self, window):
        self.window = self.controller.hud_window = window
        self.position_timer = QTimer(self.controller.window)
        self.position_timer.setSingleShot(True)
        self.position_timer.setInterval(350)
        self.position_timer.timeout.connect(self.save_window)
        for signal in (window.xChanged, window.yChanged, window.compactChanged, window.wideChanged):
            signal.connect(self.schedule_window_save)
        self.schedule_window_save()
        self.hud.preferencesChanged.connect(self.schedule_native_window)
        window.flagsChanged.connect(self.schedule_native_window)
        if self.application.platformName() == 'xcb':
            window.widthChanged.connect(self.schedule_native_window)
            window.heightChanged.connect(self.schedule_native_window)
        self.schedule_native_window()

    def schedule_window_save(self, *_):
        if not self.closed:
            self.controller.hud_state = {
                'position': [self.window.x(), self.window.y()], 'compact': self.window.property('compact'),
                **({'wide': True} if self.window.property('wide') else {}),
            }
            self.position_timer.start()

    def save_window(self):
        if self.window is None:
            return
        state = self.controller.window_settings()
        if state == self._saved_window:
            return
        try:
            if self._production:
                self.controller.save_config()
            else:
                self._atomic_write_json(self.lock.base / 'qml-window.json', state)
            self._saved_window = state
        except OSError as exc:
            self._tracker.log_error('QML 창 위치 저장', exc)

    def schedule_native_window(self, *_):
        if self.window is not None and not self.closed:
            QTimer.singleShot(0, self.window, self.apply_native_window)

    def apply_native_window(self):
        if self.closed:
            return
        c = self.controller
        window = self.window
        platform = self.application.platformName()
        state = (platform, int(window.winId()), c.always_on_top, c.resolved_theme, c.window_opacity)
        if platform == 'xcb':
            state += (window.width(), window.height())
        if state == self._native_state:
            return
        self._native_state = state
        glass = False
        try:
            if platform == 'cocoa':
                from mac_app import apply_glass, native_overlay
                native_overlay(window, 3 if c.always_on_top else 0)
                glass = bool(apply_glass(window, 22, theme=c.resolved_theme, opacity=c.window_opacity))
            elif platform == 'xcb' and sys.platform.startswith('linux'):
                from linux_app import apply_kwin_blur, apply_x11_pin
                try:
                    apply_x11_pin(window, c.always_on_top)
                except Exception as exc:
                    self._tracker.log_error('QML 맨 위 고정', exc)
                glass = bool(apply_kwin_blur(window, 22))
        except Exception as exc:
            self._tracker.log_error('QML 창 효과', exc)
        self.hud.set_preferences(nativeGlass=glass)

    def _update_timer_cadence(self):
        timer = self.controller.timer
        if not timer.isActive():
            return
        c = self.controller
        s = c.session
        active = c.running or (s.started is not None and s.ended is None) or not c.events.empty()
        target = 250 if active else 1000
        if timer.interval() != target:
            timer.setInterval(target)

    def toggle(self):
        self.controller.toggle()
        self.sync()
        self._update_timer_cadence()

    def reset(self):
        self.controller.reset()
        self.sync()
        self._update_timer_cadence()

    def include_recent(self):
        self.controller.start_with_recent()
        self.sync()
        self._update_timer_cadence()

    def set_preference(self, name, value):
        goals = self._goals
        tracker = self._tracker

        c = self.controller
        toggles = {
            'pinned': c.toggle_pin, 'autoMeasure': c.set_auto_measure,
            'recent': c.set_recent_recording, 'burning': c.set_burning,
            'buffWarning': c.set_buff_warn, 'autoHud': c.toggle_auto_hud,
            'jev': c.toggle_jev, 'jevFullScreen': c.set_jev_full_screen,
        }
        if name in toggles:
            toggles[name](bool(value))
        elif name == 'opacity':
            c.window_opacity = max(20, min(100, int(value))) / 100
            c.save_config()
        elif name == 'breakMinutes' and value in goals.BREAK_CHOICES:
            c.set_break_minutes(value)
        elif name == 'theme':
            c.set_theme(str(value))
        elif name == 'manualLevel':
            level = int(value)
            if not c.auto_hud and level in tracker.EXP_TABLE:
                c.level_var.set(level)
                c.change_level()
        elif name == 'repeat' and c.repeat_button.isEnabled():
            c.toggle_repeat()
        self.sync()

    def set_goal(self, text, reusable):
        goals = self._goals

        c = self.controller
        try:
            value = goals.parse_goal(text) if text.strip() else None
        except (ValueError, OverflowError):
            value = None
        if text.strip() and value is None:
            return '목표는 3억, 5000만 또는 숫자로 입력해 주세요.'
        c.set_goal(value)
        c.goal_alerts.default_goal = value if reusable else None
        c.save_config()
        self.sync()
        return ''

    def open_utility(self, action, anchor):
        c = self.controller
        if action == 'advancedHistory':
            c.show_history(anchor=anchor)
            return
        if action == 'appUpdate' and self.update_supported():
            if anchor is not None:
                c.window.move(anchor.position())
            self.update_panel().show()
            return
        if action == 'recordsFolder':
            (self.lock.base / 'records').mkdir(exist_ok=True)
        actions = {
            'recordsFolder': c.open_records, 'info': c.show_information,
            'classifyMeso': c.classify_meso_change,
            'chooseCharacter': c.choose_character, 'expRegion': c.select,
            'mesoRegion': c.select_meso_region, 'potions': c.manage_potion_slots,
            'export': c.export_records, 'import': c.import_records,
            'repeatSettings': c.repeat_settings, 'periodSummary': c.show_period_summary,
            'backupNow': c.backup_records_now, 'jevKey': c.api_key_settings,
        }
        if action == 'capturePermission':
            callback = getattr(c, 'show_capture_permission', None)
        else:
            callback = actions.get(action)
        if callback is not None:
            if anchor is not None:
                c.window.move(anchor.position())
            callback()
            self.sync()

    def advanced_actions(self):
        menu = self.controller.build_context_menu()
        if self._advanced_menu is not None:
            self._advanced_menu.deleteLater()
        self._advanced_menu = menu
        self._advanced_actions = {}
        rows = []

        def visit(group, path):
            for index, action in enumerate(group.actions()):
                if action.isSeparator():
                    continue
                label = action.text()
                key = (*path, index)
                if action.menu() is not None:
                    rows.append({'heading': True, 'label': label, 'key': '', 'enabled': False, 'checked': False})
                    visit(action.menu(), key)
                elif label not in ('종료', '앱 업데이트', '사냥 기록 비교', '업데이트 및 롤백'):
                    identifier = '.'.join(map(str, key))
                    self._advanced_actions[identifier] = action
                    rows.append({'heading': False, 'label': label, 'key': identifier,
                                 'enabled': action.isEnabled(), 'checked': action.isChecked()})

        visit(menu, ())
        return rows

    def run_advanced(self, key, anchor):
        action = self._advanced_actions.get(key)
        if action is not None and action.isEnabled():
            if anchor is not None:
                self.controller.window.move(anchor.position())
            action.trigger()
            self.sync()

    def _restore_history_panel(self, panel):
        self.history_rows = None
        if not self.closed:
            if panel.isVisible():
                panel.reloadRequested.emit()
            else:
                self.hud.presentPanel(panel, self.window or panel)

    def open_history_editor(self, panel, query, period, character, session_id):
        if self.closed:
            return
        panel.hide()
        filters = (query, period, None if character == '*' else character, session_id)
        dialog = self.controller.show_history(anchor=panel, filters=filters)
        if not getattr(dialog, 'returns_to_qml_history', False):
            dialog.returns_to_qml_history = True
            dialog.finished.connect(lambda _: self._restore_history_panel(panel))

    def open_history_detail(self, panel, session_id):
        if self.closed:
            return
        import record_history as records

        base = self.lock.base
        self.history_rows = records.collect(base)
        row = next((row for row in self.history_rows if row['session_id'] == session_id), None)
        if row is None:
            self._restore_history_panel(panel)
            return
        c = self.controller

        def meso_changed():
            balance = records.load_session_meso(session_id, base)
            if balance is not None:
                records.sync_live_meso_marks(c, session_id, balance.marked)

        panel.hide()
        c.window.move(panel.position())
        try:
            records.show_session_detail(c.window, row, base=base, on_meso_changed=meso_changed)
        finally:
            self._restore_history_panel(panel)

    def history(self, query, period, character, reload):
        import record_history as records

        if reload or self.history_rows is None:
            self.history_rows = records.collect(self.lock.base)
        rows = self.history_rows
        characters = sorted({row['character_name'] for row in rows if row['character_name']})
        character_options = [{'name': '전체 캐릭터', 'key': '*'}]
        character_options.extend({'name': name, 'key': name} for name in characters)
        if any(not row['character_name'] for row in rows):
            character_options.append({'name': '캐릭터 미확인', 'key': ''})
        selection = None if character == '*' else character
        matching = records.filter_rows(rows, character=selection, query=query)
        filtered = records.filter_rows(matching, period=period) if period else matching
        today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        week = today - timedelta(days=today.weekday())
        return {
            'characters': character_options,
            'today': self._history_summary(records.period_summary(matching, today), records.clock),
            'week': self._history_summary(records.period_summary(matching, week), records.clock),
            'rows': [{
                'key': row['session_id'],
                'date': row['started'].strftime('%m.%d %H:%M') if row['started'] else '—',
                'character': row['character_name'] or '미확인',
                'level': f"Lv.{row['level']}" if row['level'] is not None else '—',
                'active': records.clock(row['active']),
                'gained': f"{row['gained']:,}",
                'rate': f"{row['per_minute']:,.0f}" if row['per_minute'] is not None else '—',
                'meso': records.meso_cell(row),
                'memo': row['memo'],
                'stopReason': row['stop_reason'] or '',
                'blocked': row['blocked'],
                'idle': records.clock(row['idle']),
                'gap': records.clock(row['gap']),
            } for row in filtered],
        }

    @staticmethod
    def _history_summary(summary, clock):
        return {
            'exp': f"{summary['gained']:,}",
            'count': summary['count'],
            'active': clock(summary['active']),
        }

    def release_panel_cache(self, name):
        if name == 'history':
            self.history_rows = None

    def prepare_close(self):
        if self.closed:
            return True
        self.save_window()
        if not self.controller.shutdown(quit_application=False):
            self.sync()
            return False
        self.closed = True
        if self.window is not None:
            self.position_timer.stop()
        QTimer.singleShot(0, self.application.quit)
        return True

    def dispose(self):
        if hasattr(self, "chat"):
            self.chat.close()
        controller = getattr(self, 'controller', None)
        try:
            if controller is not None:
                controller.hud_window = None
                try:
                    controller.timer.timeout.disconnect(self.sync)
                except (RuntimeError, TypeError):
                    pass
                if not self.closed:
                    controller.shutdown(quit_application=False)
            worker = getattr(self, 'worker', None)
            if worker is not None and worker.is_alive():
                worker.join(timeout=6)
        finally:
            if self._advanced_menu is not None:
                self._advanced_menu.deleteLater()
                self._advanced_menu = None
            self._advanced_actions.clear()
            self.history_rows = None
            self.window = None
            self.updates = None
            if controller is not None and getattr(controller, 'window', None) is not None:
                try:
                    controller.window.deleteLater()
                except RuntimeError:
                    pass
            self.lock.close()

    def level_forecast(self, session, now, stale_age):
        if session.blocked or not session.samples:
            return '—', ''
        if stale_age:
            return (self.hud.eta, self.hud.etaDetail) if self._exp_session == session.session_id else ('—', '')
        key = (session.session_id, session.level, session.ended, int(session.samples[-1][0] // 5), session.total)
        if key == self._eta_key and self._eta_result is not None:
            return self._eta_result
        self._eta_key = key
        self._eta_rate = rate = session.rate_estimate(now, window=90)
        level_outlook = self._level_outlook
        if rate['recent_status'] == 'ready':
            if not rate['recent']:
                res = ('—', '최근 구간 EXP 증가 없음')
                self._eta_result = res
                return res
            outlook = level_outlook({**rate, 'cumulative': rate['recent']}, session)
            basis = f"최근 {round(rate['recent_seconds'])}초 기준"
        else:
            outlook = level_outlook(rate, session)
            basis = '누적 기준 · 최근 구간 부족'
        res = (outlook['eta'], f"{outlook['detail']} · {basis}") if outlook['eta'] else ('—', '')
        self._eta_result = res
        return res

    def potion_cards(self, now):
        controller = self.controller
        session = controller.session
        potions_state = session.potions
        items = potions_state.items
        if not items:
            if self._potion_cards_key is not None:
                self._potion_cards_key = None
                self._potion_cards_value = []
            return self._potion_cards_value
        potions = self._potions
        slots = controller.potion_slots
        previews = controller.potion_reader.preview_icons(slots) if slots else {}
        eta_min = potions.ETA_MIN_USED
        if session.started is not None and any(it['used'] >= eta_min for it in items.values()):
            active_elapsed = session.active_elapsed(now)
            minutes = potions_state.minutes_left(active_elapsed)
        else:
            minutes = {}
        key = (
            session.session_id,
            frozenset(potions_state.stale),
            tuple((name, item['end'], item['used'], item.get('auto')) for name, item in items.items()),
            tuple((slot['name'], slot.get('icon')) for slot in slots) if slots else (),
            tuple(previews.items()) if previews else (),
            tuple(minutes.items()) if minutes else (),
        )
        if key == self._potion_cards_key:
            return self._potion_cards_value
        configured = {slot['name']: slot for slot in slots}
        cards = []
        for name, item in items.items():
            if item['end'] is None or (item.get('auto') and not item['used'] and name not in configured):
                continue
            icon = previews.get(name, '')
            registered = configured.get(name, {}).get('icon')
            if not icon and registered:
                cached_uri = self._icon_uri_cache.get(registered)
                if cached_uri is None:
                    source = potions.icon_path(registered, self.lock.base)
                    if source.is_file():
                        cached_uri = source.as_uri()
                        self._icon_uri_cache[registered] = cached_uri
                    else:
                        cached_uri = ''
                icon = cached_uri
            remaining = minutes.get(name)
            stale = name in potions_state.stale
            detail = f"사용 {item['used']:,}개"
            if remaining is not None:
                eta = '1분 미만' if 0 < remaining < 1 else potions.format_minutes(remaining)
                detail += f" · 약 {eta}"
            cards.append({
                'name': name, 'icon': icon, 'count': '확인 중' if stale else f"{item['end']:,}",
                'detail': detail,
                'hint': (f"{name} · 마지막 확인 {item['end']:,}개 · {detail}" if stale else
                         f"{name} · 잔량 {item['end']:,}개 · {detail}" +
                         (" 남음 (최근 최대 5분 기준)" if remaining is not None else "")),
                'low': remaining is not None and remaining <= potions.LOW_SUPPLY_MINUTES,
            })
        self._potion_cards_key = key
        self._potion_cards_value = cards
        return cards

    def sync(self):
        goals = self._goals
        tracker = self._tracker
        short_exp = self._short_exp

        c = self.controller
        (
            g_repeat_ready, g_repeat_status,
            g_recent_six, g_six_heading, g_recent_six_tip,
            g_compact_avg, g_compact_avg_tip,
            g_six_badge, g_six_badge_prop,
            g_six_label, g_six_label_tip,
            g_meso_delta, g_footer, g_footer_tip,
            g_timer, g_time_info, g_total,
            g_recent_min, g_recent_min_tip,
            g_meso_chip, g_meso_chip_prop,
            g_meso_rate_hidden, g_meso_rate, g_meso_chip_tip,
            g_meso_label,
            g_meso_prompt_hidden, g_meso_prompt,
            g_potion_lbl_hidden, g_potion_lbl,
            g_potion_chip_hidden, g_potion_chip, g_potion_chip_tip,
            g_potion_cost,
            g_goal_chip, g_buff_chip, g_map_chip,
            g_recent_enabled,
            g_jev_hidden, g_jev_text,
            g_stall_hidden, g_stall_text,
            g_buff_hidden, g_buff_text,
            g_drive_hidden, g_drive_text,
        ) = self._sync_getters

        goal_alerts = c.goal_alerts
        goal_val = goal_alerts.goal
        opacity = round(c.window_opacity * 100)
        repeat_enabled = bool(c.key_repeat.state.get('enabled'))
        repeat_ready = g_repeat_ready()
        repeat_status = g_repeat_status()
        update_supported = self._update_supported
        update_available = bool(self.updates and self.updates.release)
        session = c.session
        pref_state = (
            c.always_on_top, opacity, c.auto_measure, c.recent_recording, c.burning, c.buff_warn,
            goal_alerts.break_minutes, goal_val, bool(goal_alerts.default_goal),
            c.current_character or '', c.auto_hud, session.level, c.theme, c.resolved_theme,
            c.jev_enabled, c.jev_full_screen, repeat_enabled, repeat_ready, repeat_status,
            update_supported, update_available,
        )
        if pref_state != self._pref_state:
            self._pref_state = pref_state
            self.hud.set_preferences(
                pinned=c.always_on_top, opacity=opacity,
                autoMeasure=c.auto_measure, recent=c.recent_recording,
                burning=c.burning, buffWarning=c.buff_warn,
                breakMinutes=goal_alerts.break_minutes, breakChoices=list(goals.BREAK_CHOICES),
                goal=f'{goal_val:,}' if goal_val else '',
                goalReusable=bool(goal_alerts.default_goal), character=c.current_character or '',
                autoHud=c.auto_hud, manualLevel=session.level,
                theme=c.theme, resolvedTheme=c.resolved_theme,
                jev=c.jev_enabled, jevFullScreen=c.jev_full_screen,
                repeatEnabled=repeat_enabled,
                repeatReady=repeat_ready, repeatStatus=repeat_status,
                updateSupported=update_supported, updateAvailable=update_available,
            )
        reading = session.last
        if session.restored and session.rows and reading and reading[0] < 0:
            reading = session.rows[-1][1:3]
        has_reading = bool(reading and reading[0] >= 0)
        now = c._monotonic()
        samples = session.samples
        age = now - samples[-1][0] if samples else 0
        # The controller starts marking accepted observations as delayed after five seconds.
        stale_age = int(age) if c.running and not session.blocked and age > 5 else 0
        eta, eta_detail = self.level_forecast(session, now, stale_age) if has_reading else ('—', '')

        if has_reading:
            r_key = (reading, session.total, session.level)
            if r_key != self._reading_cache_key:
                self._reading_cache_key = r_key
                remaining = max(0, session.total - reading[0]) if session.total else None
                self._reading_cache_val = (
                    f'EXP {reading[0]:,} · {reading[1]:.2f}%',
                    f'{remaining:,} EXP' if remaining is not None else '',
                    short_exp(remaining) if remaining is not None else '',
                    f'{remaining/session.total:.2%}' if remaining is not None else '',
                    f'Lv.{session.level}',
                    reading[1],
                )
            obs_exp, exp_rem, exp_rem_short, exp_rem_pct, level_str, progress_val = self._reading_cache_val
        else:
            obs_exp, exp_rem, exp_rem_short, exp_rem_pct, level_str, progress_val = '', '', '', '', 'Lv. —', 0.0

        if stale_age and self._exp_session == session.session_id:
            hud = self.hud
            exp_vals = (
                hud.average, hud.averageTip, hud.recentSix, hud.recentFull,
                hud.recentHeading, hud.recentTip, hud.recentHasUnit, hud.recentProjected,
                hud.deltaText, hud.deltaDown, hud.threeMinuteAverage, hud.threeMinuteTip,
                hud.threeMinutePeriod, hud.threeMinuteAsOf,
            )
        elif has_reading:
            recent = g_recent_six() or '—'
            digits = recent.replace(',', '')
            use_man = digits.isdigit() and int(digits) >= 10_000
            recent_heading = g_six_heading()
            recent_tip = g_recent_six_tip()
            as_of = session.ended if session.ended is not None else now
            six_contains_gap = (
                (digits.isdigit() or recent.endswith('억'))
                and session.started is not None and not c._six_projected
                and session.last_gap is not None and as_of - session.started >= 360
                and session.last_gap[1] > as_of - 360
            )
            if six_contains_gap:
                recent_heading = '6분 참고 · 공백 포함'
                recent_tip = f'{recent_tip} · 인식 공백이 있는 구간의 참고값'
            exp_vals = (
                g_compact_avg() or '—',
                g_compact_avg_tip(),
                f'{int(digits) // 10_000:,}' if use_man else recent,
                recent,
                recent_heading,
                recent_tip,
                use_man,
                c._six_projected,
                '' if six_contains_gap else g_six_badge(),
                g_six_badge_prop('tone') == 'down',
                g_six_label() or '—',
                g_six_label_tip(),
                int(c.recent_rate_period),
                c.recent_rate_asof,
            )
        else:
            exp_vals = ('—', '', '—', '—', '', '', False, False, '', False, '—', '', 0, '')
        self._exp_session = session.session_id
        net = g_meso_delta() or '—'
        raw_status = c.status.get()
        footer = g_footer().removeprefix('● ')
        capture_warning = (
            '시작 화면 저장 실패 · 기록 폴더/용량 확인'
            if c.capture_failures and any(key[0] == session.session_id for key in c.capture_failures) else ''
        )
        save_warning = c.save_warning or c.audit_warning or capture_warning
        permission_warning = raw_status if raw_status.startswith('화면 기록 권한') else ''
        goal_notice = c.goal_notice[0] if c.goal_notice is not None and now < c.goal_notice[1] else ''
        if session.blocked:
            status = '감소 충돌 · 새 측정 필요'
        else:
            status = save_warning or permission_warning or goal_notice or footer or raw_status
        delayed = ''
        if stale_age:
            if session.started is not None and round(age, 3) > tracker.MAX_BOUNDARY_GAP:
                minutes, seconds = divmod(stale_age, 60)
                delayed = f'기록 공백 {minutes}:{seconds:02d} · 마지막 값 표시'
            else:
                delayed = f'인식 지연 · {stale_age}초 전 값'
            if not (save_warning or permission_warning or goal_notice):
                status = delayed
        footer_tip = g_footer_tip()
        sd_key = (
            status, session.stop_reason, c.save_warning, c.audit_warning, capture_warning,
            delayed, goal_notice, raw_status, footer_tip,
        )
        if sd_key != self._status_detail_key:
            self._status_detail_key = sd_key
            self._status_detail_val = '\n'.join(dict.fromkeys(filter(None, sd_key)))
        rec_parts = []
        if not g_jev_hidden():
            t = g_jev_text()
            if t:
                rec_parts.append(t)
        if not g_stall_hidden():
            t = g_stall_text()
            if t:
                rec_parts.append(t)
        if not g_buff_hidden():
            t = g_buff_text()
            if t:
                rec_parts.append(t)
        if not g_drive_hidden():
            t = g_drive_text()
            if t:
                rec_parts.append(t)
        recognition_detail = '\n'.join(rec_parts)
        bars = c.exp_bars.values if has_reading else []
        bars_key = (has_reading, tuple(bars))
        if bars_key != self._exp_bars_key:
            self._exp_bars_key = bars_key
            if bars:
                tallest = max(1, max(bars))
                n_bars = len(bars)
                self._exp_bars_value = [
                    {'height': max(3, 22 * value / tallest), 'low': low, 'recent': i >= n_bars - 6,
                     'value': f'{value:,.0f} EXP'}
                    for i, (value, low) in enumerate(zip(bars, c.exp_bars.low_flags()))
                ]
            else:
                self._exp_bars_value = []
        potion_items = session.potions.items
        if potion_items:
            pc_key = (session.session_id, tuple((n, it['used']) for n, it in potion_items.items()))
            if pc_key != self._potion_cost_key:
                self._potion_cost_key = pc_key
                self._potion_cost_has = session.potions.total_cost() > 0
            potion_cost = g_potion_cost() if self._potion_cost_has else '—'
        else:
            potion_cost = '—'
        snap = (
            c.running,
            status,
            'warn' if session.blocked or save_warning or permission_warning or stale_age else 'ok' if c.running else '',
            self._status_detail_val,
            recognition_detail,
            stale_age,
            obs_exp,
            exp_rem,
            exp_rem_short,
            exp_rem_pct,
            level_str,
            progress_val,
            has_reading,
            eta,
            eta_detail,
            g_timer() if session.started is not None else '00:00:00',
            g_time_info(),
            g_total() if has_reading else '—',
            (g_recent_min() or '—') if has_reading else '—',
            has_reading and c.minute_gain_held,
            g_recent_min_tip() if has_reading else '',
            c.minute_gain_asof if has_reading else '',
            self._exp_bars_value,
            g_meso_chip().strip() or '메소 대기',
            g_meso_chip_prop('tone') or '',
            g_meso_rate() if not g_meso_rate_hidden() else '',
            g_meso_chip_tip(),
            net,
            g_meso_label(),
            g_meso_prompt() if not g_meso_prompt_hidden() else '',
            g_potion_lbl() if not g_potion_lbl_hidden() else '',
            g_potion_chip() if not g_potion_chip_hidden() else '',
            g_potion_chip_tip(),
            potion_cost,
            self.potion_cards(now),
            g_goal_chip(),
            g_buff_chip(),
            g_map_chip(),
            g_recent_enabled(),
            *exp_vals,
        )
        last = self._last_snap
        if snap != last:
            self._last_snap = snap
            if last is None:
                self.hud.set(**dict(zip(_HUD_KEYS, snap)))
            else:
                changed = {k: v for k, v, ov in zip(_HUD_KEYS, snap, last) if v != ov}
                if changed:
                    self.hud.set(**changed)
        self._update_timer_cadence()
