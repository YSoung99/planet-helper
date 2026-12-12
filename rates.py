"""Rates use matching EXP/time endpoints; display cadence belongs to the UI."""

from bisect import bisect_right
from operator import itemgetter
from itertools import chain, pairwise, takewhile


# Subtracting long monotonic times can perturb identical millisecond cutoffs.
# Tolerance must remain far below the ledger's 1 ms resolution.
TIME_EPS = 1e-7


def estimate(samples, anchor, now, ended=None, window=180, minimum=60, idle=0.0,
             gap_seconds=0.0, gap_gain=0, last_gap=None, *, continuous_since=None):
    """`idle` is break time between anchor and the last sample; the cumulative
    average uses observed hunting time and its corresponding EXP only.
    The recent window stays in real time and is withheld if it crosses a gap.
    """
    result = dict(cumulative=None, recent=None, duration=0.0, recent_seconds=0.0,
                  asof=None, age=0.0, status='waiting', recent_status='waiting',
                  rate_gain=0, gap_seconds=gap_seconds, gap_gain=gap_gain)
    if anchor is None or not samples:
        return result
    start, baseline = anchor
    end, current = samples[-1]
    duration = max(0.0, round(end-start-idle-gap_seconds, 3))
    age = max(0.0, (ended if ended is not None else now)-end)
    gain = max(0, current-baseline-gap_gain)
    result.update(duration=duration, asof=end, age=age, rate_gain=gain)
    if ended is None and age > 6:
        result.update(status='stale', recent_status='stale')
        return result
    if duration <= 0 or duration < minimum:
        result.update(status='warming', recent_status='warming')
        return result
    result.update(cumulative=gain*60/duration, status='ready')
    cutoff = max(start, end-window)
    span = round(end-cutoff, 3)
    result['recent_seconds'] = span
    if last_gap and last_gap[0] < end and cutoff < last_gap[1]-TIME_EPS:
        result['recent_status'] = 'gap'
        return result
    # Session tracks the last interruption. In a known continuous suffix only
    # the bracketing pair matters. Unindexed traces still need the full gap check.
    if (continuous_since is not None and continuous_since <= cutoff < end
            and start <= samples[0][0] <= cutoff):
        i = bisect_right(samples, cutoff, key=itemgetter(0))
        points = (samples[i], samples[i-1])
    else:
        points = chain(takewhile(lambda point: point[0] > start, reversed(samples)), (anchor,))
    boundary = None
    for (right, right_exp), (left, left_exp) in pairwise(points):
        if abs(right-cutoff) <= TIME_EPS:
            boundary = right_exp
            break
        if right > cutoff and left < end and round(right-left, 3) > 10:
            result['recent_status'] = 'gap'
            return result
        if abs(left-cutoff) <= TIME_EPS:
            boundary = left_exp
            break
        if left <= cutoff <= right:
            boundary = left_exp+(right_exp-left_exp)*(cutoff-left)/(right-left)
            break
    if boundary is None or span < minimum:
        result['recent_status'] = 'warming'
        return result
    result.update(recent=max(0.0, current-boundary)*60/span, recent_status='ready')
    return result
