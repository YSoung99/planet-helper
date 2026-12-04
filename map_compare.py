"""How the current EXP/min on a map compares with the same character's past records on that map."""
import statistics

MIN_SAMPLES = 3        # records (or map segments) needed before a baseline is trusted
MIN_SECONDS = 300      # each sample needs at least this much hunting time on the map
MIN_CURRENT_SECONDS = 180  # the current stay needs this much time before its rate means anything
TONE_PERCENT = 5       # at or beyond +/- this many percent the chip turns up / down


def baseline(rows, map_label, character, exclude_session=None):
    """Median EXP/min of past records on `map_label`, or None when the sample is too small.

    Uses the ranking's own attribution (record_history.spot_samples), so blocked/unacknowledged records
    and manual memo renames are treated exactly as in the 사냥터별 tab. Only the same character's
    records count, and the running session is left out.
    """
    import record_history
    mine = [row for row in rows if row['session_id'] != exclude_session
            and (row.get('character_name') or '') == (character or '')]
    rates = [rate for _, rate, seconds in record_history.spot_samples(mine, map_label) if seconds >= MIN_SECONDS]
    if len(rates) < MIN_SAMPLES:
        return None
    return {'map': map_label, 'count': len(rates), 'median': statistics.median(rates)}


def chip(current_rate, base):
    """(text, tone, tooltip) for the comparison chip, or None to hide it."""
    if base is None or current_rate is None or base['median'] <= 0:
        return None
    percent = round((current_rate/base['median']-1)*100)
    tone = 'up' if percent >= TONE_PERCENT else 'down' if percent <= -TONE_PERCENT else ''
    text = f'이 맵 평소 대비 {percent:+d}%' if percent else '이 맵 평소 대비 ±0%'
    tip = (f"{base['map']}\n지난 기록 {base['count']}건의 분당 경험치 중앙값 {base['median']:,.0f}\n"
           f'지금 분당 경험치 {current_rate:,.0f}\n'
           '레벨 · 버프 · 파티 차이는 반영하지 않은 단순 비교예요')
    return text, tone, tip
