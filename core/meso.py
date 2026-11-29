"""Count meso pickups from the scrolling '已獲得楓幣 (+N)' messages.

The game shows pickup messages in a column: new ones appear at the bottom, older
ones move up and fade out. We sample the column about once a second and line up
the previous frame's list with the current one; whatever comes after the overlap
is new. Values are an estimate: OCR misses and very fast pickups can skew them,
which is why the inventory total can be used to calibrate.
"""

import time

# How long we keep the last frame when a sample suddenly reads nothing
# (OCR hiccup) before assuming the messages really are gone.
_EMPTY_GRACE_S = 3.0


def _tail_match(head: list[int], prev: list[int], slack: int = 2) -> bool:
    """True if `head` matches the end of `prev` in order, allowing up to `slack`
    entries of `prev` to be skipped (lines OCR missed in the new frame)."""
    if not head or not prev or head[-1] != prev[-1]:
        return False
    i = len(prev) - 1
    skips = 0
    for value in reversed(head):
        while i >= 0 and prev[i] != value:
            i -= 1
            skips += 1
            if skips > slack:
                return False
        if i < 0:
            return False
        i -= 1
    return True


def new_entries(prev: list[int], cur: list[int]) -> list[int]:
    """Entries in `cur` (oldest→newest) that weren't in `prev`."""
    if not prev:
        return list(cur)
    for k in range(min(len(cur), len(prev)), 0, -1):
        head = cur[:k]
        # The newest line of the previous frame may have been misread: also try without it
        if _tail_match(head, prev) or _tail_match(head, prev[:-1]):
            return cur[k:]
    return list(cur)


class MesoCounter:
    def __init__(self):
        self.total = 0
        self.count = 0
        self._prev: list[int] = []
        self._prev_time = 0.0
        self._baseline = True

    def rebase(self):
        """Next sample only sets the baseline (messages already on screen aren't counted)."""
        self._baseline = True
        self._prev = []

    def feed(self, amounts: list[int], now: float | None = None) -> int:
        """Feed one sample (oldest→newest). Returns mesos newly counted."""
        now = time.time() if now is None else now
        if not amounts:
            if self._prev and now - self._prev_time < _EMPTY_GRACE_S:
                return 0  # probably an OCR miss; keep the last frame for matching
            self._prev = []
            self._baseline = False
            return 0

        if self._baseline:
            self._baseline = False
            gained = []
        else:
            gained = new_entries(self._prev, amounts)
        self._prev = list(amounts)
        self._prev_time = now
        got = sum(gained)
        self.total += got
        self.count += len(gained)
        return got
