"""When the caller really made a sound, from the call's own audio.

Relay tells us a word was said some time after it was: 0.6 s later when partial prompts come,
and anywhere from 1.7 to 4 s later when a short word comes only as a finished turn (call of
20.12.2026: a five second pause was reported as eight). A line that tells people how long they
waited can't guess that, so a one-way Media Stream brings the caller's side of the audio here.
Every 20 ms becomes "sound" or "quiet" and is dropped; nothing is kept but start and end times.
"""
from __future__ import annotations

from collections import deque
from typing import List, Optional, Tuple

FRAME = 160             # 20 ms of 8 kHz mu-law
LOUD_MIN = 260.0        # mean level that counts as sound on a silent line
OVER_NOISE = 3.5        # and this many times the line's own noise on a noisy one
RUN = 4                 # 80 ms of sound: shorter is a click
JOIN_S = 0.30           # quiet inside a word, between its sounds
KEEP = 400


def _level_table() -> List[int]:
    out = []
    for b in range(256):
        u = ~b & 0xFF
        out.append((((u & 0x0F) << 3) + 0x84 << ((u >> 4) & 7)) - 0x84)
    return out


LEVEL = _level_table()


class Ear:
    def __init__(self) -> None:
        self.spans: List[List[float]] = []      # [start, end] on the server's clock
        self.frames = 0
        self.done = False                       # nobody needs it any more: the stream is closed
        self._base: Optional[float] = None      # our clock minus the stream's, at the least delay seen
        self._rest = b""
        self._recent: deque = deque(maxlen=150)  # 3 s of levels, for the noise floor
        self._run: List[float] = []

    def feed(self, ulaw: bytes, ts_ms: float, now: float) -> None:
        late = now - ts_ms / 1000.0
        self._base = late if self._base is None else min(self._base, late)
        at = ts_ms / 1000.0 - len(self._rest) / 8000.0
        data = self._rest + ulaw
        n = len(data) // FRAME
        for i in range(n):
            self._frame(data[i * FRAME:(i + 1) * FRAME], at + i * 0.02)
        self._rest = data[n * FRAME:]

    def _frame(self, f: bytes, at: float) -> None:
        self.frames += 1
        level = sum(LEVEL[b] for b in f) / FRAME
        floor = sorted(self._recent)[len(self._recent) // 5] if self._recent else 0.0
        self._recent.append(level)
        if level < max(LOUD_MIN, floor * OVER_NOISE):
            self._run = []
            return
        if self.spans and at - self.spans[-1][1] <= JOIN_S:
            self.spans[-1][1] = at + 0.02
            return
        self._run.append(at)
        if len(self._run) >= RUN:
            self.spans.append([self._run[0], at + 0.02])
            self._run = []
            del self.spans[:-KEEP]

    # ------------------------------------------------------------ questions, on the server's clock
    def between(self, start: float, end: float) -> List[Tuple[float, float]]:
        """Sounds that began between the two moments."""
        b = self._base or 0.0
        return [(s + b, e + b) for s, e in self.spans if start <= s + b <= end]

    def spoke(self, began: float, told: float) -> Optional[float]:
        """Start of the utterance Relay told us about at `told`, in a silence that began at `began`.
        A cough earlier on is not it: words less than 0.7 s apart are one utterance, take the last."""
        got: Optional[float] = None
        prev = None
        for s, e in self.between(began, told - 0.2):
            if got is None or s - prev > 0.7:
                got = s
            prev = e
        return got

    def longest_gap(self, start: float, end: float) -> Optional[float]:
        """The longest quiet between two sounds. None until there are two."""
        sp = self.between(start, end)
        return max((b[0] - a[1] for a, b in zip(sp, sp[1:])), default=None)
