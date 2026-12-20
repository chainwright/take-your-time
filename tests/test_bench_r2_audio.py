"""Bench R v2 audio helpers: WAV round trips, speech spans, finding a clip, stretching a pause."""
import math
import random

from bench.r2 import audio as A

RATE = 8000


def burst(seconds, seed, level=6000):
    """Speech-like sound: noise with a syllable rhythm that depends on the seed."""
    rng = random.Random(seed)
    out, n = [], int(seconds * RATE)
    f, ph = rng.uniform(2.5, 5.0), rng.uniform(0, 6.28)
    for i in range(n):
        amp = level * (0.15 + 0.85 * abs(math.sin(ph + 6.283 * f * i / RATE)) ** 2) * (0.6 + 0.4 * rng.random())
        out.append(int(rng.uniform(-1, 1) * amp))
    return out


def quiet(seconds, level=6, seed=1):
    rng = random.Random(seed)
    return [int(rng.gauss(0, level)) for _ in range(int(seconds * RATE))]


def test_mulaw_round_trip_keeps_loudness(tmp_path):
    x = burst(1.0, 3)
    p = tmp_path / "c.wav"
    A.write_mulaw(str(p), RATE, x)
    rate, ch = A.read_wav(str(p))
    assert rate == RATE and len(ch) == 1 and len(ch[0]) == len(x)
    err = max(abs(a - b) for a, b in zip(x, ch[0]))
    assert err < 0.07 * max(abs(v) for v in x) + 20      # mu-law is lossy, a few percent


def test_stereo_pcm_round_trip_keeps_channels_apart(tmp_path):
    left, right = burst(0.5, 1), quiet(0.7)
    p = tmp_path / "r.wav"
    A.write_wav(str(p), RATE, [left, right])
    rate, ch = A.read_wav(str(p))
    assert len(ch) == 2 and list(ch[0][:len(left)]) == left and list(ch[1][:len(right)]) == right
    assert len(ch[0]) == len(ch[1]) == len(right)         # the short channel is padded


def test_spans_find_speech_and_ignore_gaps_between_syllables():
    x = quiet(1.0) + burst(1.0, 2) + quiet(0.15) + burst(0.5, 4) + quiet(2.0) + burst(0.8, 5) + quiet(0.5)
    sp = A.spans(A.envelope(x, RATE))
    assert len(sp) == 2
    assert abs(sp[0][0] - 1.0) < 0.06 and abs(sp[0][1] - 2.65) < 0.06
    assert abs(sp[1][0] - 4.65) < 0.06 and abs(sp[1][1] - 5.45) < 0.06


def test_silence_on_a_phone_line_is_not_speech():
    assert A.spans(A.envelope(quiet(3.0, level=25), RATE)) == []
    assert A.spans(A.envelope([0] * RATE * 3, RATE)) == []


def test_find_clip_gives_onset_and_picks_the_right_channel():
    clip = burst(1.2, 7) + quiet(0.4) + burst(1.6, 8)
    caller = quiet(6.34) + clip + quiet(5.0)
    line = burst(2.5, 20) + quiet(4.0) + quiet(3.2) + burst(2.0, 21) + quiet(3.0)
    ce = A.envelope(clip, RATE)
    at, score = A.find_clip(A.envelope(caller, RATE), ce)
    assert abs(at - 6.34) <= 0.04 and score > 0.9
    _, other = A.find_clip(A.envelope(line, RATE), ce)
    assert other < 0.6 and other < score - 0.2


def test_slice_scores_show_which_part_of_the_clip_is_missing():
    clip = burst(4.0, 9)
    ce = A.envelope(clip, RATE)
    sp = A.spans(ce)
    whole = quiet(3.0) + clip + quiet(2.0)
    holed = quiet(3.0) + [0] * RATE + clip[RATE:] + quiet(2.0)      # first second never arrived
    ok = A.slice_scores(A.envelope(whole, RATE), ce, 3.0, sp)
    bad = A.slice_scores(A.envelope(holed, RATE), ce, 3.0, sp)
    assert [t for t, _ in ok] == [0.0, 1.0, 2.0, 3.0] and min(s for _, s in ok) > 0.9
    assert bad[0][1] < 0.4 and min(s for _, s in bad[1:]) > 0.9


def test_block_pause_needs_speech_on_both_sides():
    resumes = burst(3.0, 1) + quiet(1.4) + burst(0.6, 2) + quiet(0.9) + burst(1.2, 3) + quiet(0.9)
    gap = A.block_pause(A.envelope(resumes, RATE), (4.0, 7.0))
    assert gap is not None and abs(gap[0] - 3.0) < 0.06 and abs(gap[1] - 4.4) < 0.06   # the longest one that reaches into the block
    gap = A.block_pause(A.envelope(resumes, RATE), (4.5, 7.0))
    assert gap is not None and abs(gap[0] - 5.0) < 0.06 and abs(gap[1] - 5.9) < 0.06   # the first one is outside this block
    never = burst(3.5, 1) + quiet(4.5)                 # the speaker does not come back in the window
    assert A.block_pause(A.envelope(never, RATE), (4.0, 7.0)) is None


def test_stretch_adds_exactly_the_pause_and_no_new_sound():
    clip = burst(2.0, 1) + quiet(0.6) + burst(2.0, 2)
    longer = A.stretch_at(clip, RATE, 2.3, 6.0, seed=5)
    assert len(longer) == len(clip) + 6 * RATE
    sp = A.spans(A.envelope(longer, RATE))
    assert len(sp) == 2 and abs((sp[1][0] - sp[0][1]) - 6.6) < 0.08
    assert longer[:int(2.3 * RATE)] == clip[:int(2.3 * RATE)] and longer[-RATE:] == clip[-RATE:]
