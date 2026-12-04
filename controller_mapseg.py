"""Map change detection while measuring, and the 'compared with usual on this map' chip."""
import queue

import map_compare
import map_name
import map_segments
import tracker


class MapSegmentMixin:
    def _mapseg_state(self):
        if not hasattr(self, 'map_check_results'):
            self.map_check_results = queue.Queue()
            self.map_baseline_results = queue.Queue()
            self.map_check_due = None
            self.map_check_busy = False
            self.map_baseline_key = None
            self.map_baseline = None
            self.map_compare_at = 0.0

    # ---- probe thread: re-read the minimap title now and then (the 200 ms GUI tick never does OCR) ----

    def check_map_change(self, stamp, frame):
        self._mapseg_state()
        session = self.session
        if not (self.running and session.started is not None and map_name.available()
                and not self.stop.is_set() and not self.map_check_busy):
            return
        due = self.map_check_due
        if due is None or due[0] != session.session_id:
            self.map_check_due = (session.session_id, stamp+map_segments.CHECK_SECONDS)
            return
        if stamp < due[1]:
            return
        self.map_check_due = (session.session_id, stamp+map_segments.CHECK_SECONDS)
        self.map_check_busy = True
        session_id = session.session_id

        def work():
            name = None
            try:
                raw = map_name.read_title(map_name.title_area(frame))
                name = map_name.resolve(raw) if raw else None  # None = unreadable, never a change
            except Exception as exc:
                tracker.log_error('사냥터 변경 확인', exc)
            finally:
                self.map_check_busy = False
            self.map_check_results.put((session_id, stamp, name))

        self._start_thread(target=work, name='map-check')

    # ---- GUI tick: cheap bookkeeping only ----

    def apply_map_checks(self):
        self._mapseg_state()
        session = self.session
        while True:
            try:
                session_id, stamp, name = self.map_check_results.get_nowait()
            except queue.Empty:
                return
            if (session_id != session.session_id or not self.running or session.started is None
                    or session.first is None):
                continue
            changed = session.map_segments.observe(
                name, max(0.0, stamp-session.started), session.last[0]-session.first[0],
                session.meso.observed_delta())
            if changed and session.map_segments.closed:
                self.status.set(f'사냥터 이동 감지 · {name}')

    def current_map_label(self):
        """(map name as the ranking will know it, number of earlier segments) for the running session."""
        from record_history import load_memos
        segments = self.session.map_segments
        name = segments.current
        if name is None:
            return None, 0
        if not segments.closed:  # the memo names the first map and wins over the OCR spelling
            name = load_memos().get(self.session.session_id) or name
        return name, len(segments.closed)

    def current_map_rate(self, now):
        """EXP/min on the current map: the UI's 누적 분당 평균 while on one map, else the current segment's."""
        session = self.session
        hunted = session.elapsed(now)
        current = session.map_segments.segments(
            hunted, session.last[0]-session.first[0], session.meso.observed_delta())[-1]
        if current['active'] < map_compare.MIN_CURRENT_SECONDS:
            return None
        if current['start'] <= 0 and not session.map_segments.closed:
            return session.rate_estimate(now)['cumulative']
        return current['exp']*60/current['active']

    def update_map_compare(self, now):
        """Refresh the chip at most every 5 s; the baseline is computed once per map in a worker thread."""
        self._mapseg_state()
        if now - self.map_compare_at < 5.0:
            return
        self.map_compare_at = now
        session = self.session
        result = None
        if self.running and session.started is not None and session.first is not None:
            label, _ = self.current_map_label()
            if label:
                character = session.character_name or getattr(self, 'current_character', None) or ''
                key = (label, character, session.session_id)
                if key != self.map_baseline_key:
                    self.map_baseline_key, self.map_baseline = key, None
                    self._start_baseline(key)
                self._drain_baselines()
                if self.map_baseline is not None:
                    result = map_compare.chip(self.current_map_rate(now), self.map_baseline)
        self.show_map_compare(result)

    def _start_baseline(self, key):
        label, character, session_id = key

        def work():
            base = None
            try:
                import record_history
                base = map_compare.baseline(record_history.collect(), label, character, session_id)
            except Exception as exc:
                tracker.log_error('이 맵 평소 기록 계산', exc)
            self.map_baseline_results.put((key, base))

        self._start_thread(target=work, name='map-baseline')

    def _drain_baselines(self):
        while True:
            try:
                key, base = self.map_baseline_results.get_nowait()
            except queue.Empty:
                return
            if key == self.map_baseline_key:
                self.map_baseline = base

    def show_map_compare(self, result):
        text, tone, tip = result or ('', '', '')
        for chip, label in ((getattr(self, 'map_compare_chip', None), text),
                            (getattr(self, 'compact_map_chip', None), text.replace('이 맵 평소 대비 ', '평소 '))):
            if chip is None:
                continue
            if chip.text() != label:
                chip.setText(label)
            if chip.toolTip() != tip:
                chip.setToolTip(tip)
            self._set_chip_tone(chip, tone)
            if chip.isHidden() == bool(result):
                chip.setVisible(bool(result))
