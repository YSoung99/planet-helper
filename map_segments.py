"""Which minimap name a measurement was on, and for how long (map segments).

Time base: hunting seconds since ``Session.started`` (the same clock as ``Session.elapsed``, which is
what ``active_elapsed`` returns today). A map change is accepted only after the same new name has been
seen on two consecutive successful checks; a failed read is not a reading and never changes anything.

Saved in the record summary JSON as ``map_segments`` (a list; absent in older records):
  {"map": name, "start": s, "end": s, "exp": gained EXP, "active": end-start, "meso": gain or absent}
"""
import math

CONFIRM_CHECKS = 2
CHECK_SECONDS = 45.0  # how often the minimap title is re-read while measuring


def _key(name):
    from record_history import spot_key  # lazy: record_history imports tracker, which imports this module
    return spot_key(name)


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


class MapSegments:
    def __init__(self):
        self.closed = []        # finished segments (dicts, in the saved format)
        self.name = None        # map of the open segment
        self._start = None      # (hunting seconds, gained EXP, meso gain or None) where it opened
        self._candidate = None  # [name, hunting seconds, gained EXP, meso, consecutive sightings]

    @property
    def current(self):
        return self.name

    def seed(self, name):
        """The map the measurement started on (from the start-of-hunt read or the user's memo)."""
        if self.name is None and name:
            self.name, self._start, self._candidate = name, (0.0, 0, 0), None
            return True
        return False

    def observe(self, name, hunted, gained, meso=None):
        """Feed one successful title read. Returns True when a new segment was just opened.

        `name` None (read failed) is ignored entirely: it neither confirms nor resets a pending change.
        """
        if not name:
            return False
        if self.name is not None and _key(name) == _key(self.name):
            self._candidate = None
            return False
        candidate = self._candidate
        if candidate is not None and _key(candidate[0]) == _key(name):
            candidate[4] += 1
        else:
            candidate = self._candidate = [name, hunted, gained, meso, 1]
        if candidate[4] < CONFIRM_CHECKS:
            return False
        self._candidate = None
        if self.name is None:
            self.name, self._start = candidate[0], (0.0, 0, 0)  # first known map: covers the whole run so far
            return True
        # No moment where a reader (the record saver thread) sees neither the old nor the new segment.
        self.closed = self.closed + [self._segment(self.name, self._start, candidate[1], candidate[2], candidate[3])]
        self.name, self._start = candidate[0], (candidate[1], candidate[2], candidate[3])
        return True

    @staticmethod
    def _segment(name, start, hunted, gained, meso):
        left, right = round(start[0], 1), round(max(hunted, start[0]), 1)
        segment = {'map': name, 'start': left, 'end': right,
                   'exp': max(0, int(gained - start[1])), 'active': round(right - left, 1)}
        if meso is not None and start[2] is not None:
            segment['meso'] = int(meso - start[2])
        return segment

    def segments(self, hunted, gained, meso=None):
        """All segments so far; the open one ends at the given moment."""
        result = [dict(segment) for segment in self.closed]
        if self.name is not None:
            result.append(self._segment(self.name, self._start, hunted, gained, meso))
        return result

    def dominant(self, hunted, gained, meso=None):
        """Map with the most hunting time (first one wins a tie), or None."""
        totals = {}
        for segment in self.segments(hunted, gained, meso):
            totals[segment['map']] = totals.get(segment['map'], 0.0) + segment['active']
        return max(totals, key=totals.get) if totals else None

    def as_summary(self, hunted, gained, meso=None):
        return self.segments(hunted, gained, meso) or None

    @classmethod
    def from_summary(cls, data):
        """Rebuild from a saved record (to continue after an update restart); the last segment reopens."""
        result = cls()
        segments = valid_segments(data)
        if not segments:
            return result
        result.closed = segments[:-1]
        last = segments[-1]
        result.name = last['map']
        # Segments tile the run, so the open one began after all earlier EXP/meso.
        before_meso = sum(item['meso'] for item in result.closed) if all('meso' in item for item in result.closed) else None
        result._start = (last['start'], sum(item['exp'] for item in result.closed), before_meso)
        return result


def valid_segments(data):
    """Saved segments that look sane, in order; [] when absent or malformed (old records)."""
    if not isinstance(data, list):
        return []
    result = []
    for item in data:
        if (not isinstance(item, dict) or not isinstance(item.get('map'), str) or not item['map'].strip()
                or not all(_number(item.get(key)) for key in ('start', 'end', 'exp', 'active'))
                or item['end'] < item['start'] or item['exp'] < 0 or item['active'] < 0):
            return []
        segment = {'map': item['map'], 'start': float(item['start']), 'end': float(item['end']),
                   'exp': int(item['exp']), 'active': float(item['active'])}
        if _number(item.get('meso')):
            segment['meso'] = int(item['meso'])
        result.append(segment)
    return result
