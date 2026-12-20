"""A short UK ring tone, made in code (no audio file in the repo).

Played with ConversationRelay's `play` message between the coach and the
receptionist, so the caller hears the hand-over instead of one voice
changing its mind. UK cadence: 400 Hz + 450 Hz, 0.4 s on, 0.2 s off,
0.4 s on, then a short gap before the receptionist picks up.
"""
from __future__ import annotations

import io
import math
import struct
import wave

RATE = 8000
PATTERN = [(0.4, True), (0.2, False), (0.4, True), (0.3, False)]
RING_S = sum(d for d, _ in PATTERN)   # 1.3 s: added to the floor's estimate of when we stop talking


# North American ring, for a call that comes in to a US number: 440 Hz + 480 Hz, then the
# short gap in which the phone is picked up.
US_PATTERN = [(1.6, True), (0.5, False)]


def ring_wav(us: bool = False) -> bytes:
    f1, f2 = (440, 480) if us else (400, 450)
    frames = bytearray()
    fade = int(0.01 * RATE)            # 10 ms ramps, no clicks
    for dur, on in (US_PATTERN if us else PATTERN):
        n = int(dur * RATE)
        for i in range(n):
            v = 0.0
            if on:
                env = min(1.0, i / fade, (n - 1 - i) / fade)
                v = 0.35 * env * (math.sin(2 * math.pi * f1 * i / RATE) + math.sin(2 * math.pi * f2 * i / RATE))
            frames += struct.pack("<h", int(v * 16000))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(bytes(frames))
    return buf.getvalue()


def hush_wav() -> bytes:
    """0.1 s of nothing. Playing it is how the line stops itself mid-sentence (Session._hush)."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(b"\0\0" * (RATE // 10))
    return buf.getvalue()
