"""Pure clock arithmetic for relay-coordinated Watch Together starts.

Only differences within one participant's monotonic clock are meaningful until
a four-timestamp exchange estimates the offset between those clocks. No wall
clock, Qt, player, or socket I/O belongs here.
"""
import math

MAX_RTT = 10.0
MIN_LEAD = 0.75
MAX_LEAD = 4.0


def _number(n):
    try:
        if isinstance(n, bool):
            return None
        n = float(n)
        return n if math.isfinite(n) else None
    except (TypeError, ValueError, OverflowError):
        return None


def measure(t0, t1, t2, t3):
    """Estimate (remote clock minus initiator clock, network RTT), or None.

    t0/t3 are initiator send/receive times and t1/t2 remote receive/send
    times. The remote's preparation time (t2-t1) is deliberately removed:
    waiting for player readiness is not network delay. The offset estimate
    assumes approximately symmetric latency; its worst-case error due to
    path asymmetry is half the measured round trip.
    """
    vals = [_number(x) for x in (t0, t1, t2, t3)]
    if any(x is None for x in vals):
        return None
    t0, t1, t2, t3 = vals
    elapsed, prep = t3 - t0, t2 - t1
    if elapsed < 0 or prep < 0 or not math.isfinite(elapsed) or not math.isfinite(prep):
        return None
    rtt = elapsed - prep
    # Allow tiny negative roundoff at zero; not an inconsistent chronology.
    if rtt < -1e-6 or rtt > MAX_RTT or not math.isfinite(rtt):
        return None
    offset = (t1 - t0) / 2 + (t2 - t3) / 2
    if not math.isfinite(offset):
        return None
    return offset, max(0.0, rtt)


def lead_time(rtts):
    """Allow a relay commit to reach the slowest calibrated participant.

    Ignore malformed/outlier measurements beyond the protocol's RTT budget.
    Keep a bounded 0.75–4 second scheduling window, giving slower rooms more
    time without imposing it on responsive rooms.
    """
    worst = 0.0
    for raw in rtts:
        rtt = _number(raw)
        if rtt is not None and 0 <= rtt <= MAX_RTT:
            worst = max(worst, rtt)
    return max(MIN_LEAD, min(MAX_LEAD, worst * 0.7 + 0.35))


def project_position(position, deadline, now, speed):
    """Position to start at; a late start advances instead of losing elapsed time.

    An early timer is not permission to play early, and never rewinds the
    target. The caller must still wait until its local calibrated deadline.
    """
    p, d, n, s = (_number(x) for x in (position, deadline, now, speed))
    if p is None or p < 0:
        raise ValueError("invalid playback position")
    if d is None or n is None or s is None or s <= 0:
        raise ValueError("invalid start deadline or playback speed")
    target = p + max(0.0, n - d) * s
    if not math.isfinite(target):
        raise ValueError("invalid projected playback position")
    return target

