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


def _best_split(points):
    # For fixed n and total variance, maximizing the pooled t score is equivalent
    # to maximizing between-group variance. Rank all cuts with centered prefix
    # sums, then use the original arithmetic for the winner and numerical ties.
    values = [v for _, v in points]
    n = len(values)
    if n < 2*MIN_SIDE:
        return None
    cuts = range(MIN_SIDE, n-MIN_SIDE+1)
    if n >= 32:
        x = np.asarray(values, dtype=float)
        spread = float(np.ptp(x))
        if spread == 0 and float(x[0]).is_integer():
            cuts = (MIN_SIDE,)
        # The legacy zero-variance score uses 1e-9 instead of infinity.
        # For tiny steps a neighboring cut can outrank a perfect split.
        elif spread > n * 1e-9:
            k = np.arange(MIN_SIDE, n-MIN_SIDE+1)
            centered = x - x.mean()
            prefix = centered.cumsum()
            contrast = np.abs(n*prefix[k-1] - k*prefix[-1]) / np.sqrt(k*(n-k))
            # Include cuts within summation roundoff, in original tie order.
            slack = 32 * n * math.ulp(float(np.abs(x).max())) * math.sqrt(n)
            cuts = k[contrast >= contrast.max()-slack].tolist()
    best = None
    for k in cuts:
        left, right = values[:k], values[k:]
        ml, mr = sum(left)/len(left), sum(right)/len(right)
        var = (sum((v-ml)**2 for v in left)+sum((v-mr)**2 for v in right))/max(1, len(points)-2)
        error = math.sqrt(var*(1/len(left)+1/len(right))) or 1e-9
        score = abs(ml-mr)/error
        if best is None or score > best[0]:
            best = (score, k, ml, mr)
    return best


def find_changes(snapshots, limit=3):
    """Return changes as dicts: minute (first minute of the new level), before, after."""
    points = active_minutes(snapshots)
    changes = []

    def split(part):
        if len(changes) >= limit or len(part) < 2*MIN_SIDE:
            return
        best = _best_split(part)
        if best is None:
            return
        score, k, before, after = best
        if score < MIN_SCORE or abs(after-before) < MIN_CHANGE*max(before, after):
            return
        changes.append(dict(minute=part[k][0], before=before, after=after))
        split(part[:k]); split(part[k:])

    split(points)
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
