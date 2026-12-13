"""Background meso, character HUD, buff and hunting-activity probes for SharedController."""
import time
from datetime import datetime

import character_hud
import buff_expiry
import exp_buffs
import hunt_activity
import map_name
import meso
import potions
import tracker


def _clock_mmss(seconds):
    total = max(0, int(round(seconds)))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    return f'{hours}:{minutes:02d}:{secs:02d}' if hours else f'{minutes}:{secs:02d}'


class MesoAndProbesMixin:
    CHARACTER_RECHECK_SECONDS = 8.0
    MESO_IDLE_SCAN_INTERVAL = 4.0

    def meso_character(self):
        if self.running:
            if self.session.character_conflict:
                return None
            return self.session.character_name or self.current_character or ''
        return self.character_identity[1] or self.current_character or ''

    def clear_meso_confirmation(self, source):
        self.meso_source = source
        self.meso_visible = False
        self.meso_confirmation = meso.Confirmation()
        self.meso_rechecking = False

    def meso_scan_interval(self, waiting_for_start):
        if waiting_for_start:
            return 1.0
        if self.meso_reader.located or self.meso_visible or self.meso_rechecking:
            return hunt_activity.SCAN_INTERVAL
        return self.MESO_IDLE_SCAN_INTERVAL

    def seed_meso_from_idle(self, generation, window, reference_stamp):
        """Seed the new session's starting meso from a recent confirmed idle reading."""
        idle = getattr(self, 'idle_meso', None)
        if idle is None or window is None:
            return False
        idle_stamp, idle_window, idle_char, idle_value = idle
        if idle_window != window:
            return False
        if not (0 <= reference_stamp - idle_stamp <= meso.PRE_START_WINDOW):
            return False
        character = self.meso_character()
        if character is None:
            return False
        if character and idle_char and character != idle_char:
            return False
        resolved_char = character or idle_char or ''
        source = (generation, resolved_char, window)
        active_at_seed = 0.0
        if self.session.started is not None and idle_stamp > self.session.started:
            active_at_seed = self.session.active_elapsed(idle_stamp)
        was_visible = self.meso_visible
        if self.session.meso.seed(idle_value, source, reference_stamp, opening=self.meso_opening,
                                  active_seconds=active_at_seed):
            self.clear_meso_confirmation(source)
            # The inventory that was already open is the same opening, not a new one.
            self.meso_visible = was_visible
            self.session.meso_dirty = True
            return True
        return False

    def apply_meso_results(self, now, *, finishing=False):
        session = self.session
        character = self.meso_character()
        pending_start = session.meso_start_frame
        if pending_start is not None:
            stamp, frame, window = pending_start
            if finishing or not self.running or now - stamp > meso.END_WINDOW:
                session.meso_start_frame = None
            elif self.queue_meso_frame(self.generation, stamp, frame, window):
                session.meso_start_frame = None
        if self.meso_source is not None:
            if (self.meso_source[0] != self.generation or character is None
                    or (self.meso_source[1] and character and self.meso_source[1] != character)):
                self.clear_meso_confirmation(None)
            elif not self.meso_source[1] and character:
                self.meso_source = (self.meso_source[0], character, self.meso_source[2])
        if self.running and session.meso.source is not None:
            if (session.meso.source[0] != self.generation or character is None
                    or (session.meso.source[1] and character and session.meso.source[1] != character)):
                session.meso.check_source(None)
            elif not session.meso.source[1] and character:
                session.meso.check_source((session.meso.source[0], character, session.meso.source[2]))
        while not self.meso_results.empty():
            item = self.meso_results.get_nowait()
            if len(item) == 6:
                generation, window, stamp, observed_character, value, result_frame = item
            else:
                generation, window, stamp, observed_character, value = item
                result_frame = None
            if generation != self.generation or window is None or stamp < now - meso.END_WINDOW:
                continue
            if not self.running:
                idle_source = (generation, window)
                if getattr(self, 'idle_meso_source', None) != idle_source:
                    self.idle_meso_source = idle_source
                    self.idle_meso_confirmation = meso.Confirmation()
                if value is meso.RECHECK:
                    self.idle_meso_confirmation.observe(None, stamp)
                    continue
                self.meso_visible = value is not None
                confirmed = self.idle_meso_confirmation.observe(value, stamp)
                if confirmed is not None:
                    idle_char = character or observed_character or ''
                    self.idle_meso = (stamp, window, idle_char, confirmed)
                continue
            if (character is None or session.meso_start_at is None
                    or stamp < session.meso_start_at):
                continue
            if observed_character and character and observed_character != character:
                continue
            resolved_char = character or observed_character or ''
            source = generation, resolved_char, window
            session.meso.check_source(source)
            if not meso.sources_compatible(self.meso_source, source):
                self.clear_meso_confirmation(source)
            elif self.meso_source is None or (not self.meso_source[1] and resolved_char):
                self.meso_source = source
            if value is meso.RECHECK:
                self.meso_rechecking = True
                self.meso_confirmation.observe(None, stamp)
                continue
            if value is None:
                self.meso_visible = False
                self.meso_rechecking = False
            elif not self.meso_visible:
                self.meso_opening += 1
                self.meso_visible = True
            confirmed = self.meso_confirmation.observe(value, stamp)
            if confirmed is None:
                if value is not None and session.meso.end is not None:
                    self.meso_rechecking = True
                continue
            self.meso_rechecking = False
            self.idle_meso = (stamp, window, resolved_char, confirmed)
            now_wall = datetime.now()
            try:
                self.meso_log.record(tracker.BASE, resolved_char, confirmed, now_wall)
            except OSError as exc:
                tracker.log_error('메소 기록 저장', exc)
            active_sec = session.active_elapsed(stamp) if session.started is not None else 0.0
            prev_large = len(session.meso.large_changes)
            session.meso_dirty |= session.meso.sample(
                confirmed, source, stamp, self.meso_opening, session.meso_start_at,
                self.meso_trade_threshold, first_seen=self.meso_confirmation.first_seen,
                active_seconds=active_sec, when=now_wall)
            if len(session.meso.large_changes) > prev_large:
                self._capture_meso_change_frame(
                    session.session_id, len(session.meso.large_changes) - 1,
                    generation, stamp, frame=result_frame)
        if (not finishing and self.running and session.meso_dirty and session.rows and not session.ledger_dirty
                and now - self.meso_last_flush >= 10):
            self.meso_last_flush = now
            try:
                self.save_summary()
            except OSError as exc:
                tracker.log_error('메소 기록 저장', exc)
        self.update_meso_display(now)

    def _refresh_compact_meso(self, now):
        if hasattr(self, 'compact_meso'):
            session = self.session
            if (not self.running and session.meso.start is None and session.meso.end is None
                    and not session.meso.source_changed and not session.potions.items):
                idle_key = (
                    session.session_id,
                    getattr(self, 'idle_meso', None),
                    self.meso_confirmation.current,
                    self.meso_rechecking,
                )
                if idle_key == getattr(self, '_idle_compact_meso_key', None):
                    return
                self._idle_compact_meso_key = idle_key
            else:
                self._idle_compact_meso_key = None
            compact_text, compact_tip = self.compact_meso_text(now)
            if self.compact_meso.text() != compact_text:
                self.compact_meso.setText(compact_text)
            if self.compact_meso.toolTip() != compact_tip:
                self.compact_meso.setToolTip(compact_tip)
            self._refresh_compact_chips(now, compact_tip)

    @staticmethod
    def _set_chip_tone(chip, tone):
        if (chip.property('tone') or '') != tone:
            chip.setProperty('tone', tone)
            chip.style().unpolish(chip)
            chip.style().polish(chip)

    def _refresh_compact_chips(self, now, tip):
        """Compact chips row: hourly meso and the potion warning (only when supply is low)."""
        text, tone = self.compact_meso_chip_text(now)
        if self.compact_meso_chip.text() != text:
            self.compact_meso_chip.setText(text)
        self._set_chip_tone(self.compact_meso_chip, tone)
        if self.compact_meso_chip.toolTip() != tip:
            self.compact_meso_chip.setToolTip(tip)
        low = self._potion_low_supply(now)
        chip_text = f'⚠ {low[0]} {potions.format_minutes(low[1])}' if low is not None else ''
        if self.compact_potion_chip.text() != chip_text:
            self.compact_potion_chip.setText(chip_text)
            self.compact_potion_chip.setToolTip(f'{low[0]} 약 {potions.format_minutes(low[1])} 뒤 바닥' if low else '')
        self.compact_potion_chip.setVisible(low is not None)

    def compact_meso_chip_text(self, now):
        """(text, tone) for the compact meso chip: the hourly meso rate once it is measurable."""
        balance = self.session.meso
        info = self._current_meso_rate(now)
        if self.running and self.meso_rechecking:
            return '메소 재확인 중', ''
        if info is not None and info['delta'] is not None:
            if info['ready']:
                return f'{meso.format_short(info["per_hour"])}/시', 'meso'
            return f'메소 {meso.format_short(info["delta"])}', 'meso'
        if self.running and balance.source_changed:
            return '메소 확인 불가', ''
        idle = getattr(self, 'idle_meso', None)
        if not self.running and idle is not None:
            return f'메소 {idle[3]:,}', ''
        return '메소 대기', ''

    def update_meso_display(self, now):
        session = self.session
        defer_compact = getattr(self, '_defer_compact_meso', False)
        if (not self.running and session.meso.start is None and session.meso.end is None
                and not session.meso.source_changed):
            character = self.meso_character()
            idle_key = (
                session.session_id,
                getattr(self, 'idle_meso', None),
                character,
                self.meso_log.change(character),
                self.meso_confirmation.current,
                self.meso_rechecking,
                session.potions.total_used(),
                session.potions.total_cost(),
                defer_compact,
            )
            if idle_key == getattr(self, '_idle_meso_display_key', None):
                return
            self._idle_meso_display_key = idle_key
        else:
            self._idle_meso_display_key = None
        text = self.meso_text()
        if text != self.meso_label.text():
            self.meso_label.setText(text)
        ready = self.meso_status(now)
        if self.meso_status_label.text() != ready:
            self.meso_status_label.setText(ready)
        delta = session.meso.hunted()
        if (self.running and not session.meso.source_changed
                and meso.sources_compatible(session.meso.source, self.meso_source)):
            delta = session.meso.observed_delta()
        amount = '—' if delta is None else f'{delta:+,}'
        if self.meso_delta_label.text() != amount:
            self.meso_delta_label.setText(amount)
        rate_text, rate_tip = self.meso_rate_summary(now)
        if hasattr(self, 'meso_rate_label'):
            if self.meso_rate_label.text() != rate_text:
                self.meso_rate_label.setText(rate_text)
            if self.meso_rate_label.toolTip() != rate_tip:
                self.meso_rate_label.setToolTip(rate_tip)
        if hasattr(self, 'meso_rate_pill'):
            self._refresh_meso_pill(now, rate_text, rate_tip)
        if hasattr(self, 'meso_unit'):
            self.meso_unit.setVisible(delta is not None)
        if not defer_compact:
            self._refresh_compact_meso(now)
        self.update_meso_change_prompt()

    def _refresh_meso_pill(self, now, rate_text, rate_tip):
        """'시간당 +629만' pill next to the meso delta, shown once the hourly rate is measurable."""
        info = self._current_meso_rate(now)
        ready = info is not None and info['delta'] is not None and info['ready']
        pill = self.meso_rate_pill
        if ready:
            text = f'시간당 {meso.format_short(info["per_hour"])}'
            if pill.text() != text:
                pill.setText(text)
            self._set_chip_tone(pill, 'down' if info['per_hour'] < 0 else '')
            if pill.toolTip() != (rate_tip or rate_text):
                pill.setToolTip(rate_tip or rate_text)
        pill.setVisible(ready)

    def update_meso_change_prompt(self):
        prompt = getattr(self, 'meso_change_prompt', None)
        if prompt is None:
            return
        session = self.session
        if getattr(self, 'meso_prompt_session', None) != session.session_id:
            self.meso_prompt_session = session.session_id
            self.meso_prompt_reviewed = set()
        balance = session.meso
        unreviewed = [
            idx for idx in range(len(balance.large_changes))
            if idx not in self.meso_prompt_reviewed and idx not in balance.marked
        ] if self.running and not balance.source_changed else []
        if not unreviewed:
            if not prompt.isHidden():
                prompt.setVisible(False)
                from display_panel import resize
                resize(self)
            return
        # Confident hunting profit / NPC loot sale: quietly keep as hunting income without nagging.
        hint = None
        while unreviewed:
            idx = unreviewed[-1]
            hint = self.meso_change_suggestion(idx, balance.large_changes[idx]) if hasattr(self, 'meso_change_suggestion') else None
            if hint == '사냥 획득':
                self.meso_prompt_reviewed.add(idx)
                unreviewed.pop()
                hint = None
                continue
            break
        if not unreviewed:
            if not prompt.isHidden():
                prompt.setVisible(False)
                from display_panel import resize
                resize(self)
            return
        idx = unreviewed[-1]
        text = f'큰 메소 변동 {balance.describe_change(idx)} · 눌러서 분류'
        if len(unreviewed) > 1:
            text += f' (+{len(unreviewed) - 1}건)'
        if hint:
            text += f' · {hint}'
        if prompt.text() != text:
            prompt.setText(text)
        if prompt.isHidden():
            prompt.setVisible(True)
            from display_panel import resize
            resize(self)

    def _current_meso_rate(self, now):
        session = self.session
        balance = session.meso
        if self.running:
            if balance.source_changed or not meso.sources_compatible(balance.source, self.meso_source):
                return None
            fallback = session.active_elapsed(now) if session.started is not None else None
            return balance.rate(fallback_active=fallback)
        if balance.hunted() is None:
            return None
        fallback = session.active_elapsed(now) if session.started is not None else None
        return balance.rate(fallback_active=fallback)

    def meso_rate_summary(self, now):
        balance = self.session.meso
        if balance.source_changed:
            return '시간당 메소 · 캐릭터 또는 게임 창 변경으로 집계 중단', ''
        info = self._current_meso_rate(now)
        if info is None or info['delta'] is None:
            if balance.start is not None:
                return '시간당 메소 · 인벤토리를 다시 열거나 잔액이 바뀌면 표시', ''
            return '시간당 메소 · 측정 중 인벤토리를 열면 집계', ''
        seconds = info['seconds']
        if not info['ready']:
            span = _clock_mmss(seconds) if seconds else '0:00'
            return (f'메소 측정 구간 {span} · 1분 이상 측정 시 시급 표시',
                    f'현재 순증감 {info["delta"]:+,} 메소 ({span})')
        parts = [
            f'시간당 {meso.format_short(info["per_hour"])}',
            f'분당 {info["per_minute"]:+,.0f}',
        ]
        if info['recent_per_hour'] is not None:
            trend = ''
            if info['trend_ratio'] is not None and abs(info['trend_ratio']) >= 0.05:
                arrow = '▲' if info['trend_ratio'] > 0 else '▼'
                trend = f' {arrow}{abs(info["trend_ratio"]) * 100:.0f}%'
            parts.append(f'최근 {meso.format_short(info["recent_per_hour"])}/시{trend}')
        parts.append(f'구간 {_clock_mmss(seconds)}')
        tip = (f'메소 순증감 {info["delta"]:+,} · 측정 사냥 시간 {_clock_mmss(seconds)}\n'
               f'시간당 {info["per_hour"]:+,.0f} · 분당 {info["per_minute"]:+,.0f}')
        if info['recent_per_hour'] is not None:
            tip += (f'\n최근 {_clock_mmss(info["recent_seconds"])} 구간: '
                    f'{info["recent_delta"]:+,} (시간당 {info["recent_per_hour"]:+,.0f})')
        return ' · '.join(parts), tip

    def _potion_low_supply(self, now):
        session = self.session
        active = session.active_elapsed(now) if session.started is not None else None
        return session.potions.low_supply(active)

    def _append_compact_potion(self, text, tip, delta=None, now=None):
        potions_state = self.session.potions
        used = potions_state.total_used()
        if not potions_state.items or used <= 0:
            return text, tip
        cost = potions_state.total_cost()
        low = self._potion_low_supply(now) if now is not None else None
        if low is not None:
            # Running out matters more mid-hunt than the running cost, which moves to the tooltip.
            text += f' · ⚠ {low[0]} {potions.format_minutes(low[1])}'
        elif cost > 0:
            text += f' · 물약 -{meso.format_short(cost, signed=False)}'
        else:
            text += f' · 포션 {used:,}개'
        if cost > 0:
            extra = f'포션 소모 {used:,}개 (-{cost:,} 메소)'
            if delta is not None:
                extra += f' · 물약비 제외 순메소 {delta - cost:+,}'
        else:
            extra = f'포션 소모 {used:,}개'
        if low is not None:
            extra += f' · {low[0]} 약 {potions.format_minutes(low[1])} 뒤 바닥'
        tip = (tip + '\n' + extra) if tip else extra
        return text, tip

    def compact_meso_text(self, now):
        balance = self.session.meso
        info = self._current_meso_rate(now)
        if self.running and self.meso_rechecking:
            current = balance.end if balance.end is not None else self.meso_confirmation.current
            prefix = f'메소 {current:,}' if current is not None else '메소'
            return self._append_compact_potion(
                f'{prefix} · 재확인 중', '원본과 흑백 판독이 달라 다시 확인 중입니다.', now=now)
        if info is not None and info['delta'] is not None:
            delta_str = meso.format_short(info['delta'])
            if info['ready']:
                trend = ''
                if info['trend_ratio'] is not None and abs(info['trend_ratio']) >= 0.05:
                    arrow = '▲' if info['trend_ratio'] > 0 else '▼'
                    trend = f' ({arrow}{abs(info["trend_ratio"]) * 100:.0f}%)'
                text = f'메소 {delta_str} · 시급 {meso.format_short(info["per_hour"])}{trend}'
            else:
                text = f'메소 {delta_str} · 구간 {_clock_mmss(info["seconds"] or 0)}'
            _, tip = self.meso_rate_summary(now)
            return self._append_compact_potion(text, tip, delta=info['delta'], now=now)
        if self.running:
            if balance.source_changed:
                return self._append_compact_potion(
                    '메소 확인 불가 · 창/캐릭터 변경',
                    '캐릭터나 게임 창이 바뀌어 이번 메소 집계를 중단했습니다.', now=now)
            if balance.start is not None:
                return self._append_compact_potion(
                    f'메소 {balance.start:,} · 변동/재확인 대기',
                    '인벤토리를 다시 열거나 잔액이 바뀌면 순증감과 시급을 표시합니다.', now=now)
            return self._append_compact_potion(
                '메소 대기 · 인벤토리 열면 측정',
                '측정 중 언제든 인벤토리를 열면 메소 측정이 시작됩니다.', now=now)
        idle = getattr(self, 'idle_meso', None)
        if idle is not None:
            return self._append_compact_potion(
                f'메소 {idle[3]:,} · 대기 중 확인됨',
                '자동 측정 시작 시 이 잔액을 시작 기준에 바로 반영합니다.', now=now)
        return self._append_compact_potion(
            '메소 대기 · 인벤토리 열면 측정',
            '대기 중이나 측정 중 인벤토리를 열면 잔액을 읽습니다.', now=now)

    def meso_status(self, now):
        balance = self.session.meso
        if balance.source_changed:
            return '시작·종료 잔액 확인 불가 · 캐릭터 또는 게임 창 변경'
        if balance.start is not None:
            start = '시작 잔액 확인 (대기 연동)' if balance.seeded else '시작 잔액 확인'
        else:
            start = '시작 잔액 대기'
        end = balance.complete
        if self.running:
            end = not self.meso_rechecking and balance.end_ready(self.meso_source, now)
        return start + (' · 종료 잔액 확인' if end else ' · 종료 잔액 대기')

    def meso_text(self):
        current = self.meso_confirmation.current
        if self.running and self.meso_rechecking:
            if self.session.meso.end is not None:
                current = self.session.meso.end
            return ('메소' if current is None else f'메소 {current:,}') + ' · 잔액 재확인 중'
        if current is None:
            if self.running and self.session.meso.end is not None:
                current = self.session.meso.end
            elif not self.running and getattr(self, 'idle_meso', None) is not None:
                idle_val = self.idle_meso[3]
                today = self.meso_log.change(self.meso_character())
                return f'메소 {idle_val:,} · 대기 중 확인' + (f' · 오늘 {today:+,}' if today is not None else '')
            else:
                if self.running and getattr(self, 'meso_inventory_closed', False) and self.jev_enabled:
                    return '메소 · 인벤토리가 닫혀 있어요 · 열면 기록'
                return '메소 · 측정 중 인벤토리를 열면 기록'
        text = f'메소 {current:,}'
        balance = self.session.meso
        if self.running:
            if balance.source_changed:
                return text + ' · 캐릭터 또는 게임 창 변경 · 이번 잔액 차이 확인 안 됨'
            if balance.readings < 2 or not meso.sources_compatible(balance.source, self.meso_source):
                if balance.start is None:
                    return text + ' · 인벤토리 확인 중'
                return text + ' · 인벤토리를 다시 열거나 잔액이 바뀌면 집계'
            if balance.large_changes:
                text += f' · 큰 변동 {len(balance.large_changes)}건'
            excluded = balance.excluded_trade()
            if excluded:
                text += f' · 거래·구매 {excluded:+,} 제외'
            return text
        today = self.meso_log.change(self.meso_character())
        return text + (f' · 오늘 {today:+,}' if today is not None else '')

    def meso_diagnostic_text(self, now):
        """Detailed diagnostic text for the 인식 정보 dialog."""
        mode = '수동 영역 지정됨' if getattr(self, 'meso_region', None) is not None else '자동 탐색'
        if self.meso_region is None and self.meso_reader.hint is not None:
            mode += ' (JEV 위치 힌트 사용)'
        lines = [f'탐색 방식 · {mode}']
        diag_entry = getattr(self, 'meso_diag', None)
        if diag_entry is not None:
            stamp, diag = diag_entry
            age = max(0, int(now - stamp))
            reason = diag.get('reason') or '확인 중'
            box = diag.get('box')
            box_text = f' · 위치 ({box[0]}, {box[1]}, {box[2]}×{box[3]})' if box else ''
            lines.append(f'최근 판독 ({age}초 전) · {reason}{box_text}')
        else:
            lines.append('최근 판독 · 아직 인벤토리 스캔 전')
        balance = self.session.meso
        if balance.start is not None:
            span = balance.measured_seconds()
            span_text = f' · 측정 구간 {_clock_mmss(span)}' if span else ''
            delta = balance.observed_delta()
            delta_text = f' · 순증감 {delta:+,}' if delta is not None else ''
            lines.append(f'세션 잔액 · 시작 {balance.start:,} → 현재 {balance.end:,}{delta_text}{span_text}')
            rate_text, _ = self.meso_rate_summary(now)
            lines.append(rate_text)
        elif getattr(self, 'idle_meso', None) is not None:
            idle_stamp, _, _, idle_val = self.idle_meso
            lines.append(f'대기 확인 잔액 · {idle_val:,} ({max(0, int(now - idle_stamp))}초 전)')
        return '\n'.join(lines)

    def start_meso_capture(self, generation, stamp, details):
        full = details.get('full_game_image')
        window = details.get('window_id')
        self.seed_meso_from_idle(generation, window, stamp)
        if full is not None and window is not None and map_name.available():
            if not self.queue_meso_frame(generation, stamp, full, window):
                self.session.meso_start_frame = stamp, full, window
        self.session.meso_start_at = stamp

    def queue_meso_frame(self, generation, stamp, frame, window):
        if not self.meso_capture_lock.acquire(blocking=False):
            return False
        try:
            self.submit_probe(self.read_meso_frame, generation, stamp, frame, window, self.meso_character())
        except RuntimeError as exc:
            self.meso_capture_lock.release()
            tracker.log_error('메소 판독 시작', exc)
            return False
        return True

    def _capture_meso_change_frame(self, session_id, index, generation, stamp, *, frame=None):
        """Record change timestamp (for local potion cross-check) and pin exact frame for JEV."""
        import jev_assist
        stamps = getattr(self, 'meso_change_stamps', None)
        if stamps is None:
            stamps = {}
            self.meso_change_stamps = stamps
        stamps[(session_id, index)] = stamp
        while len(stamps) > 32:
            stamps.pop(next(iter(stamps)))
        if not getattr(self, 'jev_enabled', False) or not getattr(self, 'jev_full_screen', True):
            return
        if frame is None:
            last = getattr(self, '_last_meso_frame', None)
            if last is not None and last[0] == generation and last[1] <= stamp:
                frame = last[2]
        if frame is None:
            return
        store = getattr(self, 'meso_change_frames', None)
        if store is None:
            store = {}
            self.meso_change_frames = store
        store[(session_id, index)] = jev_assist.FrameRing._encode(frame)
        while len(store) > 16:
            store.pop(next(iter(store)))

    def read_meso_frame(self, generation, stamp, frame, window, character):
        try:
            if generation == self.generation:
                keep_frame = bool(getattr(self, 'jev_enabled', False) and getattr(self, 'jev_full_screen', True))
                self._last_meso_frame = (generation, stamp, frame) if keep_frame else None
                source = generation, window
                manual_roi = getattr(self, 'meso_region', None)
                if self.meso_reader_source != source:
                    self.meso_reader = meso.Reader(self.jev_arbiter, manual_roi=manual_roi)
                    self.meso_reader_source = source
                elif self.meso_reader.manual_roi != manual_roi:
                    self.meso_reader.set_manual_roi(manual_roi)
                value = self.meso_reader.read(frame, stamp)
                if self.meso_reader.needs_recheck:
                    value = meso.RECHECK
                if self.meso_reader.last_diag is not None:
                    self.meso_diag = (stamp, dict(self.meso_reader.last_diag))
                if self.meso_reader.last_crop is not None:
                    self.meso_preview_frame = (self.meso_reader.last_crop.copy(), stamp)
                if self.running and manual_roi is None:
                    self.locate_inventory(source, stamp, frame)
                self.meso_results.put((generation, window, stamp, character, value, frame if keep_frame else None))
        except Exception as exc:
            tracker.log_error('메소 판독', exc)
        finally:
            self.meso_capture_lock.release()

    def read_hunt_activity(self, generation, stamp, frame, window, level_roi, style, recent=False):
        try:
            try:
                if level_roi is not None and window is not None and map_name.available():
                    job, nickname, key = character_hud.inspect(frame, level_roi, style, self.nickname_patterns)
                    if nickname is None and key is not None:
                        nickname = self.jev_nickname(frame, level_roi, style, key)
                    self.character_results.put((generation, window, stamp, job, nickname, key))
            except Exception as exc:
                tracker.log_error('캐릭터 HUD 판독', exc)
            if recent:
                return
            if self.jev_enabled and getattr(self, 'jev_full_screen', True):
                self.jev_frames.remember(stamp, frame)
            retry = getattr(self, 'map_retry_at', None)
            if (retry is not None and self.running and self.session.started is not None
                    and retry[0] == self.session.session_id and stamp >= retry[1]):
                self.map_retry_at = None
                self.start_map_reading(self.session.session_id, frame, retry=True)
            self.check_map_change(stamp, frame)
            try:
                if window is not None and self.buff_has_templates:
                    revision = self.buff_revision
                    readings = self.jev_buff_readings(frame, stamp, self.buff_detector.read(frame, tracker.BASE),
                                                      scope=(generation, window, revision))
                    self.buff_results.put((generation, window, revision, stamp, readings))
            except Exception as exc:
                tracker.log_error('경험치 버프 판독', exc)
            try:
                if window is not None and self.buff_warn:
                    self.scan_buff_expiry(frame, stamp)
            except Exception as exc:
                tracker.log_error('버프 만료 판독', exc)
            try:
                if map_name.available():
                    rewards = self.reusable_rewards(generation, stamp)
                    observation = hunt_activity.read(frame, self.hunt_activity_cache, rewards=rewards)
                    if rewards is None and not observation.interrupted:
                        self.hunt_rewards_read = (generation, stamp, observation.rewards)
                    self.hunt_activity_results.put((generation, stamp, observation))
            except Exception as exc:
                tracker.log_error('사냥 신호 판독', exc)
            try:
                slots = list(getattr(self, 'potion_slots', ()))
                reader = self.potion_reader
                if window is not None and map_name.available():
                    # Zero-setup path: find counted quickslot cells (rate-limited inside the reader).
                    readings = reader.scan(frame, slots, stamp)
                    # Advanced fallback: manually added slots that only have a region (no icon image).
                    region_only = [slot for slot in slots if slot.get('roi') and not slot.get('icon') and not slot.get('sig')]
                    if region_only:
                        readings = (readings or []) + reader.read_slots(frame, region_only)
                    if readings is not None:
                        self.potion_results.put((generation, window, stamp, readings))
            except Exception as exc:
                tracker.log_error('포션 소모 판독', exc)
        finally:
            self.hunt_activity_lock.release()

    def reusable_rewards(self, generation, stamp):
        """Last reward types while EXP is still rising and they are fresh, else None (read again)."""
        activity, last = self.hunt_activity, self.hunt_rewards_read
        if (last is None or last[0] != generation or activity.generation != generation
                or not 0 <= stamp - activity.gained <= hunt_activity.OBSERVATION_LIMIT
                or not 0 <= stamp - last[1] < hunt_activity.REWARD_REFRESH):
            return None
        return last[2]

    def character_read_needed(self, generation, window, now):
        return (generation, window) != self.character_source or now >= self.character_recheck_at

    def set_character_source(self, source):
        if source != self.character_source:
            self.character_source = source
            self.character_candidate = (None, None)
            self.character_identity = (None, None)
            self.character_recheck_at = 0.0
            self.nickname_sample = None
            self.update_capture_label()

    def refresh_recognition_tip(self):
        """Nickname, capture source and the status line moved off the card into the value chip's tooltip."""
        tip = '\n'.join(filter(None, (self.source_label.text(), self.detail_label.text())))
        if self.current_label.toolTip() != tip:
            self.current_label.setToolTip(tip)

    def update_drive_chip(self):
        """Drive sync chip: last sync time, with the long result text in its tooltip."""
        chip = getattr(self, 'drive_chip', None)
        if chip is None:
            return
        remote = getattr(self, 'cloud_remote', None)
        if remote:
            import cloud_sync
            state = cloud_sync.load_state()
            stamp = state.get('time')
            if not stamp:
                text, tone = '드라이브 대기', ''
            elif state.get('ok') is False:
                text, tone = '드라이브 실패', 'warn'
            else:
                text, tone = '드라이브 ' + time.strftime('%H:%M', time.localtime(stamp)), ''
            if chip.text() != text:
                chip.setText(text)
            self._set_chip_tone(chip, tone)
            chip.setToolTip(cloud_sync.describe(state))
        self._show_refit(chip, bool(remote))

    def update_capture_label(self):
        if not self.auto_hud:
            self.source_label.setText('수동 영역')
            self.refresh_recognition_tip()
            return
        job, nickname = self.character_identity
        fields = [f'Lv. {self.session.level}'] if self.running else []
        fields.append(f'접속 닉네임 {nickname}' if nickname else '접속 닉네임 확인 대기')
        if job:
            fields.append(job)
        self.source_label.setText(' · '.join(fields))
        self.refresh_recognition_tip()

    def set_detected_character(self, identity, *, corrected=False):
        self.character_identity = identity
        self.update_capture_label()
        nickname = identity[1]
        session = self.session
        if corrected and nickname and self.running:
            self._apply_corrected_character(nickname)
            return
        if self.running and nickname and not session.character_conflict and nickname != session.character_name:
            # Before Auto-HUD's first nickname, meso readings carry the remembered current_character,
            # which may be stale; the HUD is the authority for the screen those readings came from.
            unverified = self.current_character if session.character_name is None and self.auto_hud else None
            session.character_conflict = session.character_name is not None
            session.character_name = None if session.character_conflict else nickname
            if unverified and unverified != nickname:
                self._retag_unverified_meso(unverified, nickname)
            if session.rows:
                try:
                    self.save_summary()
                except OSError as exc:
                    tracker.log_error('사냥 기록 캐릭터 저장', exc)

    def _retag_unverified_meso(self, fallback, nickname):
        if (self.meso_source is not None and self.meso_source[0] == self.generation
                and self.meso_source[1] == fallback):
            self.meso_source = (self.meso_source[0], nickname, self.meso_source[2])
        balance = self.session.meso
        if balance.source is not None and balance.source[0] == self.generation and balance.source[1] == fallback:
            balance.source = (balance.source[0], nickname, balance.source[2])

    def _apply_corrected_character(self, nickname):
        """The user typed the real nickname: replace the OCR guess without aborting meso tracking."""
        session = self.session
        previous, was_conflict = session.character_name, session.character_conflict
        session.character_name = nickname
        session.character_conflict = False
        window = None
        if self.meso_source is not None and self.meso_source[0] == self.generation:
            self.meso_source = (self.meso_source[0], nickname, self.meso_source[2])
            window = self.meso_source[2]
        else:
            hud = getattr(self, 'character_source', None)
            if hud and hud[0] == self.generation:
                window = hud[1]
        balance = session.meso
        if (balance.source is not None and balance.source[0] == self.generation
                and (window is None or window == balance.source[2])):
            balance.source = (balance.source[0], nickname, balance.source[2])
            # Same measurement and window: only the misread nickname tripped the source check.
            if window is not None or was_conflict:
                balance.source_changed = False
        if previous != nickname and session.rows:
            try:
                self.save_summary()
            except OSError as exc:
                tracker.log_error('사냥 기록 캐릭터 저장', exc)

    def apply_character_results(self, now):
        while not self.character_results.empty():
            generation, window, stamp, job, nickname, key = self.character_results.get_nowait()
            source = generation, window
            if source != self.character_source or generation != self.generation or now - stamp > 15:
                continue
            previous = self.nickname_sample
            if previous and stamp <= previous[1]:
                continue
            self.nickname_sample = (source, stamp, key) if key else None
            old_job, old_name = self.character_candidate
            registered = self.nickname_patterns.get(key)
            confirmed_name = registered or (nickname if nickname and nickname == old_name
                                            and previous and previous[2] == key else None)
            self.character_candidate = (job, nickname)
            self.set_detected_character((job if job == old_job else None, confirmed_name))
            self.character_recheck_at = now + (self.CHARACTER_RECHECK_SECONDS if confirmed_name else 2.0)
        if self.nickname_sample and now - self.nickname_sample[1] > 15:
            self.set_character_source(None)

    def scan_buff_expiry(self, frame, stamp):
        """Worker thread: read the buff row's digit colours and update the 1-minute warning state."""
        watch = self.buff_expiry
        if self.buff_has_templates:
            for kind, x in self.buff_detector.last_centers.items():
                if self.buff_detector.last_result.get(kind) == 'active':
                    watch.note_match(kind, buff_expiry.slot_at(x, frame.width, frame.height), stamp)
        if watch.update(buff_expiry.scan(frame), stamp):
            self.buff_alert_pending = True

    def refresh_buff_warning(self, now):
        """GUI thread: show or hide the buff warning chips from the latest scan (no scanning here)."""
        text = self.buff_expiry.text(now) if self.buff_warn else ''
        if getattr(self, 'buff_alert_pending', False):
            self.buff_alert_pending = False
            if text:
                self.notify(text, now, beep=False)
        for chip in (self.buff_warn_chip, self.compact_buff_warn_chip):
            if chip.text() != text:
                chip.setText(text)
                chip.setToolTip('버프 아이콘의 남은 시간이 초 단위(주황색 숫자)로 바뀌었어요' if text else '')
            if chip.isHidden() == bool(text):
                chip.setVisible(bool(text))

    def apply_buff_results(self, now):
        session = self.session
        while not self.buff_results.empty():
            generation, window, revision, stamp, readings = self.buff_results.get_nowait()
            if (not self.running or (generation, window) != self.buff_window
                    or generation != self.generation or revision != self.buff_revision):
                continue
            start = self.buff_confirmation.observe((generation, window), stamp, readings)
            if session.started is not None and start is not None:
                session.exp_buffs_dirty |= exp_buffs.record(
                    session.exp_buff_intervals, self.buff_confirmation.current,
                    start - session.started, stamp - session.started)
        if (self.running and session.exp_buffs_dirty and session.rows and not session.ledger_dirty
                and now - self.buff_last_flush >= 10):
            self.buff_last_flush = now
            try:
                self.save_summary()
            except OSError as exc:
                tracker.log_error('경험치 버프 구간 저장', exc)
        if not self.buff_has_templates:
            text = '경험치 버프 · 아이콘 미등록'
        elif self.running:
            text = self.buff_confirmation.text(self.generation, now)
        else:
            text = '경험치 버프 · 측정 대기'
        self.set_card_line(self.buff_label, text, visible=self.buff_has_templates)

    def apply_potion_results(self, now):
        session = self.session
        slots = {slot['name']: slot.get('unit_cost', 0) for slot in getattr(self, 'potion_slots', ())}
        if self.potion_reader.take_bindings():
            self.save_config()  # old manual slots were matched to their icon on the bar; keep that link
        while not self.potion_results.empty():
            generation, window, stamp, readings = self.potion_results.get_nowait()
            if not self.running or generation != self.generation or window is None:
                continue
            source = (generation, window, session.session_id)
            if self.potion_source != source:
                self.potion_source = source
                self.potion_confirmations = {}
            unique = {}
            for name, value in readings:
                if name in unique and unique[name] != value:
                    unique[name] = None
                else:
                    unique[name] = value
            self.potion_candidates = sum(value is not None for value in unique.values())
            for name in dict.fromkeys((*unique, *self.potion_confirmations)):
                conf = self.potion_confirmations.get(name)
                if conf is None:
                    conf = potions.LiveSlot(session.potions.items.get(name, {}).get('end'))
                    self.potion_confirmations[name] = conf
                confirmed = conf.observe(unique.get(name), stamp)
                if confirmed is not None:
                    session.potions_dirty |= session.potions.observe_live(
                        name, confirmed, slots.get(name, 0), stamp, session.elapsed(stamp),
                        auto=name not in slots, rebase=conf.rebase, baseline=conf.baseline)
        session.potions.refresh_freshness(now, self.running)
        if (self.running and session.potions_dirty and session.rows and not session.ledger_dirty
                and now - self.potion_last_flush >= 10):
            self.potion_last_flush = now
            try:
                self.save_summary()
            except OSError as exc:
                tracker.log_error('포션 소모 기록 저장', exc)
        self.update_potion_display(now)

    def _show_refit(self, widget, visible):
        """Show or hide a detailed-view widget and refit the window when its state flips."""
        if widget.isHidden() == visible:
            widget.setVisible(visible)
            if not self.compact:
                from display_panel import resize
                resize(self)

    def _lowest_potion_slot(self, active):
        """(name, remaining, at-start count, minutes left or None) of the slot that runs out first."""
        items = {name: item for name, item in self.session.potions.items.items()
                 if item['end'] is not None and name not in self.session.potions.stale
                 and (not item.get('auto') or item['used'])}
        if not items:
            return None
        left = self.session.potions.minutes_left(active)
        known = {name: minutes for name, minutes in left.items() if name in items}
        name = min(known, key=known.get) if known else min(items, key=lambda key: items[key]['end'])
        item = items[name]
        return name, item['end'], item['start'] or item['end'], known.get(name)

    def update_potion_display(self, now):
        label = getattr(self, 'potion_label', None)
        if label is None:
            return
        active = self.session.active_elapsed(now) if self.session.started is not None else None
        text = self.session.potions.summary_text(active_seconds=active)
        if not text and self.running:
            text = f'포션 자동 인식 · {getattr(self, "potion_candidates", 0)}개'
        if not text:
            idle_key = (self.session.session_id, label.isHidden())
            if not self.running and idle_key == getattr(self, '_idle_potion_key', None):
                self._refresh_compact_meso(now)
                return
            self.set_card_line(label, '', visible=False)
            self._refresh_potion_widgets(now, None)
            self._refresh_compact_meso(now)
            self._idle_potion_key = (self.session.session_id, label.isHidden()) if not self.running else None
            return
        self._idle_potion_key = None
        self.set_card_line(label, text, visible=True)
        tone = 'low' if self.session.potions.low_supply(active) is not None else ''
        if label.property('tone') != tone:
            label.setProperty('tone', tone)
            label.style().unpolish(label)
            label.style().polish(label)
        self._refresh_potion_widgets(now, active)
        self._refresh_compact_meso(now)

    def _refresh_potion_widgets(self, now, active):
        """Detailed-view potion extras: warning chip, cost row and the remaining-count donut."""
        if not hasattr(self, 'potion_donut'):
            return
        state = self.session.potions
        low = state.low_supply(active) if active is not None else None
        chip_text = f'⚠ {low[0]} {potions.format_minutes(low[1])}' if low is not None else ''
        if self.potion_chip.text() != chip_text:
            self.potion_chip.setText(chip_text)
            self.potion_chip.setToolTip(f'{low[0]} 약 {potions.format_minutes(low[1])} 뒤 바닥' if low else '')
        self.potion_chip.setVisible(low is not None)
        cost = state.total_cost()
        if cost > 0:
            cost_text = f'-{meso.format_short(cost, signed=False)}'
            if self.potion_cost_value.text() != cost_text:
                self.potion_cost_value.setText(cost_text)
            self.potion_cost_value.setToolTip(f'포션 소모 {state.total_used():,}개 (-{cost:,} 메소)')
        self._show_refit(self.potion_cost_row, cost > 0)
        slot = self._lowest_potion_slot(active) if active is not None or state.items else None
        if slot is None:
            self.potion_donut.set_state(None, None)
        else:
            name, left, start, minutes = slot
            self.potion_donut.set_state(left, start, potions.format_minutes(minutes) if minutes is not None else '')
            tip = f'{name} 남은 {left:,}개'
            self.potion_donut.setToolTip(tip + (f' · 약 {potions.format_minutes(minutes)} 뒤 바닥' if minutes is not None else ''))
        self._show_refit(self.potion_donut, slot is not None)
