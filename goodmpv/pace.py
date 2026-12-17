"""How fast a video really moves: positions over the last seconds against the clock."""
from collections import deque


class Pace:
    SPAN, LEAST = 10.0, 3.0        # seconds looked at / needed before there is an answer

    def __init__(self):
        self._p = deque()
        self._key = None

    def clear(self):
        self._p.clear()

    def add(self, now, pos, key=None):
        """key: whatever makes older positions useless when it changes (the file, the set speed, who it is)."""
        if key != self._key:
            self._key = key
            self._p.clear()
        if self._p:
            t, last = self._p[-1]
            if now - t > 5 or not -0.5 < pos - last < (now - t) * 4 + 1.5:      # a jump, or a long silence
                self._p.clear()
        self._p.append((now, pos))
        while now - self._p[0][0] > self.SPAN:
            self._p.popleft()

    def full(self):
        """Enough seconds to rely on it."""
        return bool(self._p) and self._p[-1][0] - self._p[0][0] >= self.SPAN - 2

    def speed(self):
        """1.0 = normal, None = not known yet."""
        if not self._p or self._p[-1][0] - self._p[0][0] < self.LEAST:
            return None
        return (self._p[-1][1] - self._p[0][1]) / (self._p[-1][0] - self._p[0][0])
