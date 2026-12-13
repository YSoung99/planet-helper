"""Find points inside one measurement where hunting efficiency clearly changed.

Breaks (minutes without EXP) are handled by idle detection, so they are left
out here; this looks only at minutes of active hunting and asks "what changed?"
when the per-minute EXP level shifts and stays shifted.
"""
import json
import math
from pathlib import Path

import numpy as np

import tracker

MIN_SIDE = 4          # active minutes needed on each side of a change
MIN_CHANGE = .25      # relative change in mean per-minute EXP
MIN_SCORE = 2.75      # difference / standard error (best-of-many splits, so >2 by chance)


def active_minutes(snapshots):
    """(minute index, EXP) for full hunting minutes, skipping breaks and their edges."""
    values = [s.get('one') for s in snapshots]
    return [(snapshots[i]['index'], value) for i, value in enumerate(values)
            if value and (not i or values[i-1]) and (i+1 == len(values) or values[i+1])]


def _best_split_values(values, x_arr=None, lo=0, hi=None):
    if hi is None:
        hi = len(values)
    n = hi - lo
    if n < 2 * MIN_SIDE:
        return None
    if n >= 128:
        x = np.asarray(values[lo:hi], dtype=float) if x_arr is None else x_arr[lo:hi]
        lo_v = float(x.min())
        hi_v = float(x.max())
        spread = hi_v - lo_v
        if spread == 0 and lo_v.is_integer():
            cuts = (MIN_SIDE,)
        elif spread > n * 1e-9:
            k = np.arange(MIN_SIDE, n - MIN_SIDE + 1, dtype=float)
            centered = x - x.mean()
            prefix = centered.cumsum()
            diff = n * prefix[MIN_SIDE - 1:n - MIN_SIDE] - k * prefix[-1]
            c2 = (diff * diff) / (k * (n - k))
            max_c2 = float(c2.max())
            slack = 32 * n * math.ulp(max(abs(lo_v), abs(hi_v))) * math.sqrt(n)
            thresh = max(0.0, math.sqrt(max_c2) - slack)
            cuts = (np.flatnonzero(c2 >= thresh * thresh) + MIN_SIDE).tolist()
        else:
            cuts = range(MIN_SIDE, n - MIN_SIDE + 1)
        if len(cuts) == 1:
            k0 = cuts[0]
            xl, xr = x[:k0], x[k0:]
            ml = float(xl.mean())
            mr = float(xr.mean())
            dl = xl - ml
            dr = xr - mr
            var = float(np.dot(dl, dl) + np.dot(dr, dr)) / max(1, n - 2)
            error = math.sqrt(var * (1.0 / k0 + 1.0 / (n - k0))) or 1e-9
            return (abs(ml - mr) / error, k0, ml, mr)
        sub = values[lo:hi]
    else:
        sub = values[lo:hi] if (lo != 0 or hi != len(values)) else values
        cuts = range(MIN_SIDE, n - MIN_SIDE + 1)
        lo_v = min(sub)
        hi_v = max(sub)
        spread = hi_v - lo_v
        if spread == 0 and float(sub[0]).is_integer():
            cuts = (MIN_SIDE,)
        elif spread > n * 1e-9:
            mean0 = sum(sub) / n
            prefix = [0.0]
            acc = 0.0
            for v in sub:
                acc += v - mean0
                prefix.append(acc)
            total_c = acc
            n_f = float(n)
            c2_list = []
            max_c2 = -1.0
            append_c2 = c2_list.append
            for k in cuts:
                diff = n_f * prefix[k] - k * total_c
                c2 = (diff * diff) / (k * (n - k))
                append_c2((k, c2))
                if c2 > max_c2:
                    max_c2 = c2
            slack = 32 * n * math.ulp(float(max(abs(lo_v), abs(hi_v)))) * math.sqrt(n)
            thresh = max(0.0, math.sqrt(max_c2) - slack)
            thresh2 = thresh * thresh
            cuts = [k for k, c2 in c2_list if c2 >= thresh2]
    best = None
    denom = max(1, n - 2)
    for k in cuts:
        left, right = sub[:k], sub[k:]
        lk = len(left)
        rk = len(right)
        ml, mr = sum(left) / lk, sum(right) / rk
        var = (sum((v - ml) ** 2 for v in left) + sum((v - mr) ** 2 for v in right)) / denom
        error = math.sqrt(var * (1 / lk + 1 / rk)) or 1e-9
        score = abs(ml - mr) / error
        if best is None or score > best[0]:
            best = (score, k, ml, mr)
    return best


def _best_split(points):
    return _best_split_values([v for _, v in points])


def find_changes(snapshots, limit=3):
    """Return changes as dicts: minute (first minute of the new level), before, after."""
    n_snap = len(snapshots)
    if n_snap < 2 * MIN_SIDE:
        return []
    indices = []
    values = []
    idx_append = indices.append
    val_append = values.append
    prev_ok = True
    cur_s = snapshots[0]
    cur_v = cur_s['one'] if 'one' in cur_s else None
    last = n_snap - 1
    for i in range(n_snap):
        if i < last:
            nxt_s = snapshots[i + 1]
            nxt_v = nxt_s['one'] if 'one' in nxt_s else None
        else:
            nxt_s = None
            nxt_v = True
        if cur_v and prev_ok and nxt_v:
            idx_append(cur_s['index'])
            val_append(cur_v)
        prev_ok = bool(cur_v)
        cur_s = nxt_s
        cur_v = nxt_v
    n_total = len(values)
    if n_total < 2 * MIN_SIDE:
        return []
    x_arr = np.asarray(values, dtype=float) if n_total >= 128 else None
    changes = []

    def split(lo, hi):
        if len(changes) >= limit or hi - lo < 2 * MIN_SIDE:
            return
        best = _best_split_values(values, x_arr, lo, hi)
        if best is None:
            return
        score, k, before, after = best
        if score < MIN_SCORE or abs(after - before) < MIN_CHANGE * max(before, after):
            return
        mid = lo + k
        changes.append(dict(minute=indices[mid], before=before, after=after))
        split(lo, mid)
        split(mid, hi)

    split(0, n_total)
    return sorted(changes, key=lambda c: c['minute'])


# ---- tags for detected changes: records/segment-tags.json {session_id: {minute: tag}} ----

def tag_path(base=None):
    return Path(base or tracker.BASE)/'records'/'segment-tags.json'


def load_tags(base=None):
    try:
        data = json.loads(tag_path(base).read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_tag(session_id, minute, text, base=None):
    """Store a tag; an empty text records that the question was dismissed."""
    import records_backup
    path = tag_path(base)
    with records_backup.SHARED_JSON_LOCK:
        tags = load_tags(base)
        tags.setdefault(session_id, {})[str(minute)] = ' '.join(str(text).split())[:60]
        records_backup.atomic_write_json(path, tags)
