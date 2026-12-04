"""Past measurements with hunting-spot memos, for comparing efficiency."""
import json
import threading
from datetime import datetime, timedelta
from pathlib import Path

import exp_buffs
import liquid_glass
import tracker

MEMO_FILE = 'memos.json'
# Character names typed by the user. They override OCR without touching the record files.
CHARACTER_FILE = 'character-names.json'
# Blocked records the user reviewed and wants counted anyway: {session_id: true}.
BLOCKED_ACK_FILE = 'blocked-ack.json'
JUMP_REASON = '캐릭터 전환 의심 · 레벨 점프 초과'
INHERIT_TOLERANCE = .05   # EXP continuity window (share of the level's requirement)
CACHE_FILE = '.summary-cache.json'
CACHE_VERSION = 7
_cache_lock = threading.Lock()
_memory_cache = {}


def memo_path(base=None):
    return Path(base or tracker.BASE)/'records'/MEMO_FILE


def character_path(base=None):
    return Path(base or tracker.BASE)/'records'/CHARACTER_FILE


def _load_map(path):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_entries(path, entries, limit):
    """Set or clear several session ids in one atomic write; returns the cleaned texts."""
    import records_backup
    with records_backup.SHARED_JSON_LOCK:
        data = _load_map(path)
        cleaned = {}
        for session_id, text in entries.items():
            text = ' '.join(str(text).split())[:limit]
            if text: data[session_id] = text
            else: data.pop(session_id, None)
            cleaned[session_id] = text
        records_backup.atomic_write_json(path, data)
    return cleaned


def load_memos(base=None):
    return _load_map(memo_path(base))


def save_memo(session_id, text, base=None):
    return _save_entries(memo_path(base), {session_id: text}, 60)[session_id]


def save_memos(entries, base=None):
    return _save_entries(memo_path(base), entries, 60)


def load_character_names(base=None):
    return _load_map(character_path(base))


def save_character_names(entries, base=None):
    """An empty name removes the override, so the detected name (if any) shows again."""
    return _save_entries(character_path(base), entries, 24)


def blocked_ack_path(base=None):
    return Path(base or tracker.BASE)/'records'/BLOCKED_ACK_FILE


def load_blocked_ack(base=None):
    try:
        data = json.loads(blocked_ack_path(base).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return {str(k): True for k, v in data.items() if v} if isinstance(data, dict) else {}


def save_blocked_ack(entries, base=None):
    """entries: {session_id: bool}; False removes the acknowledgement."""
    import records_backup
    with records_backup.SHARED_JSON_LOCK:
        data = load_blocked_ack(base)
        for session_id, value in entries.items():
            if value: data[str(session_id)] = True
            else: data.pop(str(session_id), None)
        records_backup.atomic_write_json(blocked_ack_path(base), data)
    return data


def is_small_decrease_conflict(row):
    """Stopped by a tiny EXP dip: the measured part is still usable, just less certain."""
    return bool(not row.get('suspect_jump') and '작은 감소 충돌' in (row.get('stop_reason') or ''))


def load_session_meso(session_id, base=None):
    """Load SessionMeso directly from a saved session's JSON summary."""
    import meso
    path = Path(base or tracker.BASE) / 'records' / f'{session_id}.json'
    try:
        payload = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get('meso'), dict):
        return None
    return meso.SessionMeso(payload['meso'])


def save_meso_marks(session_id, marked, base=None):
    """Persist updated large-change trade exclusions back to a saved session JSON."""
    import meso
    import records_backup
    path = Path(base or tracker.BASE) / 'records' / f'{session_id}.json'
    with records_backup.SHARED_JSON_LOCK:
        payload = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(payload, dict) or not isinstance(payload.get('meso'), dict):
            raise ValueError('저장된 메소 기록이 없어요.')
        balance = meso.SessionMeso(payload['meso'])
        balance.marked = {i for i in marked if isinstance(i, int) and 0 <= i < len(balance.large_changes)}
        updated = dict(payload['meso'])
        updated['marked'] = sorted(balance.marked)
        payload['meso'] = updated
        records_backup.atomic_write_json(path, payload)
    return balance


def classify_meso_dialog(parent, balance, *, title='큰 메소 변동 분류', suggestions=None, precheck=None):
    """Modal checkbox dialog to toggle trade/purchase exclusions with live net-meso preview."""
    from PySide6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

    suggestions = suggestions or {}
    precheck = set(precheck or ())
    theme = liquid_glass.dialog_theme(parent)
    tokens = liquid_glass.get_tokens(theme)
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    dialog.setStyleSheet(liquid_glass.build_dialog_stylesheet(theme))
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(16, 14, 16, 14)
    layout.setSpacing(8)
    intro = QLabel('거래·구매·창고 이동에 해당하는 변동을 체크하면 사냥 메소 계산에서 제외돼요.')
    intro.setWordWrap(True)
    layout.addWidget(intro)

    boxes = []
    for idx in range(len(balance.large_changes)):
        label = f'{idx + 1}. {balance.describe_change(idx)}'
        if suggestions.get(idx):
            label += f' · {suggestions[idx]}'
        box = QCheckBox(label)
        box.setChecked(idx in balance.marked or idx in precheck)
        layout.addWidget(box)
        boxes.append(box)

    preview = QLabel()
    preview.setStyleSheet(f"color:{tokens['accent_pos']}; font-weight:600; padding-top:4px;")
    layout.addWidget(preview)

    def refresh_preview():
        if balance.start is None or balance.end is None:
            preview.setText('')
            return
        excluded = sum(
            balance.large_changes[i] for i, box in enumerate(boxes) if box.isChecked()
        )
        net = balance.end - balance.start - excluded
        extra = f' (거래·구매 {excluded:+,} 제외)' if excluded else ''
        preview.setText(f'적용 후 사냥 메소: {net:+,}{extra}')

    for box in boxes:
        box.toggled.connect(refresh_preview)
    refresh_preview()

    actions = QHBoxLayout()
    actions.addStretch()
    save = QPushButton('적용')
    cancel = QPushButton('취소')
    save.clicked.connect(dialog.accept)
    cancel.clicked.connect(dialog.reject)
    actions.addWidget(save)
    actions.addWidget(cancel)
    layout.addLayout(actions)
    if dialog.exec() == QDialog.DialogCode.Accepted:
        return {i for i, box in enumerate(boxes) if box.isChecked()}
    return None


def summarize(csv_path):
    """One row per record; None when it has no usable hunting time."""
    csv_path = Path(csv_path)
    level = assigned = None
    map_parts = []
    try:
        summary = json.loads(csv_path.with_suffix('.json').read_text(encoding='utf-8'))
        import map_segments
        map_parts = map_segments.valid_segments(summary.get('map_segments'))
        level = summary.get('level')
        assigned = summary.get('character_assigned')
        assigned = assigned if isinstance(assigned, str) and assigned.strip() else None
    except (OSError, ValueError, AttributeError):
        pass
    try:
        session = tracker.load_saved_session(csv_path, level, 0.0)
    except (OSError, ValueError, KeyError, TypeError, ZeroDivisionError):
        return None
    if session is None or (session.started is None and not session.blocked):
        return None
    active, idle = session.active_elapsed(0.0), session.idle(0.0)
    gained = session.last[0]-session.first[0]
    if gained <= 0 and not session.blocked:
        return None
    rate = session.rate_estimate(0.0)
    # A level-up bigger than one game step usually means another character's EXP was read.
    suspect_jump = any((new - old) > (3 if old < tracker.BURNING_MAX_LEVEL else 2)
                       for old, new, _ in session.level_ups)
    blocked, stop_reason = session.blocked, session.stop_reason
    if suspect_jump:
        blocked = True
        stop_reason = stop_reason or JUMP_REASON
    end_level = level if level is not None else session.level
    try:
        started = datetime.strptime(csv_path.stem[:15], '%Y%m%d-%H%M%S')
    except ValueError:
        started = None
    import segments
    return dict(session_id=csv_path.stem, started=started, level=level, active=active, idle=idle,
                character_name=session.character_name or assigned, exp_buff_intervals=session.exp_buff_intervals,
                level_ups=len(session.level_ups), meso=session.meso.hunted(), meso_trade=session.meso.excluded_trade(),
                meso_large_changes=len(session.meso.large_changes),
                meso_seconds=session.meso.measured_seconds(active) if session.meso.hunted() is not None else None,
                potions=session.potions.as_dict(),
                gained=gained, per_minute=rate['cumulative'], rate_gain=rate['rate_gain'],
                rate_seconds=rate['duration'], gap=session.gap_seconds(0.0), gap_gain=session.gap_gain,
                blocked=blocked, stop_reason=stop_reason, suspect_jump=suspect_jump,
                start_level=session.level_ups[0][0] if session.level_ups else end_level, end_level=end_level,
                start_exp_raw=(session.first[0] + sum(shift for _, _, shift in session.level_ups)
                               if session.first is not None else None),
                end_exp_raw=session.last[0] if session.last is not None else None,
                changes=segments.find_changes(session.minute_snapshots), map_segments=map_parts)


def _record_stamp(csv_path):
    """Return [csv_mtime_ns, csv_size, json_mtime_ns, json_size] for cache validation."""
    csv_stat = csv_path.stat()
    json_path = csv_path.with_suffix('.json')
    try:
        json_stat = json_path.stat()
        return [csv_stat.st_mtime_ns, csv_stat.st_size, json_stat.st_mtime_ns, json_stat.st_size]
    except OSError:
        return [csv_stat.st_mtime_ns, csv_stat.st_size, 0, 0]


def _encode_cached_row(row):
    if row is None:
        return None
    encoded = dict(row)
    started = encoded.get('started')
    encoded['started'] = started.isoformat() if isinstance(started, datetime) else None
    return encoded


def _decode_cached_row(entry):
    if entry is None:
        return None
    row = dict(entry)
    started = row.get('started')
    if isinstance(started, str):
        try:
            row['started'] = datetime.fromisoformat(started)
        except ValueError:
            row['started'] = None
    row['changes'] = [dict(change) for change in row.get('changes') or ()]
    row['exp_buff_intervals'] = {
        key: [list(span) for span in spans]
        for key, spans in (row.get('exp_buff_intervals') or {}).items()
        if isinstance(spans, list)
    }
    return row


def _load_summary_cache(folder):
    key = str(folder.resolve()) if folder.exists() else str(folder)
    with _cache_lock:
        cached = _memory_cache.get(key)
        if cached is not None:
            return dict(cached)
    path = folder / CACHE_FILE
    try:
        payload = json.loads(path.read_text(encoding='utf-8'))
        if isinstance(payload, dict) and payload.get('version') == CACHE_VERSION and isinstance(payload.get('entries'), dict):
            entries = payload['entries']
            with _cache_lock:
                _memory_cache[key] = dict(entries)
            return dict(entries)
    except (OSError, ValueError):
        pass
    return {}


def _save_summary_cache(folder, entries):
    key = str(folder.resolve()) if folder.exists() else str(folder)
    with _cache_lock:
        _memory_cache[key] = dict(entries)
    path = folder / CACHE_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix('.json.tmp')
        temporary.write_text(json.dumps({'version': CACHE_VERSION, 'entries': entries}, ensure_ascii=False), encoding='utf-8')
        temporary.replace(path)
    except OSError:
        pass


def collect(base=None):
    folder = Path(base or tracker.BASE)/'records'
    rows = []
    cache = _load_summary_cache(folder) if folder.is_dir() else {}
    dirty = False
    seen = set()
    if folder.is_dir():
        for path in sorted(folder.glob('[0-9]*.csv'), reverse=True):
            session_id = path.stem
            seen.add(session_id)
            try:
                stamp = _record_stamp(path)
            except OSError:
                continue
            cached = cache.get(session_id)
            if isinstance(cached, dict) and cached.get('stamp') == stamp:
                row = _decode_cached_row(cached.get('row'))
            else:
                row = summarize(path)
                cache[session_id] = {'stamp': stamp, 'row': _encode_cached_row(row)}
                dirty = True
            if row:
                rows.append(row)
        stale = [sid for sid in cache if sid not in seen]
        if stale:
            for sid in stale:
                cache.pop(sid, None)
            dirty = True
        if dirty:
            _save_summary_cache(folder, cache)
    memos = load_memos(base)
    names = load_character_names(base)
    import segments
    import jev_assist
    tags = segments.load_tags(base)
    stalls = jev_assist.load_stalls(base)
    acks = load_blocked_ack(base)
    for row in rows:
        row['stalls'] = stalls.get(row['session_id'], {})
        row['memo'] = memos.get(row['session_id'], '')
        row['detected_character'] = row['character_name']
        row['blocked_ack'] = bool(acks.get(row['session_id']))
        row.setdefault('suspect_jump', False)
        for key in ('start_level', 'end_level', 'start_exp_raw', 'end_exp_raw'):
            row.setdefault(key, None)
        if row['session_id'] in names:
            row['character_name'] = names[row['session_id']]
        for change in row['changes']:
            change['tag'] = tags.get(row['session_id'], {}).get(str(change['minute']), '')
    inherit_characters(rows)
    return rows


def _continues(prev, start_level, start_exp):
    """True when this record starts where `prev` ended (same level, or right after its level-up)."""
    end_exp, end_level = prev.get('end_exp_raw'), prev.get('end_level')
    if end_exp is None or end_level is None:
        return False
    if end_level == start_level:
        return 0 <= start_exp - end_exp <= tracker.EXP_TABLE[start_level] * INHERIT_TOLERANCE
    if end_level == start_level - 1 and end_level in tracker.EXP_TABLE:
        need = tracker.EXP_TABLE[end_level]
        return 0 <= need - end_exp + start_exp <= need * INHERIT_TOLERANCE
    return False


def inherit_characters(rows):
    """Name unnamed records whose EXP continues an earlier named record of the same character."""
    for row in rows:
        row['character_inferred'] = False
    order = sorted(rows, key=lambda row: (row['started'] or datetime.min, row['session_id']))
    last_by_level = {}   # end level -> latest record that ended there
    for row in order:
        if row.get('suspect_jump'):
            # Its EXP belongs to an unknown character: never chain across it.
            for level in (row.get('start_level'), row.get('end_level')):
                last_by_level.pop(level, None)
            continue
        if row['character_name'] is None:
            start_level, start_exp = row.get('start_level'), row.get('start_exp_raw')
            if start_level in tracker.EXP_TABLE and start_exp is not None:
                for prev in (last_by_level.get(start_level), last_by_level.get(start_level - 1)):
                    if prev is not None and _continues(prev, start_level, start_exp):
                        row['character_name'] = prev['character_name']
                        row['character_inferred'] = True
                        break
        # Any record of another character on this level breaks the chain for later rows.
        if row.get('end_level') is not None:
            if row['character_name'] is not None:
                last_by_level[row['end_level']] = row
            else:
                last_by_level.pop(row['end_level'], None)
    return rows


def filter_rows(all_rows, *, character=None, period=None, query='', now=None):
    """Filter collected rows by character, time window, and search text."""
    since = None
    if period in ('today', '7d', '30d'):
        current = now or datetime.now()
        today = current.replace(hour=0, minute=0, second=0, microsecond=0)
        since = today if period == 'today' else today - timedelta(days=6 if period == '7d' else 29)
    needle = ' '.join(str(query or '').split()).casefold()
    compact_needle = spot_key(needle) if needle else ''
    result = []
    for row in all_rows:
        if character is not None and (row.get('character_name') or '') != character:
            continue
        if since is not None:
            started = row.get('started')
            if started is None or started < since:
                continue
        if needle:
            memo = row.get('memo') or ''
            char = row.get('character_name') or ''
            level = f"lv.{row['level']}" if row.get('level') is not None else ''
            haystack = f'{memo} {char} {level}'.casefold()
            if needle not in haystack and (not compact_needle or compact_needle not in spot_key(memo)):
                continue
        result.append(row)
    return result


def spot_key(memo):
    """Same spot regardless of spacing: '사자왕의성 · 낮은 성벽2' == '사자왕의 성 · 낮은 성벽2'."""
    return ''.join(str(memo).split()).replace('·', '').casefold()


def spot_spellings(memos):
    """For each spacing-insensitive key, the spelling used most often (latest wins ties)."""
    counts, latest = {}, {}
    for order, memo in enumerate(memos):
        if not memo: continue
        key = spot_key(memo)
        counts.setdefault(key, {}).setdefault(memo, 0)
        counts[key][memo] += 1
        latest.setdefault(key, {})[memo] = -order
    return {key: max(spellings, key=lambda memo: (spellings[memo], latest[key][memo]))
            for key, spellings in counts.items()}


def by_memo(rows):
    """Weighted per-minute average per hunting spot (total EXP / total hunting time)."""
    rows = list(comparable(rows))
    names = spot_spellings(row['memo'] for row in rows)
    groups = {}
    for row in rows:
        if not row['memo']: continue
        name = names[spot_key(row['memo'])]
        gained, active, count = groups.get(name, (0, 0.0, 0))
        groups[name] = (gained+row['rate_gain'], active+row['rate_seconds'], count+1)
    return sorted(((memo, gained*60/active, active, count) for memo, (gained, active, count) in groups.items()),
                  key=lambda item: -item[1])


UNKNOWN_SPOT = '사냥터 미기록'


def _spot_entry(name, group):
    gained, active, count, meso_sum, meso_sec, meso_count, best = group
    return (name, gained*60/active, active, count,
            (meso_sum*3600/meso_sec if meso_sec > 0 else None), meso_count, best)


def _row_parts(row):
    """Split one record into per-map parts: [{name, gain, seconds, meso, meso_seconds, rate}].

    Records with saved map segments attribute each segment's EXP and time to its own map. The record's
    rate_gain/rate_seconds (which exclude gaps) are shared out in proportion to the segments, so the
    parts always add up to what the record contributed before. The user's memo stays authoritative:
    it names the first segment's map, so if it differs from that segment's saved name the user renamed
    that map, and every segment of that map takes the memo. Without segments (old records) the whole
    record belongs to its memo, exactly as before.
    """
    memo = row['memo']
    segments = row.get('map_segments') or []
    total_exp = sum(item['exp'] for item in segments)
    total_active = sum(item['active'] for item in segments)
    if not segments or total_active <= 0:
        return [dict(name=memo, gain=row['rate_gain'], seconds=row['rate_seconds'], meso=row.get('meso'),
                     meso_seconds=row.get('meso_seconds') or row.get('active', 0), rate=row['per_minute'])]
    first_key = spot_key(segments[0]['map'])
    renamed = bool(memo) and spot_key(memo) != first_key
    meso_value = row.get('meso')
    meso_duration = row.get('meso_seconds') or row.get('active', 0)
    own_meso = meso_value is not None and all('meso' in item for item in segments)
    parts = []
    for item in segments:
        share = item['active']/total_active
        gain = row['rate_gain']*(item['exp']/total_exp if total_exp > 0 else share)
        meso = (item['meso'] if own_meso else meso_value*share if meso_value is not None else None)
        parts.append(dict(name=memo if renamed and spot_key(item['map']) == first_key else item['map'],
                          gain=gain, seconds=row['rate_seconds']*share, meso=meso,
                          meso_seconds=meso_duration*share,
                          rate=row['per_minute'] if len(segments) == 1 else None))
    return parts


MIN_BEST_SECONDS = 300  # a short stay on a map is too noisy to be called that map's best rate


def _spot_groups(rows, wanted):
    """Time-weighted sums per spot for rows' parts whose name test equals `wanted` (True: has a name)."""
    rows = [row for row in comparable(rows) if row['rate_seconds'] > 0]
    parts = [(row, part) for row in rows for part in _row_parts(row) if part['seconds'] > 0]
    names = spot_spellings(part['name'] for _, part in parts)
    groups, counted = {}, set()
    for row, part in parts:
        if bool(part['name']) != wanted:
            continue
        name = names[spot_key(part['name'])] if wanted else UNKNOWN_SPOT
        gained, active, count, meso_sum, meso_sec, meso_count, best = groups.get(name, (0, 0.0, 0, 0, 0.0, 0, 0))
        if part['meso'] is not None and part['meso_seconds'] > 0:
            meso_sum += part['meso']
            meso_sec += part['meso_seconds']
            meso_count += 1
        rate = part['rate']
        if rate is None and part['seconds'] >= MIN_BEST_SECONDS:
            rate = part['gain']*60/part['seconds']
        new_record = (name, row['session_id']) not in counted  # a record visiting a map twice is one record
        counted.add((name, row['session_id']))
        groups[name] = (gained+part['gain'], active+part['seconds'], count+new_record,
                        meso_sum, meso_sec, meso_count, max(best, rate or 0))
    return groups


def spot_samples(rows, name):
    """Per-record EXP/min on one map: [(session_id, EXP/min, hunting seconds)] from comparable records.

    Same attribution as the ranking; a record that visited the map twice gives one sample.
    """
    wanted = spot_key(name)
    found = {}
    for row in comparable(rows):
        if row['rate_seconds'] <= 0:
            continue
        for part in _row_parts(row):
            if part['name'] and part['seconds'] > 0 and spot_key(part['name']) == wanted:
                gain, seconds = found.get(row['session_id'], (0.0, 0.0))
                found[row['session_id']] = (gain+part['gain'], seconds+part['seconds'])
    return [(sid, gain*60/seconds, seconds) for sid, (gain, seconds) in found.items()]


def by_memo_detailed(rows):
    """(spot, EXP/min, hunting seconds, count, meso/hour, meso count, best session EXP/min), best first.

    EXP/min and meso/hour are weighted by hunting time (total gained / total time), not an average of rates.
    """
    groups = _spot_groups(rows, True)
    return sorted((_spot_entry(name, group) for name, group in groups.items()), key=lambda item: -item[1])


def unknown_spot(rows):
    """The same entry for records without a spot memo (old records, unread minimap), or None."""
    groups = _spot_groups(rows, False)
    return _spot_entry(UNKNOWN_SPOT, groups[UNKNOWN_SPOT]) if groups else None


def known_characters(base=None):
    """Names seen in records: typed, assigned, or read by OCR."""
    names = set(load_character_names(base).values())
    for path in (Path(base or tracker.BASE)/'records').glob('[0-9]*.json'):
        try:
            summary = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if not isinstance(summary, dict): continue
        for key in ('character_name', 'character_assigned'):
            if isinstance(summary.get(key), str) and summary[key].strip():
                names.add(summary[key])
    return sorted(names)


def period_summary(rows, since):
    """Totals for records that started at or after `since` (a datetime)."""
    # Unacknowledged level-jump records carry another character's EXP, so they stay out of every total.
    chosen = [row for row in rows
              if row['started'] and row['started'] >= since
              and not (row.get('suspect_jump') and not row.get('blocked_ack'))]
    rated = [row for row in comparable(chosen)]
    active = sum(row['active'] for row in chosen)
    rate_gain = sum(row['rate_gain'] for row in rated)
    rate_seconds = sum(row['rate_seconds'] for row in rated)
    spots = by_memo(chosen)
    characters = {}
    meso_total = 0
    meso_seconds = 0.0
    meso_count = 0
    for row in chosen:
        name = row['character_name'] or '캐릭터 미확인'
        characters[name] = characters.get(name, 0) + row['gained']
        if row.get('meso') is not None:
            meso_total += row['meso']
            meso_count += 1
            dur = row.get('meso_seconds') or row.get('active', 0)
            if dur > 0:
                meso_seconds += dur
    return dict(count=len(chosen), active=active, gained=sum(row['gained'] for row in chosen),
                level_ups=sum(row.get('level_ups', 0) for row in chosen),
                per_minute=rate_gain*60/rate_seconds if rate_seconds else None,
                meso_total=meso_total if meso_count else None,
                meso_per_hour=(meso_total*3600/meso_seconds if meso_count and meso_seconds > 0 else None),
                meso_count=meso_count,
                best_spot=spots[0] if spots else None,
                characters=sorted(characters.items(), key=lambda item: -item[1]))


def period_text(rows, now=None):
    from datetime import timedelta
    import meso
    now = now or datetime.now()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week = today - timedelta(days=today.weekday())
    lines = []
    for title, since in (('오늘', today), ('이번 주 (월요일부터)', week)):
        summary = period_summary(rows, since)
        if not summary['count']:
            lines.append(f'{title} · 사냥 기록 없음'); continue
        lines.append(f"{title} · {summary['count']}회 · 사냥 시간 {clock(summary['active'])} · "
                     f"획득 {summary['gained']:,} EXP")
        details = []
        if summary['per_minute'] is not None: details.append(f"분당 평균 {summary['per_minute']:,.0f}")
        if summary['meso_total'] is not None:
            meso_part = f"메소 {meso.format_short(summary['meso_total'])}"
            if summary['meso_per_hour'] is not None:
                meso_part += f" (시급 {meso.format_short(summary['meso_per_hour'])})"
            details.append(meso_part)
        if summary['level_ups']: details.append(f"레벨업 {summary['level_ups']}회")
        if summary['best_spot']:
            spot, rate, _, count = summary['best_spot']
            details.append(f'최고 효율 {spot} (분당 {rate:,.0f}, {count}회)')
        if details: lines.append('    ' + ' · '.join(details))
        if len(summary['characters']) > 1 or summary['characters'][0][0] != '캐릭터 미확인':
            lines.append('    ' + ' / '.join(f'{name} {gained:,}' for name, gained in summary['characters']))
    return '\n'.join(lines)


def by_level(rows):
    """Weighted per-minute average per level (total EXP / total hunting time)."""
    groups = {}
    for row in comparable(rows):
        if row['level'] is None: continue
        gained, active = groups.get(row['level'], (0, 0.0))
        groups[row['level']] = (gained+row['rate_gain'], active+row['rate_seconds'])
    return [(level, gained*60/active) for level, (gained, active) in sorted(groups.items())]


def comparable(rows):
    return (row for row in rows if row['per_minute'] is not None
            and (not row['blocked'] or row.get('blocked_ack') or is_small_decrease_conflict(row)))


def build_chart(rows, mode='exp', *, theme='dark'):
    """Per-minute EXP or hourly meso efficiency over time; hover a point for its details."""
    from PySide6.QtCore import Qt, QPointF, QRectF
    from PySide6.QtGui import QColor, QPainter, QPen, QPainterPath
    from PySide6.QtWidgets import QWidget, QToolTip
    import meso as meso_mod
    from qt_controller import short_exp

    tokens = liquid_glass.get_tokens(theme)

    class EfficiencyChart(QWidget):
        LEFT, RIGHT, TOP, BOTTOM = 58, 12, 14, 24

        def __init__(self, points, chart_mode):
            super().__init__()
            self.points = points  # oldest first
            self.chart_mode = chart_mode
            self.setMinimumHeight(170); self.setMouseTracking(True)
            if chart_mode == 'meso':
                total_meso = sum(r['meso'] for r in points)
                total_sec = sum(r.get('meso_seconds') or r['active'] for r in points)
                self.average = total_meso * 3600 / total_sec if total_sec else 0
            else:
                total_gain = sum(r['rate_gain'] for r in points); total_time = sum(r['rate_seconds'] for r in points)
                self.average = total_gain*60/total_time if total_time else 0

        def _val(self, row):
            if self.chart_mode == 'meso':
                sec = row.get('meso_seconds') or row['active']
                return row['meso'] * 3600 / sec if sec else 0.0
            return row['per_minute']

        def plot(self):
            return QRectF(self.LEFT, self.TOP, self.width()-self.LEFT-self.RIGHT,
                          self.height()-self.TOP-self.BOTTOM)

        def scale(self):
            values = [self._val(r) for r in self.points]
            if not values:
                return 0.0, 1.0
            low = min(0.0, min(values) * 1.1) if self.chart_mode == 'meso' else 0.0
            high = max(0.0, max(values) * 1.1) if self.chart_mode == 'meso' else (max(values) * 1.1)
            if high - low < 1:
                high = low + 1.0
            return low, high

        def position(self, index, value):
            area, (low, high) = self.plot(), self.scale()
            x = area.left()+(area.width()*index/(len(self.points)-1) if len(self.points) > 1 else area.width()/2)
            return QPointF(x, area.bottom()-(value-low)/(high-low)*area.height())

        def _fmt_axis(self, value):
            if self.chart_mode == 'meso':
                return meso_mod.format_short(value, signed=value < 0)
            return short_exp(value)

        def paintEvent(self, event):
            painter = QPainter(self); painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            area, (low, high) = self.plot(), self.scale()
            painter.fillRect(self.rect(), QColor(tokens['chart_bg']))
            painter.setPen(QColor(tokens['chart_axis']))
            for step in range(5):
                value = low+(high-low)*step/4; y = area.bottom()-area.height()*step/4
                painter.setPen(QPen(QColor(tokens['chart_grid']), 1)); painter.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
                painter.setPen(QColor(tokens['chart_axis']))
                painter.drawText(QRectF(0, y-8, self.LEFT-6, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, self._fmt_axis(value))
            if not self.points:
                empty_msg = '메소 확인 기록 없음' if self.chart_mode == 'meso' else '기록 없음'
                painter.drawText(area, Qt.AlignmentFlag.AlignCenter, empty_msg); return
            if self.chart_mode == 'meso' and low < 0 < high:
                zero_y = self.position(0, 0).y()
                painter.setPen(QPen(QColor(tokens['chart_zero']), 1))
                painter.drawLine(QPointF(area.left(), zero_y), QPointF(area.right(), zero_y))
            previous, last_label = None, -1e9
            for index, row in enumerate(self.points):  # level changes and date labels
                x = self.position(index, 0).x()
                if previous is not None and row['level'] != previous and x-last_label >= 56:
                    painter.setPen(QPen(QColor(tokens['chart_zero']), 1, Qt.PenStyle.DotLine))
                    painter.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
                    painter.setPen(QColor(tokens['chart_axis'])); painter.drawText(QPointF(x+3, area.top()+10), f'Lv.{row["level"]}')
                    last_label = x
                previous = row['level']
            labels = {0, len(self.points)-1, len(self.points)//2}
            painter.setPen(QColor(tokens['chart_axis']))
            for index in sorted(labels):
                row = self.points[index]
                if row['started']:
                    x = self.position(index, 0).x()
                    box = (QRectF(x, area.bottom()+4, 60, 16), Qt.AlignmentFlag.AlignLeft) if index == 0 else \
                          (QRectF(x-60, area.bottom()+4, 60, 16), Qt.AlignmentFlag.AlignRight) if index == len(self.points)-1 else \
                          (QRectF(x-30, area.bottom()+4, 60, 16), Qt.AlignmentFlag.AlignCenter)
                    painter.drawText(box[0], box[1], row['started'].strftime('%m/%d'))
            if self.average:
                y = self.position(0, self.average).y()
                painter.setPen(QPen(QColor(tokens['best_fg']), 1, Qt.PenStyle.DashLine))
                painter.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
                label = QRectF(area.left()+4, max(area.top(), y-17), 160, 15)
                pill_bg = QColor(tokens['chart_bg'])
                pill_bg.setAlpha(220)
                painter.fillRect(label, pill_bg)
                avg_text = (f'평균 시급 {meso_mod.format_short(self.average)}' if self.chart_mode == 'meso'
                            else f'전체 평균 {self.average:,.0f}')
                painter.drawText(label, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, avg_text)
            path = QPainterPath()
            for index, row in enumerate(self.points):
                point = self.position(index, self._val(row))
                path.moveTo(point) if index == 0 else path.lineTo(point)
            line_color = QColor(tokens['chart_line_meso'] if self.chart_mode == 'meso' else tokens['chart_line_exp'])
            painter.setPen(QPen(line_color, 2)); painter.drawPath(path)
            for index, row in enumerate(self.points):
                val = self._val(row)
                point = self.position(index, val)
                short = (row.get('meso_seconds') or row['active']) < 300
                if self.chart_mode == 'meso':
                    dot = QColor(tokens['chart_warn'] if val < 0 else tokens['chart_dot_meso_short'] if short else tokens['chart_line_meso'])
                else:
                    dot = QColor(tokens['chart_dot_exp_short'] if short else tokens['chart_dot_exp'])
                painter.setBrush(dot); painter.setPen(Qt.PenStyle.NoPen)
                painter.drawEllipse(point, 3 if short else 4, 3 if short else 4)

        def mouseMoveEvent(self, event):
            if not self.points: return
            x = event.position().x()
            index = min(range(len(self.points)), key=lambda i: abs(self.position(i, 0).x()-x))
            row = self.points[index]
            when = row['started'].strftime('%m/%d %H:%M') if row['started'] else row['session_id']
            memo = f" · {row['memo']}" if row.get('memo') else ''
            if self.chart_mode == 'meso':
                sec = row.get('meso_seconds') or row['active']
                hourly = self._val(row)
                QToolTip.showText(
                    event.globalPosition().toPoint(),
                    f"{when} · Lv.{row['level']}{memo}\n"
                    f"메소 {row['meso']:+,} · 시간당 {hourly:+,.0f} · 구간 {clock(sec)}", self)
            else:
                QToolTip.showText(event.globalPosition().toPoint(),
                    f"{when} · Lv.{row['level']}{memo}\n분당 {row['per_minute']:,.0f} · 사냥 시간 {clock(row['active'])}", self)

    if mode == 'meso':
        meso_rows = [r for r in rows if r.get('meso') is not None and (r.get('meso_seconds') or r.get('active', 0)) > 0]
        return EfficiencyChart(list(reversed(meso_rows)), 'meso')
    return EfficiencyChart(list(reversed(list(comparable(rows)))), 'exp')


def change_text(changes):
    from qt_controller import short_exp
    return ' / '.join(f"{c['minute']}분~ {short_exp(c['before'])}→{short_exp(c['after'])}"
                      + (f" ({c['tag']})" if c.get('tag') else '') for c in changes) or '—'


def clock(seconds):
    seconds = int(seconds)
    if seconds >= 3600:
        return f'{seconds//3600}:{seconds%3600//60:02d}:{seconds%60:02d}'
    return f'{seconds//60}:{seconds%60:02d}'


def buff_cell(intervals):
    lines = []
    labels = []
    for key, label in exp_buffs.LABELS.items():
        spans = intervals.get(key)
        if not isinstance(spans, list):
            continue
        times = [f'{clock(start)}–{clock(end)}' for span in spans
                 if isinstance(span, list) and len(span) == 2
                 for start, end in (span,)
                 if all(isinstance(t, (int, float)) and 0 <= t < 10**8 for t in span) and start <= end]
        if times:
            labels.append(label)
            lines.append(f'{label} ' + ', '.join(times))
    return ' · '.join(labels) or '—', '\n'.join(lines)


STYLE = liquid_glass.build_dialog_stylesheet('dark')


def stat_card(title, *, theme='dark'):
    """A summary card; returns (frame, update(summary, label)) for the filtered rows."""
    from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QVBoxLayout
    import meso as meso_mod
    from qt_controller import short_exp
    tokens = liquid_glass.get_tokens(theme)
    frame = QFrame(); frame.setObjectName('card')
    layout = QVBoxLayout(frame); layout.setContentsMargins(14, 10, 14, 10); layout.setSpacing(4)
    heading = QLabel(); heading.setObjectName('cardTitle'); layout.addWidget(heading)
    grid = QGridLayout(); grid.setHorizontalSpacing(18); grid.setVerticalSpacing(0)
    values = []
    for column, name in enumerate(('획득 EXP', '분당 평균', '메소', '사냥 시간', '레벨업')):
        value = QLabel(); value.setObjectName('statMain' if column == 0 else 'stat')
        if column == 2:
            value.setStyleSheet(f"color:{tokens['meso']}; font-size:16px; font-weight:600;")
        caption = QLabel(name); caption.setObjectName('statName')
        grid.addWidget(value, 0, column); grid.addWidget(caption, 1, column); values.append(value)
    grid.setColumnStretch(5, 1)
    layout.addLayout(grid)
    best = QLabel(); best.setObjectName('best'); layout.addWidget(best)

    def update(summary):
        heading.setText(f"{title} · {summary['count']}회" if summary['count'] else f'{title} · 사냥 기록 없음')
        rate = summary['per_minute']
        meso_total = summary.get('meso_total')
        texts = (short_exp(summary['gained']) if summary['count'] else '—',
                 f'{rate:,.0f}' if rate is not None else '—',
                 meso_mod.format_short(meso_total) if meso_total is not None else '—',
                 clock(summary['active']) if summary['count'] else '—',
                 f"{summary['level_ups']}회" if summary['count'] else '—')
        for label, text in zip(values, texts): label.setText(text)
        values[0].setToolTip(f"{summary['gained']:,} EXP")
        if meso_total is not None:
            tip = f"{meso_total:+,} 메소 ({summary.get('meso_count', 0)}건)"
            if summary.get('meso_per_hour') is not None:
                tip += f" · 평균 시급 {summary['meso_per_hour']:+,.0f}"
            values[2].setToolTip(tip)
        else:
            values[2].setToolTip('확인된 메소 기록 없음')
        if summary['best_spot']:
            spot, spot_rate, _, _ = summary['best_spot']
            best.setText(f'🏆 최고 효율 · {spot} (분당 {spot_rate:,.0f})')
        else:
            best.setText('사냥터 메모를 적으면 최고 효율 사냥터를 알려 드려요.')
        if len(summary['characters']) > 1:
            best.setToolTip(' / '.join(f'{name} {gained:,}' for name, gained in summary['characters']))
    return frame, update


def ranking_table(first_header, *, theme='dark'):
    """Rank / name / per-minute bar / hunting time / count."""
    from PySide6.QtCore import Qt, QRectF
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import (QTableWidget, QHeaderView, QAbstractItemView, QStyledItemDelegate)

    tokens = liquid_glass.get_tokens(theme)

    class BarDelegate(QStyledItemDelegate):
        def paint(self, painter, option, index):
            share = index.data(Qt.ItemDataRole.UserRole) or 0
            box = QRectF(option.rect).adjusted(4, 6, -8, -6)
            painter.save()
            painter.fillRect(QRectF(box.left(), box.top(), box.width()*share, box.height()), QColor(tokens['bar_fill']))
            painter.setPen(QColor(tokens['text_primary']))
            painter.drawText(box.adjusted(6, 0, 0, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                             index.data())
            painter.restore()

    table = QTableWidget(0, 5)
    table.setHorizontalHeaderLabels(['#', first_header, '분당 평균', '사냥 시간', '횟수'])
    table.verticalHeader().setVisible(False)
    table.setAlternatingRowColors(True); table.setShowGrid(False)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setItemDelegateForColumn(2, BarDelegate(table))
    header = table.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
    return table


def spot_ranking_table(*, theme='dark'):
    """Rank / spot / per-minute EXP bar / hourly meso / hunting time / count."""
    from PySide6.QtCore import Qt, QRectF
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import (QTableWidget, QHeaderView, QAbstractItemView, QStyledItemDelegate)

    tokens = liquid_glass.get_tokens(theme)

    class BarDelegate(QStyledItemDelegate):
        def paint(self, painter, option, index):
            share = index.data(Qt.ItemDataRole.UserRole) or 0
            box = QRectF(option.rect).adjusted(4, 6, -8, -6)
            painter.save()
            painter.fillRect(QRectF(box.left(), box.top(), box.width()*share, box.height()), QColor(tokens['bar_fill']))
            painter.setPen(QColor(tokens['text_primary']))
            painter.drawText(box.adjusted(6, 0, 0, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                             index.data())
            painter.restore()

    table = QTableWidget(0, 7)
    table.setHorizontalHeaderLabels(['#', '사냥터', '분당 EXP', '시간당 메소', '사냥 시간', '횟수', '최고 분당'])
    table.verticalHeader().setVisible(False)
    table.setAlternatingRowColors(True); table.setShowGrid(False)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setItemDelegateForColumn(2, BarDelegate(table))
    header = table.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
    return table


def fill_spot_ranking(table, entries, unknown=None):
    """entries: (name, per_minute, active, count, meso_per_hour, meso_count, best_per_minute).

    An entry named `unknown` (records without a spot) is shown last, unranked and marked so it cannot be merged."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QTableWidgetItem
    entries = list(entries)
    shown = entries + ([unknown] if unknown else [])
    top = max((entry[1] for entry in entries), default=0) or 1
    table.setRowCount(len(shown))
    for index, (name, rate, active, count, meso_hour, meso_count, best) in enumerate(shown):
        is_unknown = bool(unknown) and index == len(entries)
        meso_text = '—' if meso_hour is None else f'{meso_hour:+,.0f}'
        cells = ['' if is_unknown else str(index+1), name, f'{rate:,.0f}', meso_text, clock(active), str(count),
                 f'{best:,.0f}']
        for column, text in enumerate(cells):
            item = QTableWidgetItem(text)
            if is_unknown:
                item.setData(Qt.ItemDataRole.UserRole+1, True)
                if column == 1:
                    item.setToolTip('사냥터 메모가 없는 기록이에요 (이전 버전 기록 · 미니맵을 못 읽은 기록). '
                                    '기록 탭에서 사냥터를 적으면 여기서 빠져요.')
            if column == 2:
                item.setData(Qt.ItemDataRole.UserRole, rate/top)
            if column == 3 and meso_hour is not None:
                item.setToolTip(f'메소 확인 기록 {meso_count}건 가중 평균 (시간당 {meso_hour:+,.0f} 메소)')
            if column in (0, 3, 4, 5, 6):
                item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            table.setItem(index, column, item)


def fill_ranking(table, entries):
    """entries: (name, per_minute, active seconds, count), best first."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QTableWidgetItem
    top = max((rate for _, rate, _, _ in entries), default=0) or 1
    table.setRowCount(len(entries))
    for index, (name, rate, active, count) in enumerate(entries):
        cells = [str(index+1), name, f'{rate:,.0f}', clock(active), str(count)]
        for column, text in enumerate(cells):
            item = QTableWidgetItem(text)
            if column == 2: item.setData(Qt.ItemDataRole.UserRole, rate/top)
            if column in (0, 3, 4): item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            table.setItem(index, column, item)


def level_ranking(rows):
    """Like by_memo, but per level, highest level first."""
    groups = {}
    for row in comparable(rows):
        if row['level'] is None: continue
        gained, active, count = groups.get(row['level'], (0, 0.0, 0))
        groups[row['level']] = (gained+row['rate_gain'], active+row['rate_seconds'], count+1)
    return [(f'Lv.{level}', gained*60/active, active, count)
            for level, (gained, active, count) in sorted(groups.items(), reverse=True) if active]


def meso_cell(row):
    return '—' if row.get('meso') is None else f"{row['meso']:+,}"


def meso_detail(row):
    if row.get('meso') is None:
        return '메소 · 같은 캐릭터와 게임 창에서 시작·종료 잔액 확인 안 됨'
    import meso
    trade = row.get('meso_trade') or 0
    sec = row.get('meso_seconds') or row.get('active')
    per_minute = row['meso'] * 60 / sec if sec else None
    per_hour = row['meso'] * 3600 / sec if sec else None
    text = f"메소 {row['meso']:+,}"
    if per_minute is not None:
        text += f' · 분당 {per_minute:,.0f} · 시간당 {meso.format_short(per_hour)}'
    active = row.get('active') or 0
    if sec and active and abs(active - sec) >= 30:
        text += f' · 측정 구간 {clock(sec)}'
    large = row.get('meso_large_changes') or 0
    if large:
        text += f' · 큰 변동 {large}건'
    return text + (f' (거래·구매 {trade:+,} 제외)' if trade else '')


def row_details(row, buff_times):
    """Tooltip with the columns the table no longer shows."""
    from qt_controller import short_exp
    rate = row['per_minute']
    time_line = f"사냥 시간 {clock(row['active'])}"
    rate_sec = row.get('rate_seconds')
    if isinstance(rate_sec, (int, float)) and rate_sec > 0 and row['active'] - rate_sec > 6:
        time_line += f" (평균 기준 {clock(rate_sec)})"
    lines = [time_line]
    if row.get('idle') or row.get('gap'):
        lines.append(f"휴식 {clock(row['idle']) if row.get('idle') else '없음'} · 인식 공백 {clock(row['gap']) if row.get('gap') else '없음'}")
    if row.get('gap'):
        observed = row['active']+row['idle']
        lines.append(f"관측률 {observed/(observed+row['gap'])*100:.0f}% · 공백 사이 증가분 {row['gap_gain']:,.0f} EXP"
                     ' (총 획득에 포함, 효율에서 제외)')
    included = not row['blocked'] or row.get('blocked_ack') or is_small_decrease_conflict(row)
    if rate is not None and included:
        lines.append(f'시간당 {short_exp(rate*60)}')
    if row['blocked'] and row.get('blocked_ack'):
        lines.append(f"확인됨 · 통계에 포함 · {row['stop_reason']}")
    elif row['blocked'] and is_small_decrease_conflict(row):
        lines.append(f"작은 감소 충돌 · 멈추기 전 구간은 통계에 포함 (±) · {row['stop_reason']}")
    elif row['blocked']:
        lines.append(f"확인 필요 · {row['stop_reason']}")
    else:
        lines.append(f"효율 변화 {change_text(row['changes'])}")
    lines.append(f"경험치 버프 {buff_times.replace(chr(10), ' / ') or '확인된 구간 없음'}")
    lines.append(meso_detail(row))
    pot = row.get('potions')
    if isinstance(pot, dict) and pot.get('items'):
        parts = [f"{it['name']} {it['used']:,}개" for it in pot['items'] if it.get('used', 0) > 0]
        if parts:
            pot_line = '포션 소모 · ' + ' · '.join(parts)
            cost = pot.get('total_cost', 0)
            if cost > 0:
                import meso as meso_mod
                pot_line += f' (물약비 -{meso_mod.format_short(cost, signed=False)})'
                if row.get('meso') is not None:
                    net = row['meso'] - cost
                    pot_line += f' · 물약비 제외 순수익 {net:+,}'
            lines.append(pot_line)
    if row.get('stalls'):
        import jev_assist
        lines.append(f"경험치가 멈춘 이유 (JEV) {jev_assist.stall_text(row['stalls'])}")
    return '\n'.join(lines)


def show_session_detail(parent, row, *, base=None, on_meso_changed=None):
    """Show a session's meso timeline chart and post-hunt large-change classifier."""
    from PySide6.QtCore import Qt, QPointF, QRectF
    from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
    from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget, QToolTip
    import meso as meso_mod
    from qt_controller import short_exp

    balance = load_session_meso(row['session_id'], base)
    theme = liquid_glass.dialog_theme(parent)
    tokens = liquid_glass.get_tokens(theme)
    dialog = QDialog(parent)
    dialog.setWindowTitle('세션 상세 · 메소 타임라인')
    dialog.setStyleSheet(liquid_glass.build_dialog_stylesheet(theme))
    dialog.resize(620, 400)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(16, 14, 16, 14)
    layout.setSpacing(10)

    when = row['started'].strftime('%Y-%m-%d %H:%M') if row.get('started') else row['session_id']
    spot = f" · {row['memo']}" if row.get('memo') else ''
    char = row.get('character_name') or '캐릭터 미확인'
    header = QLabel(f"{when} · {char} · Lv.{row.get('level') or '—'}{spot}")
    header.setObjectName('title')
    layout.addWidget(header)

    summary_label = QLabel()
    summary_label.setWordWrap(True)
    layout.addWidget(summary_label)

    class MesoTimelineChart(QWidget):
        LEFT, RIGHT, TOP, BOTTOM = 62, 16, 16, 26

        def __init__(self, bal):
            super().__init__()
            self.balance = bal
            self.setMinimumHeight(200)
            self.setMouseTracking(True)

        def points(self):
            if self.balance is None or len(self.balance.checkpoints) < 2:
                return []
            base_val = self.balance.checkpoints[0][1]
            return [(t, v - base_val, v) for t, v in self.balance.checkpoints]

        def plot(self):
            return QRectF(self.LEFT, self.TOP, self.width() - self.LEFT - self.RIGHT,
                          self.height() - self.TOP - self.BOTTOM)

        def scale(self, pts):
            ys = [d for _, d, _ in pts]
            low, high = min(0.0, min(ys) * 1.1), max(0.0, max(ys) * 1.1)
            if high - low < 1:
                high = low + 1.0
            max_t = max(pts[-1][0] - pts[0][0], 1.0)
            return pts[0][0], max_t, low, high

        def paintEvent(self, event):
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            area = self.plot()
            painter.fillRect(self.rect(), QColor(tokens['chart_bg']))
            pts = self.points()
            if not pts:
                painter.setPen(QColor(tokens['chart_axis']))
                painter.drawText(area, Qt.AlignmentFlag.AlignCenter,
                                 '이 기록에는 저장된 메소 타임라인이 없어요 (1.4.36 이후 기록부터 저장)')
                return
            t0, span, low, high = self.scale(pts)
            for step in range(5):
                val = low + (high - low) * step / 4
                y = area.bottom() - area.height() * step / 4
                painter.setPen(QPen(QColor(tokens['chart_grid']), 1))
                painter.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
                painter.setPen(QColor(tokens['chart_axis']))
                painter.drawText(QRectF(0, y - 8, self.LEFT - 6, 16),
                                 Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                                 meso_mod.format_short(val))
            if low < 0 < high:
                zero_y = area.bottom() - (0 - low) / (high - low) * area.height()
                painter.setPen(QPen(QColor(tokens['chart_zero']), 1))
                painter.drawLine(QPointF(area.left(), zero_y), QPointF(area.right(), zero_y))
            # Draw large-change markers.
            for idx, detail in enumerate(self.balance.large_change_details):
                when_active = detail.get('active')
                if isinstance(when_active, (int, float)):
                    x = area.left() + max(0.0, min(1.0, (when_active - t0) / span)) * area.width()
                    color = tokens['chart_axis'] if idx in self.balance.marked else tokens['chart_warn']
                    painter.setPen(QPen(QColor(color), 1, Qt.PenStyle.DashLine))
                    painter.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
            path = QPainterPath()
            for i, (t, delta, _) in enumerate(pts):
                x = area.left() + (t - t0) / span * area.width()
                y = area.bottom() - (delta - low) / (high - low) * area.height()
                path.moveTo(x, y) if i == 0 else path.lineTo(x, y)
            painter.setPen(QPen(QColor(tokens['chart_line_meso']), 2))
            painter.drawPath(path)
            painter.setPen(QColor(tokens['chart_axis']))
            painter.drawText(QRectF(area.left(), area.bottom() + 4, 60, 16), Qt.AlignmentFlag.AlignLeft, clock(t0))
            painter.drawText(QRectF(area.right() - 60, area.bottom() + 4, 60, 16), Qt.AlignmentFlag.AlignRight, clock(t0 + span))

        def mouseMoveEvent(self, event):
            pts = self.points()
            if not pts:
                return
            area = self.plot()
            t0, span, _, _ = self.scale(pts)
            x = event.position().x()
            nearest = min(pts, key=lambda p: abs(area.left() + (p[0] - t0) / span * area.width() - x))
            QToolTip.showText(event.globalPosition().toPoint(),
                              f"사냥 {clock(nearest[0])} · 잔액 {nearest[2]:,} ({nearest[1]:+,})", self)

    chart = MesoTimelineChart(balance)
    layout.addWidget(chart, 1)

    def refresh_header():
        exp_line = f"사냥 시간 {clock(row['active'])} · 획득 {short_exp(row['gained'])} EXP"
        if row.get('per_minute'):
            exp_line += f" (분당 {row['per_minute']:,.0f})"
        if balance is not None and balance.hunted() is not None:
            sec = balance.measured_seconds(row['active']) or row['active']
            hunted = balance.hunted()
            hourly = hunted * 3600 / sec if sec else 0
            excluded = balance.excluded_trade()
            meso_line = (f"메소 {hunted:+,} (시작 {balance.start:,} → 종료 {balance.end:,}) · "
                         f"시간당 {meso_mod.format_short(hourly)}")
            if excluded:
                meso_line += f" · 거래·구매 {excluded:+,} 제외"
        else:
            meso_line = '메소 · 시작·종료 잔액 미확인'
        summary_label.setText(exp_line + '\n' + meso_line)

    refresh_header()

    footer = QHBoxLayout()
    classify_btn = QPushButton('큰 메소 변동 분류…')
    classify_btn.setVisible(balance is not None and bool(balance.large_changes))

    def do_classify():
        nonlocal balance
        if balance is None or not balance.large_changes:
            return
        result = classify_meso_dialog(dialog, balance, title='저장된 기록의 큰 메소 변동 분류')
        if result is None:
            return
        try:
            balance = save_meso_marks(row['session_id'], result, base)
        except (OSError, ValueError) as exc:
            tracker.log_error('저장된 메소 변동 분류', exc)
            return
        chart.balance = balance
        chart.update()
        refresh_header()
        if on_meso_changed is not None:
            on_meso_changed()

    classify_btn.clicked.connect(do_classify)
    footer.addWidget(classify_btn)
    footer.addStretch()
    close_btn = QPushButton('닫기')
    close_btn.clicked.connect(dialog.accept)
    footer.addWidget(close_btn)
    layout.addLayout(footer)
    dialog.exec()


def build_dialog(controller):
    from datetime import timedelta
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import (QDialog, QVBoxLayout, QLabel, QTableWidget, QTableWidgetItem,
                                   QHeaderView, QAbstractItemView, QComboBox, QHBoxLayout,
                                   QInputDialog, QLineEdit, QMenu, QPushButton, QTabWidget, QWidget)
    from qt_controller import short_exp
    theme = liquid_glass.dialog_theme(controller)
    tokens = liquid_glass.get_tokens(theme)
    dialog = QDialog(controller.window)
    dialog.setWindowTitle('사냥 기록 비교')
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.resize(1040, 760)
    dialog.setStyleSheet(liquid_glass.build_dialog_stylesheet(theme))
    layout = QVBoxLayout(dialog); layout.setContentsMargins(16, 14, 16, 12); layout.setSpacing(10)
    all_rows = collect()
    character_names = []
    character_picker = QComboBox()
    character_picker.setAccessibleName('사냥 기록 캐릭터')
    period_picker = QComboBox()
    period_picker.setAccessibleName('사냥 기록 기간')
    for label, value in (('전체 기간', None), ('오늘', 'today'), ('최근 7일', '7d'), ('최근 30일', '30d')):
        period_picker.addItem(label, value)
    search_input = QLineEdit()
    search_input.setAccessibleName('사냥 기록 검색')
    search_input.setPlaceholderText('사냥터·레벨·캐릭터 검색…')
    search_input.setClearButtonEnabled(True)
    search_input.setMinimumWidth(180)

    def populate_picker(selected):
        """Rebuild the filter after a rename; keep the chosen character if it still exists."""
        nonlocal character_names
        character_names = sorted({row['character_name'] for row in all_rows if row['character_name']})
        character_picker.blockSignals(True)
        character_picker.clear()
        character_picker.addItem('전체 캐릭터', None)
        for name in character_names:
            character_picker.addItem(name, name)
        if any(not row['character_name'] for row in all_rows):
            character_picker.addItem('캐릭터 미확인', '')
        index = character_picker.findData(selected)
        character_picker.setCurrentIndex(index if index >= 0 else 0)
        character_picker.blockSignals(False)

    populate_picker(None)
    top = QHBoxLayout()
    title = QLabel('사냥 기록'); title.setObjectName('title'); top.addWidget(title)
    top.addStretch(1)
    top.addWidget(search_input)
    caption = QLabel('캐릭터'); caption.setObjectName('hint'); top.addWidget(caption)
    character_picker.setMinimumWidth(160); top.addWidget(character_picker)
    period_caption = QLabel('기간'); period_caption.setObjectName('hint'); top.addWidget(period_caption)
    top.addWidget(period_picker)
    layout.addLayout(top)

    cards = QHBoxLayout(); cards.setSpacing(12)
    today_card, update_today = stat_card('오늘', theme=theme)
    week_card, update_week = stat_card('이번 주 (월요일부터)', theme=theme)
    for card in (today_card, week_card): cards.addWidget(card, 1)
    for card in (today_card, week_card): card.setAccessibleName('오늘·이번 주 요약')
    layout.addLayout(cards)

    tabs = QTabWidget(); tabs.setDocumentMode(True); tabs.tabBar().setDrawBase(False)
    records_page = QWidget(); records_layout = QVBoxLayout(records_page)
    records_layout.setContentsMargins(0, 10, 0, 0); records_layout.setSpacing(8)
    chart_mode = 'exp'
    chart_bar = QHBoxLayout(); chart_bar.setSpacing(6)
    chart_exp_btn = QPushButton('경험치 (분당)'); chart_exp_btn.setObjectName('seg'); chart_exp_btn.setCheckable(True); chart_exp_btn.setChecked(True)
    chart_meso_btn = QPushButton('메소 (시간당)'); chart_meso_btn.setObjectName('seg'); chart_meso_btn.setCheckable(True)
    chart_bar.addWidget(chart_exp_btn); chart_bar.addWidget(chart_meso_btn); chart_bar.addStretch()
    records_layout.addLayout(chart_bar)
    chart_layout = QVBoxLayout(); records_layout.addLayout(chart_layout)
    headers = ['날짜', '캐릭터', 'Lv', '사냥 시간', '획득', '분당', '메소', '사냥터 메모']
    memo_column = len(headers)-1
    character_column = 1
    rate_column = 5
    editable_columns = (character_column, memo_column)
    table = QTableWidget(0, len(headers)); table.setObjectName('records')
    table.setHorizontalHeaderLabels(headers)
    table.verticalHeader().setVisible(False)
    table.setAlternatingRowColors(True); table.setShowGrid(False)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    header = table.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    header.setSectionResizeMode(memo_column, QHeaderView.ResizeMode.Stretch)
    records_layout.addWidget(table, 1)
    empty = QLabel('표시할 사냥 기록이 아직 없어요.'); empty.setObjectName('hint')
    records_layout.addWidget(empty)
    hint = QLabel('ⓘ 줄에 마우스를 올리면 사냥 시간 · 시간당 · 효율 변화 · 경험치 버프가 보여요. '
                  '캐릭터와 사냥터 메모는 두 번 눌러 고치고, 다른 칸을 두 번 누르거나 오른쪽 클릭하면 세션 상세·큰 메소 변동 분류를 열 수 있어요.')
    hint.setObjectName('hint'); hint.setWordWrap(True); records_layout.addWidget(hint)
    tabs.addTab(records_page, '기록')

    spot_sort = 'exp'
    spot_table = spot_ranking_table(theme=theme)
    spot_page = QWidget(); spot_layout = QVBoxLayout(spot_page); spot_layout.setContentsMargins(0, 10, 0, 0); spot_layout.setSpacing(6)
    spot_bar = QHBoxLayout(); spot_bar.setSpacing(6)
    spot_exp_btn = QPushButton('분당 EXP순'); spot_exp_btn.setObjectName('seg'); spot_exp_btn.setCheckable(True); spot_exp_btn.setChecked(True)
    spot_meso_btn = QPushButton('시간당 메소순'); spot_meso_btn.setObjectName('seg'); spot_meso_btn.setCheckable(True)
    spot_bar.addWidget(spot_exp_btn); spot_bar.addWidget(spot_meso_btn); spot_bar.addStretch()
    spot_layout.addLayout(spot_bar)
    spot_layout.addWidget(spot_table, 1)
    spot_hint = QLabel('띄어쓰기만 다른 사냥터 이름은 하나로 묶어요. 분당·시간당은 사냥 시간 가중 평균이고 \'최고 분당\'은 한 번의 기록 중 최고예요. '
                       '오타로 갈라진 사냥터는 여러 줄을 고른 뒤 오른쪽 클릭해 합칠 수 있어요. 메모가 없는 기록은 맨 아래 \'사냥터 미기록\'에 따로 모여요.')
    spot_hint.setObjectName('hint'); spot_hint.setWordWrap(True); spot_layout.addWidget(spot_hint)
    tabs.addTab(spot_page, '사냥터별')
    level_table = ranking_table('레벨', theme=theme); level_table.setColumnHidden(0, True)
    level_page = QWidget(); level_layout = QVBoxLayout(level_page); level_layout.setContentsMargins(0, 10, 0, 0)
    level_layout.addWidget(level_table, 1)
    tabs.addTab(level_page, '레벨별')
    layout.addWidget(tabs, 1)

    def refresh_spots():
        ranked = by_memo_detailed(rows)
        if spot_sort == 'meso':
            ranked = sorted(ranked, key=lambda item: (item[4] is None, -(item[4] or 0), -item[1]))
        fill_spot_ranking(spot_table, ranked, unknown_spot(rows))
        tabs.setTabText(1, f'사냥터별 {len(ranked)}')

    def set_chart_mode(mode):
        nonlocal chart_mode
        chart_mode = mode
        chart_exp_btn.setChecked(mode == 'exp')
        chart_meso_btn.setChecked(mode == 'meso')
        if chart_layout.count():
            chart_layout.takeAt(0).widget().deleteLater()
        chart_layout.addWidget(build_chart(rows, mode=chart_mode, theme=theme))

    def set_spot_sort(mode):
        nonlocal spot_sort
        spot_sort = mode
        spot_exp_btn.setChecked(mode == 'exp')
        spot_meso_btn.setChecked(mode == 'meso')
        refresh_spots()

    chart_exp_btn.clicked.connect(lambda: set_chart_mode('exp'))
    chart_meso_btn.clicked.connect(lambda: set_chart_mode('meso'))
    spot_exp_btn.clicked.connect(lambda: set_spot_sort('exp'))
    spot_meso_btn.clicked.connect(lambda: set_spot_sort('meso'))

    def refresh_summary():
        now = datetime.now()
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        name = character_picker.currentData()
        char_rows = [row for row in all_rows if name is None or (row['character_name'] or '') == name]
        update_today(period_summary(char_rows, today))
        update_week(period_summary(char_rows, today-timedelta(days=today.weekday())))

    def rename_characters(session_ids, name):
        try:
            save_character_names({session_id: name for session_id in session_ids})
        except OSError as exc:
            tracker.log_error('캐릭터 이름 저장', exc); return
        overrides = load_character_names()
        # Names inherited from a renamed record are stale, so rebuild every row's name and inheritance.
        for row in all_rows:
            row['character_name'] = overrides.get(row['session_id'], row['detected_character'])
            row['character_inferred'] = False
        inherit_characters(all_rows)
        # A renamed record may leave the filtered view, so rebuild both.
        populate_picker(character_picker.currentData())
        render_records()

    def rename_spots(session_ids, text):
        try:
            save_memos({session_id: text for session_id in session_ids})
            import map_name
            for session_id in session_ids:
                map_name.learn_correction(session_id, ' '.join(str(text).split())[:60])
        except OSError as exc:
            tracker.log_error('사냥터 메모 저장', exc); return
        # learn_correction may also fix other records with the same OCR reading.
        memos = load_memos()
        for row in all_rows:
            row['memo'] = memos.get(row['session_id'], '')
        table.blockSignals(True)
        for index, row in enumerate(rows):
            table.item(index, memo_column).setText(row['memo'])
        table.blockSignals(False)
        refresh_spots(); refresh_summary()

    def merge_spots(spot_names, target):
        """Give every record of the chosen spots (spacing-insensitive) the one target name."""
        target = ' '.join(str(target or '').split())
        keys = {spot_key(name) for name in spot_names if name}
        session_ids = {row['session_id'] for row in all_rows if row['memo'] and spot_key(row['memo']) in keys}
        if not target or not session_ids:
            return set()
        rename_spots(session_ids, target)
        return session_ids

    def selected_spots():
        """(name, count) of the selected spot rows, most-hunted first."""
        picked = []
        for index in sorted({index.row() for index in spot_table.selectionModel().selectedRows()}):
            name_item, count_item = spot_table.item(index, 1), spot_table.item(index, 5)
            if name_item is not None and name_item.text() and not name_item.data(Qt.ItemDataRole.UserRole+1):
                count = int(count_item.text()) if count_item is not None and count_item.text().isdigit() else 0
                picked.append((name_item.text(), count))
        return sorted(picked, key=lambda item: -item[1])

    def spot_context_menu(position):
        clicked = spot_table.indexAt(position)
        if clicked.isValid() and not spot_table.selectionModel().isRowSelected(clicked.row(), clicked.parent()):
            spot_table.selectRow(clicked.row())
        picked = selected_spots()
        if not picked:
            return
        menu = QMenu(spot_table)
        merge_action = menu.addAction('선택한 사냥터 하나로 합치기…')
        if menu.exec(spot_table.viewport().mapToGlobal(position)) is not merge_action:
            return
        names = [name for name, _ in picked]
        target = ask_name('사냥터 합치기', f'{len(names)}개 사냥터를 이 이름으로 합쳐요', names, names[0])
        if target is not None:
            merge_spots(names, target)

    spot_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    spot_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    spot_table.customContextMenuRequested.connect(spot_context_menu)
    dialog.merge_spots = merge_spots   # used by tests and scripted cleanups

    def edited(item):
        session_id = item.data(Qt.ItemDataRole.UserRole)
        if item.column() not in editable_columns or not session_id: return
        if item.column() == character_column:
            name = '' if item.text().strip() == '—' else item.text()
            # Defer: rebuilding the table inside its own itemChanged signal is unsafe.
            QTimer.singleShot(0, lambda: rename_characters({session_id}, name))
        else:
            rename_spots({session_id}, item.text())

    def selected_ids():
        indexes = {index.row() for index in table.selectionModel().selectedRows()}
        return {rows[index]['session_id'] for index in sorted(indexes) if index < len(rows)}

    def ask_name(title, label, choices, current):
        options = [current] + [choice for choice in choices if choice != current] if current else list(choices)
        text, accepted = QInputDialog.getItem(dialog, title, label, options or [''], 0, True)
        return text if accepted else None

    def reload_all_rows():
        nonlocal all_rows
        all_rows = collect()
        populate_picker(character_picker.currentData())
        render_records()

    def sync_live_meso_marks(session_id, marked):
        session = getattr(controller, 'session', None)
        if session is not None and session.session_id == session_id:
            session.meso.marked = {
                i for i in marked if isinstance(i, int) and 0 <= i < len(session.meso.large_changes)
            }
            if hasattr(controller, 'update_meso_display'):
                controller.update_meso_display(controller._monotonic())

    def classify_saved_meso(row):
        balance = load_session_meso(row['session_id'])
        if balance is None or not balance.large_changes:
            return
        result = classify_meso_dialog(dialog, balance, title='저장된 기록의 큰 메소 변동 분류')
        if result is None:
            return
        try:
            updated = save_meso_marks(row['session_id'], result)
        except (OSError, ValueError) as exc:
            tracker.log_error('저장된 메소 변동 분류', exc)
            return
        sync_live_meso_marks(row['session_id'], updated.marked)
        reload_all_rows()

    def open_detail(row):
        def on_changed():
            refreshed = load_session_meso(row['session_id'])
            if refreshed is not None:
                sync_live_meso_marks(row['session_id'], refreshed.marked)
            reload_all_rows()
        show_session_detail(dialog, row, on_meso_changed=on_changed)

    def context_menu(position):
        clicked = table.indexAt(position)
        if clicked.isValid() and not table.selectionModel().isRowSelected(clicked.row(), clicked.parent()):
            table.selectRow(clicked.row())
        session_ids = selected_ids()
        if not session_ids: return
        count = len(session_ids)
        chosen = [row for row in rows if row['session_id'] in session_ids]
        menu = QMenu(table)
        detail_action = None
        classify_action = None
        if count == 1:
            detail_action = menu.addAction('세션 상세 그래프 보기…')
            if chosen[0].get('meso_large_changes'):
                classify_action = menu.addAction(f"큰 메소 변동 분류 ({chosen[0]['meso_large_changes']}건)…")
            if hasattr(menu, 'addSeparator'):
                menu.addSeparator()
        character_action = menu.addAction(f'캐릭터 이름 바꾸기 ({count}개 기록)…')
        spot_action = menu.addAction(f'사냥터 메모 바꾸기 ({count}개 기록)…')
        reset_action = None
        if any(row['character_name'] != row['detected_character'] and not row.get('character_inferred')
               for row in chosen):
            reset_action = menu.addAction('캐릭터 이름을 자동 인식 값으로 되돌리기')
        ack_action = ack_value = None
        reviewable = [row for row in chosen if row['blocked'] and not is_small_decrease_conflict(row)]
        if reviewable:
            ack_value = any(not row.get('blocked_ack') for row in reviewable)
            ack_action = menu.addAction('확인함 · 통계에 포함' if ack_value else '통계 제외로 되돌리기')
        action = menu.exec(table.viewport().mapToGlobal(position))
        if ack_action is not None and action is ack_action:
            try:
                save_blocked_ack({row['session_id']: ack_value for row in reviewable})
            except OSError as exc:
                tracker.log_error('확인 필요 기록 저장', exc); return
            reload_all_rows()
            return
        if detail_action is not None and action is detail_action:
            open_detail(chosen[0])
        elif classify_action is not None and action is classify_action:
            classify_saved_meso(chosen[0])
        elif action is character_action:
            current = chosen[0]['character_name'] or ''
            name = ask_name('캐릭터 이름', f'{count}개 기록의 캐릭터 이름 (비우면 자동 인식 값)',
                            character_names, current)
            if name is not None: rename_characters(session_ids, name)
        elif action is spot_action:
            current = chosen[0]['memo']
            spots_known = sorted({row['memo'] for row in all_rows if row['memo']})
            text = ask_name('사냥터 메모', f'{count}개 기록의 사냥터', spots_known, current)
            if text is not None: rename_spots(session_ids, text)
        elif reset_action is not None and action is reset_action:
            rename_characters(session_ids, '')

    def double_clicked(row_index, column):
        if column not in editable_columns and 0 <= row_index < len(rows):
            open_detail(rows[row_index])

    table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    table.customContextMenuRequested.connect(context_menu)
    table.cellDoubleClicked.connect(double_clicked)

    rows = []

    def render_records():
        nonlocal rows
        rows = filter_rows(all_rows, character=character_picker.currentData(),
                           period=period_picker.currentData(), query=search_input.text())
        if chart_layout.count():
            chart_layout.takeAt(0).widget().deleteLater()
        chart_layout.addWidget(build_chart(rows, mode=chart_mode, theme=theme))
        levels = level_ranking(rows)
        fill_ranking(level_table, levels)
        tabs.setTabText(0, f'기록 {len(rows)}')
        tabs.setTabText(2, f'레벨별 {len(levels)}')
        table.blockSignals(True)
        table.clearContents()
        table.setRowCount(len(rows))
        best = max((row['per_minute'] for row in comparable(rows)), default=None)
        for index, row in enumerate(rows):
            rate = row['per_minute']
            open_block = row['blocked'] and not row.get('blocked_ack')
            rate_color = None
            if open_block and is_small_decrease_conflict(row) and rate is not None:
                warning, rate_color = f'{rate:,.0f} (±)', tokens['rate_soft_warn']
            elif open_block:
                reason = row.get('stop_reason') or ''
                warning = ('캐릭터 전환 의심' if row.get('suspect_jump') else
                           '감소 확인 필요' if '유효한 감소' in reason else '확인 필요')
                rate_color = tokens['rate_warn']
            else:
                warning = '관측 부족' if rate is None else ''
            _, buff_times = buff_cell(row['exp_buff_intervals'])
            details = row_details(row, buff_times)
            cells = [row['started'].strftime('%m/%d %H:%M') if row['started'] else row['session_id'],
                     row['character_name'] or '—', str(row['level'] or '—'), clock(row['active']),
                     short_exp(row['gained']), warning or f"{rate:,.0f}", meso_cell(row),
                     row['memo']]
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setToolTip(details)
                if column not in editable_columns:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    if column >= 4: item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                else:
                    item.setData(Qt.ItemDataRole.UserRole, row['session_id'])
                if column == character_column:
                    detected = row['detected_character']
                    if row.get('character_inferred') and row['character_name']:
                        item.setToolTip('이전 기록 EXP 연속으로 자동 추정 · 두 번 눌러 수정')
                        item.setForeground(QColor(tokens['char_inferred']))
                    elif row['character_name'] != detected:
                        item.setToolTip(f"직접 고친 이름 · 자동 인식: {detected or '없음'}")
                    else:
                        item.setToolTip('두 번 눌러 고치기' if detected else '캐릭터 미확인 · 두 번 눌러 이름 적기')
                    if not row['character_name']: item.setForeground(QColor(tokens['dialog_hint']))
                if column == memo_column:
                    item.setToolTip('두 번 눌러 사냥터 적기' if not row['memo'] else details)
                if column == rate_column and rate_color:
                    item.setForeground(QColor(rate_color))
                if column == rate_column and not warning and rate == best:
                    item.setForeground(QColor(tokens['accent_pos']))
                table.setItem(index, column, item)
        table.blockSignals(False)
        empty.setVisible(not rows)
        refresh_spots(); refresh_summary()

    table.itemChanged.connect(edited)
    character_picker.currentIndexChanged.connect(render_records)
    period_picker.currentIndexChanged.connect(render_records)
    search_input.textChanged.connect(render_records)
    session_name = controller.session.character_name or getattr(controller, 'current_character', None)
    if session_name in character_names:
        character_picker.setCurrentIndex(character_picker.findData(session_name))
    else:
        render_records()
    return dialog
