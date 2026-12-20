"""Audio helpers for Bench R v2. Pure Python, no numpy: WAV in and out (16-bit PCM and
G.711 mu-law), loudness envelopes, speech spans, finding a known clip in a recording,
and stretching a pause.

All times are seconds. An envelope is one RMS value per FRAME_S of audio.
"""
from __future__ import annotations

import math
import random
import struct
from array import array
from typing import List, Optional, Sequence, Tuple

FRAME_S = 0.02
Span = Tuple[float, float]


# ---------------------------------------------------------------- G.711 mu-law
def _ulaw2lin(u: int) -> int:
    u = ~u & 0xFF
    t = ((u & 0x0F) << 3) + 0x84
    t <<= (u & 0x70) >> 4
    return (0x84 - t) if (u & 0x80) else (t - 0x84)


def _lin2ulaw(s: int) -> int:
    sign = 0x80 if s < 0 else 0
    s = min(-s if s < 0 else s, 32635) + 0x84
    exp, mask = 7, 0x4000
    while exp > 0 and not (s & mask):
        exp -= 1
        mask >>= 1
    return ~(sign | (exp << 4) | ((s >> (exp + 3)) & 0x0F)) & 0xFF


_ULAW = [_ulaw2lin(i) for i in range(256)]


# ------------------------------------------------------------------------ WAV
def read_wav(path: str) -> Tuple[int, List[array]]:
    """Returns (rate, channels); each channel is an array('h'). Reads 16-bit PCM
    (what Twilio recordings are) and 8-bit mu-law (what Twilio plays)."""
    with open(path, "rb") as f:
        data = f.read()
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError(f"not a WAV file: {path}")
    pos, fmt, body = 12, None, None
    while pos + 8 <= len(data):
        tag, size = data[pos:pos + 4], struct.unpack("<I", data[pos + 4:pos + 8])[0]
        chunk = data[pos + 8:pos + 8 + size]
        if tag == b"fmt ":
            fmt = struct.unpack("<HHIIHH", chunk[:16])
        elif tag == b"data":
            body = chunk
        pos += 8 + size + (size & 1)
    if fmt is None or body is None:
        raise ValueError(f"WAV without fmt or data: {path}")
    kind, nch, rate, _, _, bits = fmt
    if kind == 1 and bits == 16:
        flat = array("h")
        flat.frombytes(body[:len(body) // 2 * 2])
    elif kind == 7 and bits == 8:
        flat = array("h", (_ULAW[b] for b in body))
    else:
        raise ValueError(f"unsupported WAV format {kind}/{bits} bit: {path}")
    return rate, [flat[c::nch] for c in range(nch)]


def write_wav(path: str, rate: int, channels: Sequence[Sequence[int]]) -> None:
    """16-bit PCM, channels interleaved; short channels are padded with silence."""
    n, nch = max(len(c) for c in channels), len(channels)
    flat = array("h", bytes(2 * n * nch))
    for i, c in enumerate(channels):
        flat[i::nch] = array("h", list(c) + [0] * (n - len(c)))
    body = flat.tobytes()
    head = struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + len(body), b"WAVE", b"fmt ", 16,
                       1, nch, rate, rate * nch * 2, nch * 2, 16, b"data", len(body))
    with open(path, "wb") as f:
        f.write(head + body)


def write_mulaw(path: str, rate: int, samples: Sequence[int]) -> None:
    """Mono G.711 mu-law WAV, the format of the SEP-28k windows."""
    body = bytes(_lin2ulaw(int(s)) for s in samples)
    head = struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + len(body), b"WAVE", b"fmt ", 16,
                       7, 1, rate, rate, 1, 8, b"data", len(body))
    with open(path, "wb") as f:
        f.write(head + body + (b"\x00" if len(body) & 1 else b""))


# ------------------------------------------------------------------- envelope
def envelope(samples: Sequence[int], rate: int) -> List[float]:
    step = max(1, int(round(rate * FRAME_S)))
    out = []
    for i in range(0, len(samples) - step + 1, step):
        w = samples[i:i + step]
        out.append(math.sqrt(sum(x * x for x in w) / step))
    return out


def _pct(values: Sequence[float], q: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    return s[min(len(s) - 1, int(q * len(s)))]


def floor_level(env: Sequence[float]) -> float:
    """Loudness of the quiet parts (10th percentile)."""
    return _pct(env, 0.10)


def speech_threshold(env: Sequence[float]) -> float:
    """Above this a frame counts as sound. Well above the quiet parts, well below the
    loud ones, and never below a level that telephone line noise reaches."""
    lo, hi = floor_level(env), _pct(env, 0.95)
    return max(90.0, min(4.0 * lo + 40.0, 0.5 * hi), 0.06 * hi)


def spans(env: Sequence[float], thr: Optional[float] = None, min_s: float = 0.10,
          bridge_s: float = 0.30) -> List[Span]:
    """Stretches of sound. Gaps shorter than bridge_s are joined (they are gaps between
    syllables, not pauses); sounds shorter than min_s are dropped (clicks)."""
    thr = speech_threshold(env) if thr is None else thr
    raw, start = [], None
    for i, v in enumerate(env):
        if v >= thr and start is None:
            start = i
        elif v < thr and start is not None:
            raw.append((start, i))
            start = None
    if start is not None:
        raw.append((start, len(env)))
    joined: List[List[int]] = []
    for a, b in raw:
        if joined and (a - joined[-1][1]) * FRAME_S < bridge_s:
            joined[-1][1] = b
        else:
            joined.append([a, b])
    return [(a * FRAME_S, b * FRAME_S) for a, b in joined if (b - a) * FRAME_S >= min_s]


def block_pause(env: Sequence[float], block: Span, min_speech_s: float = 0.3) -> Optional[Span]:
    """The pause to stretch: the longest quiet stretch that lies at least 0.2 s inside
    the labelled block, with speech before it and speech after it in the clip. None if
    the clip has no such pause (the speaker never resumes inside the window)."""
    sp = spans(env)
    best = None
    for i in range(len(sp) - 1):
        gap = (sp[i][1], sp[i + 1][0])
        before = sum(e - s for s, e in sp[:i + 1])
        after = sum(e - s for s, e in sp[i + 1:])
        inside = min(gap[1], block[1]) - max(gap[0], block[0])
        if inside < 0.2 or before < min_speech_s or after < min_speech_s:
            continue
        if best is None or gap[1] - gap[0] > best[1] - best[0]:
            best = gap
    return best


# ------------------------------------------------------- find a clip by shape
def _comp(v: float) -> float:
    return math.log1p(v / 50.0)


def _pearson(x: Sequence[float], y: Sequence[float]) -> float:
    n = min(len(x), len(y))
    if n < 5:
        return 0.0
    mx, my = sum(x[:n]) / n, sum(y[:n]) / n
    sxy = sxx = syy = 0.0
    for i in range(n):
        dx, dy = x[i] - mx, y[i] - my
        sxy += dx * dy
        sxx += dx * dx
        syy += dy * dy
    return sxy / math.sqrt(sxx * syy) if sxx > 1e-9 and syy > 1e-9 else 0.0


def find_clip(rec_env: Sequence[float], clip_env: Sequence[float]) -> Tuple[float, float]:
    """Where the clip starts in the recording (seconds) and how well the loudness shapes
    agree there (-1..1). A clip cut off by the end of the recording can still be found;
    slice_scores then shows which part is missing."""
    rec, clip = [_comp(v) for v in rec_env], [_comp(v) for v in clip_env]
    m = len(clip)
    if m < 10 or len(rec) < 10:
        return 0.0, 0.0
    k = 4                                   # coarse pass on 80 ms frames, then refine
    rc = [sum(rec[i:i + k]) / k for i in range(0, len(rec) - k + 1, k)]
    cc = [sum(clip[i:i + k]) / k for i in range(0, m - k + 1, k)]
    best = (-2.0, 0)
    for lag in range(0, max(1, len(rc) - len(cc) // 2)):
        s = _pearson(rc[lag:lag + len(cc)], cc)
        if s > best[0]:
            best = (s, lag)
    fine = (-2.0, 0)
    for lag in range(max(0, best[1] * k - 2 * k), min(len(rec) - 5, best[1] * k + 2 * k) + 1):
        s = _pearson(rec[lag:lag + m], clip)
        if s > fine[0]:
            fine = (s, lag)
    return fine[1] * FRAME_S, fine[0]


def slice_scores(rec_env: Sequence[float], clip_env: Sequence[float], at_s: float,
                 clip_spans: Sequence[Span], slice_s: float = 1.0) -> List[Tuple[float, float]]:
    """(slice start in the clip, agreement) for every slice of the clip that has speech.
    A slice whose audio never reached the recording scores near zero or below."""
    off, per = int(round(at_s / FRAME_S)), int(round(slice_s / FRAME_S))
    rec, clip = [_comp(v) for v in rec_env], [_comp(v) for v in clip_env]
    out = []
    for a in range(0, len(clip), per):
        b = min(len(clip), a + per)
        t0, t1 = a * FRAME_S, b * FRAME_S
        voiced = sum(max(0.0, min(t1, e) - max(t0, s)) for s, e in clip_spans)
        if voiced < 0.2 * (t1 - t0) or b - a < per // 2:
            continue
        seg = rec[off + a:off + b] if off + a >= 0 else []
        out.append((t0, _pearson(seg, clip[a:b]) if len(seg) == b - a else 0.0))
    return out


# ------------------------------------------------------------ stretch a pause
def stretch_at(samples: Sequence[int], rate: int, at_s: float, extra_s: float, seed: int = 0) -> List[int]:
    """Insert extra_s of quiet at at_s. The filler is noise at the level of the clip's
    own quiet parts, so the edit has no digital-silence edges."""
    rng = random.Random(seed)
    level = max(8.0, floor_level(envelope(samples, rate)))
    filler = [int(rng.gauss(0.0, level)) for _ in range(int(extra_s * rate))]
    cut = int(at_s * rate)
    return list(samples[:cut]) + filler + list(samples[cut:])
