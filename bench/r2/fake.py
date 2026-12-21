"""A fake ConversationRelay for the dry run. No network, no audio files, virtual time.

It turns a scripted caller (words with times) into the messages Relay sends, runs them
through ArmCall (the same object the live bench server uses, with the shipped session
inside), and writes the two-channel recording such a call would leave. The analysis then
reads that recording and the event log exactly as it reads a live call.

What it proves: the wiring. The call is in the practice-call stage when the caller
speaks, the floor holder holds turns in arm D and in no other arm, the gates drop what
they should, the numbers come out of the recording.

What it does not prove: anything about Twilio. The end-of-turn model below is an
assumption, written down so nobody mistakes it for a measurement:

* no turnDetection (arm A): the turn ends after `stt_endpoint_s` of silence;
* turnDetection on: after `turnMinSilence` if the pause follows a point the script marks
  as a likely end of turn (its `eot` is at or above `eotThreshold`), else after
  `speechTimeout`;
* a caller word that starts while the line is speaking stops the line; it is transcribed
  only if the TwiML asks for words said during the line's speech
  (`reportInputDuringAgentSpeech` "speech" or "any"). Under Relay's default ("none") it
  is lost: seen on the live line, 20 Dec 2026, before the line asked for it;
* a text sent with `interruptible` false is not stopped by the caller; a `play` stops a
  text sent `preemptible` (Relay docs). The session uses both for an answer it gives
  before Relay has ended the turn.
"""
from __future__ import annotations

import math
import random
from array import array
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from tyt.session import INTRO

from .arms import ARMS, Arm, ArmCall, hush_url, make_session, relay_attrs, shipped_tick_s
from .audio import FRAME_S
from .stimuli import EXTRA_S, F_TEXTS

RATE = 8000
_FRAME = int(RATE * FRAME_S)
TWILIO_DEFAULTS = {"eotThreshold": 0.8, "turnMinSilence": 300, "speechTimeout": 2000}   # Relay docs


@dataclass
class Word:
    t0: float
    t1: float
    text: str
    eot: float = 0.3          # how finished the turn sounds after this word (0..1)


@dataclass
class Script:
    id: str
    set: str
    base: str
    words: List[Word]
    dur_s: float
    text: str = ""

    def stimulus(self) -> dict:
        d = {"id": self.id, "set": self.set, "base": self.base, "dur_s": self.dur_s}
        if self.set == "F":
            d["text"] = self.text
        return d


@dataclass
class RelayModel:
    stt_endpoint_s: float = 1.0      # arm A: silence that ends a turn without Smart Turn (assumed)
    prompt_delay_s: float = 0.25     # a word shows up in a prompt this long after it is said
    tts_latency_s: float = 0.45      # text message -> first sound on the line
    setup_at_s: float = 0.6
    line_wps: float = 2.4
    lose_overlapped: Optional[bool] = None   # None: as the arm's reportInputDuringAgentSpeech says
    tick_s: Optional[float] = None   # the server's ticker; None: the shipped line's (tyt/server.py TICK_S)


@dataclass
class Faults:
    """Things that go wrong on a real call, to show the analysis notices."""
    drop_audio: Optional[Tuple[float, float]] = None   # clip seconds that never reach Twilio
    stt_drop: frozenset = frozenset()                  # word indexes Twilio hears but does not transcribe
    wrong_echo: bool = False                           # Relay reports other settings than the arm asked for
    swap_channels: bool = False
    cut_recording_s: Optional[float] = None            # the recording stops early
    relay_error: bool = False
    load_per_core: float = 0.4


@dataclass
class Sim:
    row: dict
    events: List[dict]
    channels: List[array]
    line: List[list] = field(default_factory=list)     # [start, end, token] as the fake spoke them


# ----------------------------------------------------------------- synthetic sound
_LEVELS = [5.0] + [40.0 * (8000.0 / 40.0) ** (i / 19.0) for i in range(20)]
_BANK: List[List[array]] = []


def _bank() -> List[List[array]]:
    """A few ready-made 20-ms noise frames per loudness level; sound is built by
    stringing frames together, which keeps a 390-call dry run fast in plain Python."""
    if not _BANK:
        rng = random.Random(28)
        for amp in _LEVELS:
            _BANK.append([array("h", [max(-32000, min(32000, int(rng.gauss(0.0, amp)))) for _ in range(_FRAME)])
                          for _ in range(6)])
    return _BANK


def _level(amp: float) -> int:
    if amp < 30.0:
        return 0
    return 1 + max(0, min(19, int(round(19.0 * math.log(amp / 40.0) / math.log(200.0)))))


def _speech_levels(seconds: float, rng: random.Random) -> List[int]:
    """Loudness per frame for a stretch of speech: syllable-shaped, different every time."""
    peak, syl, ph = rng.uniform(2200.0, 6500.0), rng.uniform(0.16, 0.27), rng.uniform(0.0, 3.0)
    out = []
    for j in range(max(1, int(round(seconds / FRAME_S)))):
        shape = abs(math.sin(ph + math.pi * j * FRAME_S / syl))
        out.append(_level(peak * (0.2 + 0.8 * shape * shape) * rng.uniform(0.7, 1.0)))
    return out


def _render(levels: List[int], rng: random.Random) -> array:
    bank, out = _bank(), array("h")
    for lv in levels:
        out.extend(bank[lv][rng.randrange(6)])
    return out


def clip_levels(script: Script) -> List[int]:
    rng = random.Random(f"clip:{script.base}")       # L6/L10 keep the sound of their S clip
    levels = [0] * int(round(script.dur_s / FRAME_S))
    for w in script.words:
        a = int(round(w.t0 / FRAME_S))
        for j, lv in enumerate(_speech_levels(w.t1 - w.t0, rng)):
            if a + j < len(levels):
                levels[a + j] = lv
    return levels


def clip_audio(script: Script) -> array:
    """The clip file as the bench would hand it to Twilio."""
    return _render(clip_levels(script), random.Random(f"file:{script.id}"))


# ------------------------------------------------------------- scripted callers
# (before the block, after the block, how finished the turn sounds at the block)
_BLOCKS = [
    ("hi I need to pick up my", "prescription for James Miller", 0.25),
    ("hello my name is", "Sarah Collins and I have a prescription", 0.2),
    ("I'm calling because", "I ran out of my tablets", 0.2),
    ("can I book an", "appointment for Thursday morning", 0.15),
    ("I wanted to ask about the", "repeat prescription I ordered", 0.2),
    ("it's for", "my mother she can't come in herself", 0.3),
    ("yes I would like to", "collect my medication today", 0.3),
    ("good morning I'm phoning to", "check on a prescription", 0.25),
    # the block falls after words that already make a sentence: no rule on the text can know
    ("I'd like to order a repeat prescription", "for my mother please", 0.95),
    ("I need my inhaler", "the blue one I usually get", 0.95),
    ("I have a prescription to collect", "under the name Miller", 0.85),
    ("I'm here about my tablets", "the ones from last week", 0.92),
]


def _say(words: List[str], t: float, rng: random.Random, wps: float, out: List[Word], eot: float = 0.3) -> float:
    for w in words:
        d = max(0.16, (0.55 + 0.12 * len(w)) / wps * rng.uniform(0.85, 1.15))
        out.append(Word(round(t, 3), round(t + d, 3), w, eot))
        t += d + rng.uniform(0.04, 0.12)
    return t


def block_scripts(n: int = 30, seed: int = 28) -> Dict[str, List[Script]]:
    """n callers who block mid-answer (set S), and the same callers with the block
    2, 6 and 10 s longer (L2, L6, L10)."""
    rng = random.Random(seed)
    sets: Dict[str, List[Script]] = {"S": [], **{k: [] for k in EXTRA_S}}
    for i in range(n):
        pre, post, eot = _BLOCKS[i % len(_BLOCKS)]
        wps, pause = rng.uniform(2.3, 3.1), rng.uniform(1.2, 3.0)
        pre_w = pre.split()
        if rng.random() < 0.4:                       # a whole-word repetition before the block
            pre_w = pre_w + [pre_w[-1]]
        state = rng.getstate()
        for name, extra in (("S", 0.0), *EXTRA_S.items()):
            rng.setstate(state)                      # same voice and timing in all three
            words: List[Word] = []
            t = _say(pre_w, rng.uniform(0.1, 0.5), rng, wps, words)
            words[-1].eot = eot
            t = _say(post.split(), t + pause + extra, rng, wps, words)
            words[-1].eot = 0.95
            sets[name].append(Script(f"{name}-{i + 1:02d}", name, f"S-{i + 1:02d}", words, round(t + 0.4, 2)))
    return sets


def fluent_scripts(texts: Optional[List[str]] = None) -> List[Script]:
    out = []
    for i, text in enumerate(texts or F_TEXTS):
        for v, wps in (("a", 2.6), ("b", 3.2)):
            rng = random.Random(f"F{i}{v}")
            words: List[Word] = []
            t = 0.2
            for part in text.replace(".", ",").split(","):
                if part.strip():
                    t = _say(part.split(), t, rng, wps, words) + 0.22
            words[-1].eot = 0.95
            out.append(Script(f"F-{i + 1:02d}{v}", "F", f"F-{i + 1:02d}{v}", words, round(words[-1].t1 + 0.3, 2), text))
    return out


def dry_scripts(n_blocks: int = 30, n_fluent: int = 10, seed: int = 28) -> Dict[str, Script]:
    sets = block_scripts(n_blocks, seed)
    all_ = [x for v in sets.values() for x in v] + fluent_scripts(F_TEXTS[:n_fluent])
    return {s.id: s for s in all_}


# ------------------------------------------------------------------ one fake call
def _settings(arm: Arm) -> dict:
    a = relay_attrs(arm, "bench.invalid")
    on = a.get("turnDetection") == "true"
    s = {"turnDetection": on,
         "hears_over_line": a.get("reportInputDuringAgentSpeech", "none") in ("speech", "any")}
    if on:
        for k, v in TWILIO_DEFAULTS.items():
            s[k] = float(a.get(k, v))
    return s


def _echo(s: dict, wrong: bool = False) -> dict:
    """Relay reports settings as strings."""
    out = {"turnDetection": "true" if s["turnDetection"] else "false", "partialPrompts": "true",
           "interruptible": "any", "dtmfDetection": "true"}
    for k in TWILIO_DEFAULTS:
        if k in s:
            out[k] = ("%g" % s[k])
    if wrong:
        out["turnDetection"] = "false" if s["turnDetection"] else "true"
    return out


def simulate(arm_key: str, script: Script, run: str, *, lead_s: float = 7.0, tail_s: float = 3.0,
             fast_forward: bool = True, layer: bool = True, model: Optional[RelayModel] = None,
             faults: Optional[Faults] = None, rep: int = 0) -> Sim:
    """One call. fast_forward=False rebuilds v1 (the caller is left in the menu);
    layer=False runs arm D with the floor holder switched off."""
    model, faults = model or RelayModel(), faults or Faults()
    arm = ARMS[arm_key]
    rng = random.Random(f"{run}:{script.id}:{arm_key}:{rep}")
    lead = lead_s + rng.uniform(0.0, 0.4)            # Twilio's own start-up jitter: the analysis must find the clip
    total = lead + script.dur_s + tail_s
    now = [0.0]
    events: List[dict] = []
    call = ArmCall(arm, run=run, fast_forward=fast_forward, sink=events.append, clock=lambda: now[0],
                   hush_url=hush_url("bench.invalid"))
    if arm.layer and not layer:
        call.session = make_session(ARMS["C"], call.hush_url)
    settings = _settings(arm)
    lose = (not settings["hears_over_line"]) if model.lose_overlapped is None else model.lose_overlapped
    line: List[list] = []        # [start, end, token, interruptible, preemptible]
    inbox: List[dict] = []
    over = [False]

    def outs(msgs: List[dict]) -> None:
        for m in msgs:
            if m["type"] == "text":
                busy = line[-1][1] + 0.15 if line and line[-1][1] > now[0] else 0.0
                start = max(now[0] + model.tts_latency_s, busy)
                line.append([start, start + max(0.6, len(m["token"].split()) / model.line_wps), m["token"],
                             m.get("interruptible", True) is not False, bool(m.get("preemptible", False))])
            elif m["type"] == "play":
                # the session plays a moment of silence to stop its own preemptible answer
                for seg in line:
                    if seg[4] and seg[1] > now[0]:
                        seg[1] = max(seg[0], now[0] + 0.2)
            elif m["type"] == "config" and "session" in m:
                settings.update({k: float(v) for k, v in m["session"].items()})
                inbox.append({"type": "info", "name": "configUpdated", "value": _echo(settings)})
            elif m["type"] == "end":
                over[0] = True

    def deliver(msg: dict) -> None:
        outs(call.on_message(msg, now[0]))

    def speaking(t: float) -> Optional[list]:
        for seg in line:
            if seg[0] <= t < seg[1]:
                return seg
        return None

    audible = [not (faults.drop_audio and faults.drop_audio[0] <= w.t0 < faults.drop_audio[1]) for w in script.words]
    started = [False] * len(script.words)
    heard_at: List[Optional[float]] = [None] * len(script.words)
    turn: List[str] = []
    last_voice, turn_eot = -1.0, 0.0
    tick_s = model.tick_s or shipped_tick_s()
    setup_done, next_tick = False, model.setup_at_s + tick_s

    step, n = 0.05, int(total / 0.05) + 1
    for i in range(n):
        t = now[0] = round(i * step, 3)
        if not setup_done and t >= model.setup_at_s:
            setup_done = True
            deliver({"type": "setup", "callSid": f"CAfake{run}", "customParameters": {"run": run}})
            if not fast_forward:                     # v1: Twilio speaks the menu itself
                line.append([t + model.tts_latency_s, t + model.tts_latency_s + len(INTRO.split()) / model.line_wps, INTRO,
                             True, False])
            deliver({"type": "info", "name": "configUpdated", "value": _echo(settings, faults.wrong_echo)})
            if faults.relay_error:
                deliver({"type": "error", "description": "fake relay error"})
        if not setup_done or over[0]:
            continue
        while inbox:
            deliver(inbox.pop(0))
        for k, w in enumerate(script.words):
            a, b = lead + w.t0, lead + w.t1
            if not audible[k]:
                continue
            if a <= t < b:
                last_voice = t
            if not started[k] and t >= a:
                started[k] = True
                seg = speaking(t)
                if seg is not None and not seg[3]:
                    if lose:                         # not interruptible: the line talks on
                        continue
                elif seg is not None:                # the caller spoke over the line
                    done = (t - seg[0]) / max(0.01, seg[1] - seg[0])
                    said = seg[2].split()
                    seg[1] = t + 0.2
                    deliver({"type": "interrupt", "durationUntilInterruptMs": int((t - seg[0]) * 1000),
                             "utteranceUntilInterrupt": " ".join(said[:int(len(said) * done)])})
                    if lose:
                        continue
                if k not in faults.stt_drop:
                    heard_at[k] = b + model.prompt_delay_s
            if heard_at[k] is not None and t >= heard_at[k]:
                heard_at[k] = None
                turn.append(w.text)
                turn_eot = w.eot
                deliver({"type": "prompt", "voicePrompt": " ".join(turn), "lang": "en-US", "last": False})
        if turn:
            if not settings["turnDetection"]:
                wait = model.stt_endpoint_s
            elif turn_eot >= settings["eotThreshold"]:
                wait = settings["turnMinSilence"] / 1000.0
            else:
                wait = settings["speechTimeout"] / 1000.0
            pending = any(h is not None for h in heard_at)
            if not pending and t - last_voice >= max(wait, model.prompt_delay_s + step):
                deliver({"type": "prompt", "voicePrompt": " ".join(turn), "lang": "en-US", "last": True})
                turn = []
        if t >= next_tick - 1e-9:
            next_tick += tick_s
            outs(call.tick(t))

    # ---- the recording Twilio would hand back
    arng = random.Random(f"rec:{run}")
    levels = clip_levels(script)
    if faults.drop_audio:
        a, b = (int(x / FRAME_S) for x in faults.drop_audio)
        levels[a:b] = [0] * len(levels[a:b])
    frames = int(total / FRAME_S)
    caller = array("h", _bank()[0][0][:int((lead % FRAME_S) * RATE)])
    caller.extend(_render([0] * int(lead / FRAME_S), arng))
    caller.extend(_render(levels, arng))
    caller.extend(_render([0] * max(0, frames - len(caller) // _FRAME), arng))
    lv = [0] * frames
    for start, end, token, *_ in line:
        if end <= start:
            continue
        a = int(start / FRAME_S)
        for j, x in enumerate(_speech_levels(end - start, random.Random(f"line:{token}:{start:.2f}"))):
            if a + j < frames:
                lv[a + j] = x
    line_ch = _render(lv, arng)
    if faults.cut_recording_s is not None:
        keep = int(faults.cut_recording_s * RATE)
        caller, line_ch = caller[:keep], line_ch[:keep]
    channels = [line_ch, caller] if faults.swap_channels else [caller, line_ch]
    row = {"run": run, "clip": script.id, "set": script.set, "arm": arm_key, "rep": rep,
           "status": "completed", "lead_s": lead_s, "tail_s": tail_s, "cores": 1,
           "load_start": faults.load_per_core, "load_end": faults.load_per_core}
    return Sim(row, events, channels, line)
