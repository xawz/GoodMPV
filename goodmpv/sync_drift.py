"""Pure, bounded Watch Together drift decisions (no player, socket or file I/O).

The server remains the authority. A caller supplies *new*, fresh observations
of its reference timeline, after validating room/file/decoder/intent state.
A descriptor match is not cryptographic proof of identical frame timing.
"""
from dataclasses import dataclass
import math

from .sync_display import describe_media, same_media

DURATION_TOLERANCE = 0.5
MAX_DURATION = 1_000_000.0
MIN_SAMPLE = 0.12
MAX_SAMPLE_GAP = 5.0
DEADBAND = 0.15
HARD_GAP = 1.1
MAX_NUDGE = 0.08
MAX_UNCERTAINTY = 0.75


def _finite(value):
    if isinstance(value, bool):
        return None
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) else None


def _byte_size(value):
    # A digest, float, rounded byte count, privacy placeholder or absent size
    # cannot prove equality of the advertised byte counts.
    if isinstance(value, str) and value.isascii() and value.isdigit() and len(value) <= 19:
        value = int(value)
    if type(value) is int and 0 < value <= 2**63 - 1:
        return value
    return None


def _identity(file):
    if not isinstance(file, dict):
        return None
    name = file.get("name")
    if not isinstance(name, str) or not name or len(name) > 512:
        return None
    # Only actual safe basenames: never compare a private/hash/URL placeholder,
    # path, or a leaf which had hidden control characters or truncation.
    media = describe_media(name)
    # The display intentionally collapses whitespace; exact raw filename
    # equality must still work for valid names containing repeated spaces.
    if ("/" in name or "\\" in name or not all(c.isprintable() for c in name)
            or not media.basename or media.basename != " ".join(name.split())):
        return None
    size = _byte_size(file.get("size"))
    duration = _finite(file.get("duration"))
    if size is None or duration is None or not 0 < duration <= MAX_DURATION:
        return None
    return name, size, duration, media


def timeline_match(a, b):
    """'exact', conservative renamed 'descriptor', or ''.

    Raw equality preserves the existing same-file check. Renamed media need
    identical positive byte counts AND close finite durations AND the same
    unambiguous normalized title/episode or movie/year with no cut conflict.
    Matching a title and duration alone is NEVER enough to drive playback.
    No content hashes are computed, and this does not alter the wire identity
    used by the existing coordinated-start protocol.
    """
    a, b = _identity(a), _identity(b)
    if a is None or b is None:
        return ""
    if a[1] != b[1] or abs(a[2] - b[2]) > DURATION_TOLERANCE:
        return ""
    if a[0] == b[0]:
        return "exact"
    return "descriptor" if same_media(a[3], b[3]) else ""


def same_timeline(a, b):
    return bool(timeline_match(a, b))


@dataclass(frozen=True)
class Correction:
    kind: str = "none"       # none | nudge | seek (seek to caller's validated target)
    factor: float = 1.0      # multiplier of the user's selected speed, not actual speed
    reason: str = ""


class DriftPolicy:
    """Suppress single noisy, stalled, stale or conflicting observations.

    A positive gap means the local player is ahead of the reference. Two
    distinct, consistent samples are needed to enter correction. Larger
    gaps require two large observations, not a single late position jump.
    The caller owns seeking, actual target bounds, readiness checks,
    cooldown/settle and user/room intent invalidation.
    """
    def __init__(self):
        self.reset()

    def reset(self):
        self._key = None
        self._stamp = None
        self._gap = 0.0
        self._sign = 0
        self._count = 0
        self._large = 0
        self._uncertainty = 0.0
        self._action = Correction()

    def _none(self, reason):
        self._action = Correction(reason=reason)
        return self._action

    def observe(self, now, key, gap, nominal, peer_rate, uncertainty=0.0, *,
                rewind=True, catch=True, ready=True):
        """Return correction for a new authoritative receipt.

        nominal excludes any existing local nudge; peer_rate is an observed
        media-seconds/wall-second pace, not a claimed playback preference.
        uncertainty is an estimate in media seconds from clock/relay jitter.
        Unknown or excessively uncertain samples fail closed.
        """
        values = [_finite(x) for x in (now, gap, nominal, peer_rate, uncertainty)]
        if not ready or key is None or any(v is None for v in values):
            self.reset()
            return self._none("unavailable")
        now, gap, nominal, peer_rate, uncertainty = values
        if (now < 0 or abs(gap) >= MAX_DURATION or not 0.25 <= nominal <= 4.0
                or not 0 < peer_rate <= 4.5 or not 0 <= uncertainty <= MAX_UNCERTAINTY):
            self.reset()
            return self._none("unavailable")

        # Do not chase a buffering reference or override a user's playback
        # rate. Allow modest measured jitter and a reference's minor nudge.
        if abs(peer_rate - nominal) > max(0.04, nominal * 0.10):
            self.reset()
            return self._none("reference pace mismatch")

        key = (key, round(nominal, 3), bool(rewind), bool(catch))
        if self._key != key:
            self.reset()
            self._key = key
        if self._stamp is not None:
            elapsed = now - self._stamp
            if elapsed < 0:
                self.reset()
                return self._none("out of order")
            if elapsed < MIN_SAMPLE:
                # Do not count a repeated observation as independent evidence
                # or issue the same corrective seek twice.
                return self._action if self._action.kind == "nudge" else Correction(reason="duplicate observation")
            if elapsed > MAX_SAMPLE_GAP:
                self.reset()
                self._key = key
        else:
            elapsed = 0.0

        tolerance = DEADBAND + uncertainty
        hard = HARD_GAP + 2.0 * uncertainty
        sign = 1 if gap > tolerance else -1 if gap < -tolerance else 0
        # Two agreeing directions, with plausible magnitude changes between
        # receipts. A discontinuity means wait for its next fresh confirmation.
        consistent = (sign != 0 and sign == self._sign and
                      abs(gap - self._gap) <= max(0.55, uncertainty + self._uncertainty
                                                   + nominal * 0.20 * elapsed))
        self._count = min(2, self._count + 1) if consistent else int(bool(sign))
        self._large = (min(2, self._large + 1) if consistent else 1) if abs(gap) >= hard else 0
        self._sign, self._gap, self._stamp = sign, gap, now
        self._uncertainty = uncertainty

        if not sign:
            return self._none("within tolerance")
        if self._count < 2:
            return self._none("awaiting confirmation")
        if self._large >= 2 and (gap < 0 or rewind):
            self._count = self._large = 0
            self._action = Correction("seek", 1.0, "persistent drift")
            return self._action
        if not catch:
            return self._none("speed correction disabled")

        # Bounded proportional nudge relative to the user's selected speed.
        # For the same media-seconds error a 0.5x player needs a larger relative
        # multiplier than a 2x player; near the deadband the rate returns to 1.
        nudge = min(MAX_NUDGE, max(0.015, (abs(gap) - tolerance * 0.5) / (4.0 * nominal)))
        reference = peer_rate / nominal
        factor = round(max(1.0 - MAX_NUDGE, min(1.0 + MAX_NUDGE, reference - sign * nudge)), 3)
        # A bounded nudge must really close the gap against the measured
        # reference velocity, not merely be closer to 1x than that velocity.
        if sign * (factor - reference) >= 0:
            return self._none("reference outside useful correction range")
        # Do not fight natural convergence when the user's chosen speed is
        # already moving toward the reference at least as fast as our target.
        if sign * (factor - 1.0) >= 0:
            return self._none("reference naturally converging")
        self._action = Correction("nudge", factor, "speed correction")
        return self._action
