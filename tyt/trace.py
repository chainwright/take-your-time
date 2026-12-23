"""Live turn trace: one call, turn by turn, as the line saw it.

On a phone call nobody can see the thing this line is for: how long the caller paused, how
long the line chose to wait, and why it decided the caller had finished. This page shows it
while the call happens: the caller's words as they arrive, a bar for each pause with its
length, where the line decided and the reason in plain words, and the line's reply.

Off unless TYT_TRACE_KEY is set. Then:
- /trace?k=<key>&call=latest (or a call sid) is the page and /trace/events its live stream
  (Server-Sent Events). A missing or wrong key gets a 404, as if neither existed;
- events live in this process's memory only: the last KEEP_CALLS calls, each for at most
  KEEP_S after it ended. Nothing is written to disk or to the log. The caller's number is
  shown as its last two digits;
- watching never touches the call. The watcher reads the session after each step and never
  writes to it; anything that goes wrong in it is swallowed and logged by type only, never
  with words. A viewer reads a bounded buffer at its own pace: a slow or absent one costs
  the call nothing, it only misses events.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import re
import time
from collections import OrderedDict, deque
from typing import Awaitable, Callable, Optional

from . import care
from .floor import (FIRST_NUDGE_S, HOLD_ACK, NUDGE_1, NUDGE_2, NUDGE_2_TYPING, NUDGE_REPEAT,
                    PARTIAL_FINAL_S, REASK_S, REPEAT_NUDGE_S, SECOND_NUDGE_S)
from .normalize import (FILLERS, QUESTION_STARTS, TRAILING_INCOMPLETE, collapse, date_started, is_fragment, joined, parse_date, tokens,
                        year_repeat_at_end)
from .session import (BARE_NO_S, CLOSE_S, FINISHED_S, HALFWAY_S, LEARNED_FINISHED_S, LEARNED_UNMARKED_S, UNMARKED_S,
                      _asks_again)

log = logging.getLogger("tyt.trace")

KEEP_CALLS = 3            # calls kept in memory; the oldest goes when a new one starts
KEEP_S = 3600.0           # and none longer than an hour after it ended
MAX_EVENTS = 2000         # per call; past that the oldest events go first
TEXT_MAX = 300            # characters of one piece of text
POLL_S = 0.2              # how often a viewer looks for new events
STREAM_S = 4 * 3600.0     # one page connection at most this long (the browser reconnects)

NUDGES = {NUDGE_1, NUDGE_2, NUDGE_2_TYPING, NUDGE_REPEAT}

# Parts of a call worth a heading on the page: (label, what happens there).
STAGES = {
    "disclose_offer": ("Offer: say it first",
                       "The coach offers a line to open the call with. Press one or say yes to take it; silence is a no."),
    "disclose": ("Caller says it first",
                 "The receptionist has answered and waits for the caller to say it, however it comes out."),
}


def key() -> str:
    return os.environ.get("TYT_TRACE_KEY", "")


def allowed(k: str) -> bool:
    """The page is there only for the key. Constant-time, so the key can't be guessed by timing."""
    want = key()
    return bool(want) and hmac.compare_digest((k or "").encode(), want.encode())


# ---------------------------------------------------------------- the calls in memory

class CallTrace:
    def __init__(self, sid: str, tail: str) -> None:
        self.sid, self.tail = sid, tail
        self.wall = time.time()
        self.ended_at: Optional[float] = None
        self.t0: Optional[float] = None            # the call's own clock (monotonic) that event times count from
        self.events: deque = deque(maxlen=MAX_EVENTS)
        self.seq = 0

    def add(self, ev: dict) -> None:
        self.seq += 1
        ev["seq"] = self.seq
        self.events.append(ev)

    def since(self, seq: int) -> list:
        return [e for e in self.events if e["seq"] > seq]

    def head(self) -> dict:
        return {"k": "call", "sid": self.sid, "caller": self.tail, "started": round(self.wall),
                "over": self.ended_at is not None}


CALLS: "OrderedDict[str, CallTrace]" = OrderedDict()


def prune(now: Optional[float] = None) -> None:
    now = time.time() if now is None else now
    for sid, c in list(CALLS.items()):
        if c.ended_at is not None and now - c.ended_at > KEEP_S:
            del CALLS[sid]
    while len(CALLS) > KEEP_CALLS:
        CALLS.popitem(last=False)


def find(call: str) -> Optional[CallTrace]:
    prune()
    if call == "latest":
        return next(reversed(CALLS.values()), None)
    return CALLS.get(call)


def _sse(ev: dict, sid: str) -> str:
    return f"id: {sid}:{ev.get('seq', 0)}\ndata: {json.dumps(ev)}\n\n"


async def stream(call: str, last_id: str = "", gone: Optional[Callable[[], Awaitable[bool]]] = None,
                 poll: float = POLL_S, life: float = STREAM_S):
    """Server-Sent Events for one call ("latest" follows each new call). Reads the call's buffer
    at its own pace; the call never waits for it. A specific call's stream ends with the call."""
    sid0, _, n0 = last_id.rpartition(":")
    resume = (sid0, int(n0)) if sid0 and n0.isdigit() else None
    cur: Optional[CallTrace] = None
    seq, began, beat, tock = 0, time.monotonic(), time.monotonic(), 0.0
    yield "retry: 2000\n\n"
    while time.monotonic() - began < life:
        c = find(call)
        if c is not None and c is not cur:
            cur = c
            if resume and resume[0] == c.sid:
                seq = resume[1]
            else:
                seq = 0
                yield _sse(c.head(), c.sid)
            resume = None
        elif c is None and call != "latest":
            return                                       # that call has been forgotten
        if cur is not None:
            for e in cur.since(seq):
                seq = e["seq"]
                yield _sse(e, cur.sid)
            if call != "latest" and cur.ended_at is not None:
                return
            if cur.ended_at is None and cur.t0 is not None and time.monotonic() - tock >= 1.0:
                tock = time.monotonic()                  # the page's live counter keeps the call's time
                yield f"event: clock\ndata: {json.dumps({'t': round(tock - cur.t0, 2)})}\n\n"
        if time.monotonic() - beat > 15:
            beat = time.monotonic()
            yield ": still here\n\n"
        if gone is not None and await gone():
            return
        await asyncio.sleep(poll)


# ---------------------------------------------------------------- reasons, in plain words

def _q(t: str) -> str:
    return f"\u201c{t}\u201d"


def held_why(whole: str, s) -> str:
    """Why a turn that Relay called finished is held: what about it reads unfinished."""
    toks = [t for t in tokens(whole) if t not in FILLERS]
    if not toks:
        return "only a filler sound so far"
    if s.stage == "call" and s.call is not None and s.call.stage == "dob" and date_started(whole, s.today, s.us):
        return "a date of birth has begun but isn't finished"
    last = toks[-1]
    if last in TRAILING_INCOMPLETE:
        return f"it stops on {_q(last)}, so the sentence isn't over"
    if is_fragment(last):
        return f"it stops on a sound, {_q(last)}, not a word"
    if len(toks) >= 2 and toks[-1] in ("you", "i", "we") and toks[-2] in QUESTION_STARTS:
        return "a question that stopped after its first words"
    return "it reads unfinished"


def _full_date(whole: str, s) -> bool:
    try:
        return s.stage == "call" and s.call is not None and s.call.stage == "dob" and bool(parse_date(whole, s.today, s.us))
    except Exception:
        return False


def settle_why(wait: Optional[float], whole: str, s, dob: bool = False) -> str:
    """What the line's own end-of-turn rule saw in still words (Session._settle)."""
    kind = care.signal(whole) if whole else None
    if kind == "pause":
        return "asks for a moment"
    if kind in ("stop", "help", "help?", "low", "crisis"):
        return "asks to stop or for help"
    if wait == CLOSE_S:
        return "\u201cthat's all\u201d after \u201canything else?\u201d"
    if wait == BARE_NO_S:
        return "a bare \u201cno\u201d can still go on"
    if _asks_again(whole):
        return "asks to hear the question again"
    if dob:
        return "a full date"
    if wait == HALFWAY_S:
        return "stops halfway, Claude thinks"
    if s.slower and wait in (LEARNED_FINISHED_S, LEARNED_UNMARKED_S):
        return "reads finished, but this caller has stopped halfway before"
    if wait == UNMARKED_S:
        return "reads finished, but has no full stop"
    if wait == FINISHED_S:
        return "a question, finished" if whole.rstrip().endswith("?") else "a whole sentence, closed with a full stop"
    return "reads finished"


def pending_why(whole: str, s) -> str:
    """Why a turn that is over for Relay still waits before it is answered (Session._linger)."""
    if s.stage == "call" and s.call is not None and s.call.stage == "dob" and year_repeat_at_end(whole):
        return "the year's first word came twice, and the rest of the year may follow"
    more = s._more_time(whole)
    if more:
        return settle_why(more, whole, s)
    if s._at_anything_else():
        return "a bare \u201cno\u201d after \u201canything else?\u201d can go on"
    return "Claude is being asked whether it stops halfway"


def _secs(x: float) -> str:
    return f"{x:.1f}".rstrip("0").rstrip(".") + " s"


# ---------------------------------------------------------------- the watcher

def _quiet(fn):
    """Tracing must never be able to break or slow a call: every error stays in here."""
    def run(self, *a, **kw):
        if self.off:
            return None
        try:
            return fn(self, *a, **kw)
        except Exception as e:                     # noqa: BLE001
            if not self.failed:                    # once per call, by type, never with words
                log.warning("trace: %s in %s; the call is not affected", type(e).__name__, fn.__name__)
            self.failed = True
            return None
    return run


class Watcher:
    """Reads one call's Session around each step and writes what changed to the call's trace.

    `before(now)` right before Session.handle / tick, `after(now, msg)` right after,
    `sent(message, now, ...)` for each message that goes to Relay, `end(now)` when the socket
    closes. It only reads the session (never sets anything on it), so the call runs exactly
    as it does with tracing off."""

    def __init__(self, base, outer=None, off: bool = False) -> None:
        self.s, self.outer = base, outer if outer is not None else base
        self.off, self.failed = off, False
        self.c: Optional[CallTrace] = None
        self.t0: Optional[float] = None
        self.pre: Optional[dict] = None
        self.speaker = "coach"
        self.last_sound: Optional[float] = None    # the caller's last words we know of
        self.word_at: Optional[float] = None       # the caller's last new word: when a partial last changed
        self.early_at: Optional[float] = None      # when the line last answered before Relay closed the turn
        self.state: Optional[tuple] = None

    # -------------------------------------------------------------- plumbing
    def _rel(self, x: Optional[float]) -> Optional[float]:
        return None if x is None or self.t0 is None else round(x - self.t0, 2)

    def _add(self, now: float, kind: str, **ev) -> None:
        if self.c is not None:
            self.c.add({"k": kind, "t": self._rel(now), **ev})

    def _active(self) -> bool:
        """The practice line's own floor is in charge (not The Other End's opening)."""
        return self.outer is self.s or getattr(self.outer, "stage", "") == "practice"

    def _open(self, now: float) -> None:
        digits = re.sub(r"\D", "", self.s.caller or "")
        self.c = CallTrace(self.s.call_sid, digits[-2:])
        self.c.t0 = self.t0
        CALLS.pop(self.c.sid, None)
        CALLS[self.c.sid] = self.c
        prune()
        self._add(now, "said", who="coach", text=_clip(self.s.intro()), welcome=True)

    # -------------------------------------------------------------- around each step
    @_quiet
    def before(self, now: float) -> None:
        s = self.s
        f = s.floor
        if self.t0 is None:
            self.t0 = now
        whole = " ".join(f.buffer + [f.partial]).strip() if f.partial else ""
        self.pre = {
            "n": len(f.log), "tn": len(s.transcript), "partial": f.partial, "partial_at": f.partial_at,
            "buffer": list(f.buffer), "pending": f.pending, "echoes": f.echoes, "repeats": f.repeats,
            "taken": f.taken, "hushed": s.hushed, "went_on": s._went_on_at, "collecting": f.collecting_digits,
            "quick": s._wanted_patience() == "quick", "agent_until": f.agent_speaking_until,
            "whole": whole, "settle": s._settle(whole) if whole else None, "dob": _full_date(whole, s) if whole else False,
            "stage": s.stage,
        }

    @_quiet
    def after(self, now: float, msg: Optional[dict] = None) -> None:
        p, self.pre = self.pre, None
        s = self.s
        f = s.floor
        if self.c is None:
            if not s.call_sid:
                return
            self._open(now)
        if p is None or not self._active():
            return
        kind = (msg or {}).get("type", "tick")
        if kind == "dtmf":
            d = str(msg.get("digit", ""))
            hide = p["collecting"] or p["stage"] == "bridge_number"     # a date of birth, or the real number
            self._add(now, "key", key="\u2022" if hide and d.isdigit() else d)
        if kind == "prompt" and not msg.get("last", True) and f.partial and f.partial_at == now != p["partial_at"]:
            gap, est = self._gap(now, p)
            self._add(now, "words", text=_clip(f.partial), gap=gap, est=est)
            self.last_sound = self.word_at = now
        wait = (now - p["partial_at"]) if p["partial"] else None
        decided = False
        for e in f.log[p["n"]:]:
            if "interrupted_after" in e:
                self._add(now, "note", text="The caller's voice stopped the line mid-sentence.")
            elif "caller" in e:
                decided = True
                self._decide(e, p, now, wait, kind)
        if f.echoes > p["echoes"]:
            self._add(now, "decide", verdict="ignored", reason="The line's own voice, heard back. Not an answer.")
        if f.repeats > p["repeats"]:
            self._add(now, "decide", verdict="ignored", reason="The same words reported twice. Counted once.")
        if s.hushed > p["hushed"]:
            self._add(now, "decide", verdict="went-on", wait=None,
                      reason="The caller went on over an early answer, so the line stopped talking and kept listening.")
        elif p["pending"] and not f.pending:
            if kind == "tick":
                self._add(now, "decide", verdict="answered", text=_clip(p["pending"][0]), wait=_r(now - p["partial_at"]),
                          reason=f"Nothing more came in {_secs(now - p['partial_at'])}, so the line answered.")
            elif not decided:
                self._add(now, "decide", verdict="went-on",
                          reason="The caller went on, so the answer the line was about to give was dropped.")
        if s._went_on_at != p["went_on"]:
            self._add(now, "note", text="Those words were the rest of the last answer, so the question is asked again.")
        if kind == "prompt" and msg.get("last", True) and p["taken"] and not decided and self.early_at is not None \
                and f.echoes == p["echoes"] and f.repeats == p["repeats"]:
            self._add(now, "note", text=f"Relay closed this turn {_secs(now - self.early_at)} after the line had answered.")
            self.early_at = None
        if kind in ("dtmf",) and len(s.transcript) > p["tn"] and any(x.get("caller", "").startswith("[key] ") for x in s.transcript[p["tn"]:]):
            self._add(now, "decide", verdict="answered", reason="A key press is a whole answer.")
        if kind == "dtmf" and any(x.get("caller", "").startswith("[keypad]") for x in s.transcript[p["tn"]:]):
            self._add(now, "decide", verdict="answered", reason="The date was typed and # pressed.")
        if s.stage != p["stage"]:
            if p["stage"] == "disclose_offer" and kind == "tick":
                self._add(now, "decide", verdict="answered",
                          reason="No key and no words after the offer, so the call goes through without it.")
            if s.stage in STAGES:
                label, text = STAGES[s.stage]
                self._add(now, "stage", label=label, text=text)
        self._now(now)

    def _gap(self, now: float, p: dict) -> tuple:
        """Seconds without new words before these. Before the first words of a turn it is counted
        from when the line should have stopped talking: an estimate, marked so."""
        if p["partial"]:
            return _r(now - p["partial_at"]), False
        if p["buffer"] and self.word_at is not None:
            # a held turn goes on: the pause is the caller's own, from their last new word, and
            # whatever the line said into it ("I'm still here") is inside that pause
            return _r(now - self.word_at), False
        ref, est = (self.last_sound or -1e9), False
        if p["agent_until"] > ref:
            ref, est = p["agent_until"], True
        return (_r(now - ref) if now > ref else 0.0), est

    def _decide(self, e: dict, p: dict, now: float, wait: Optional[float], kind: str) -> None:
        s = self.s
        said = e.get("caller", "")
        if e.get("aside"):
            what = care.signal(said)
            why = {"pause": "Asked for a moment: the line waits and says nothing.",
                   "low": "Words that may be about more than the call: the numbers of people who can help, and one key to carry on.",
                   "crisis": "Words that sound like a crisis: the line gives the numbers of people who can help.",
                   }.get(what, "Asked to stop or for help: the coach steps in.")
            self._add(now, "decide", verdict="aside", text=_clip(said), wait=_r(wait), reason=why)
            return
        if e.get("hollow"):
            self._add(now, "decide", verdict="sound", text=_clip(said), wait=_r(wait),
                      reason=f"{_q(said.strip())} is a sound on the way to an answer, not the answer. Still waiting.")
            return
        final = kind == "prompt" and not e.get("from_partial")
        if final:
            self._add(now, "words", text=_clip(said), final=True)
            self.last_sound = now
            if not p["partial"]:
                self.word_at = now                 # no partial came first: Relay's close is all we know
        if e.get("held"):
            whole = " ".join(s.floor.buffer).strip() or said
            why = held_why(whole, s)
            closed = f"Relay closed the turn after {_secs(wait)} of quiet, but " if final and wait is not None else ""
            why = closed + why if closed else why[0].upper() + why[1:]
            self._add(now, "decide", verdict="held", text=_clip(whole), wait=_r(wait), reason=f"{why}. Kept waiting.")
            return
        whole = (" ".join(p["buffer"] + [p["partial"]]).strip() if e.get("from_partial") else
                 " ".join(p["buffer"] + [said]).strip())
        joined = " Joined to the words held before." if p["buffer"] else ""
        if p["stage"] == "disclose":
            joined += " The first words after the offer count as saying it, however they came out."
        if s.floor.pending and not p["pending"]:
            why = pending_why(whole, s)
            self._add(now, "decide", verdict="waiting", text=_clip(whole), wait=_r(wait),
                      reason=f"{why[0].upper()}{why[1:]}. Waiting {_secs(s.floor.pending[1] - s.floor.partial_at)} in case more comes.")
            return
        if e.get("from_partial"):
            self.early_at = now
            if p["settle"] is None:
                why = f"Relay never closed the turn, so the line took the words after {_secs(PARTIAL_FINAL_S)} of quiet."
            else:
                rule = settle_why(p["settle"], p["whole"], s, p["dob"])
                why = f"{rule[0].upper()}{rule[1:]}: the line answers after {_secs(p['settle'])} of quiet, before Relay closes the turn."
            self._add(now, "decide", verdict="answered", text=_clip(whole), wait=_r(wait), reason=why + joined)
            return
        if p["quick"]:
            why = "A yes-or-no question, so Relay's short patience ends the turn"
        elif _full_date(whole, s) or p["dob"]:
            why = "A full date"
        else:
            why = "It reads finished"
        when = f" after {_secs(wait)} of quiet" if wait is not None else ""
        self._add(now, "decide", verdict="answered", text=_clip(whole), wait=_r(wait),
                  reason=f"{why}. Relay closed the turn{when}.{joined}")

    # -------------------------------------------------------------- what the line said
    @_quiet
    def sent(self, m: dict, now: float, scripted: Optional[str] = None, ms: Optional[int] = None) -> None:
        if self.c is None or not self._active():
            return
        s, f = self.s, self.s.floor
        kind = m.get("type")
        if kind == "config" and isinstance(m.get("language"), dict) and m["language"].get("voice"):
            self.speaker = "coach" if m["language"]["voice"] == s.coach_voice else "receptionist"
        elif kind == "text":
            t = str(m.get("token", ""))
            ev = {"who": self.speaker, "text": _clip(t)}
            if t in NUDGES:
                quiet = now - (f.silence_started or now)
                if self._held(now):
                    # said into a turn the line is holding: the caller's row stays open and the
                    # quiet is the caller's, counted from their last new word
                    quiet = now - self.word_at
                    ev.update(held=True, quiet=_r(quiet))
                ev.update(who="line", why=f"{_secs(round(quiet))} of quiet")
            elif t == HOLD_ACK:
                ev.update(why="The caller asked for more time.")
            elif s.transcript and s.transcript[-1].get("reask") and s.transcript[-1].get("agent") == t:
                ev.update(why=f"The caller's sound cut the question off; nothing followed for {_secs(REASK_S)}.")
            if scripted is not None:
                ev.update(reworded=t != scripted, ms=ms)
            self._add(now, "said", **ev)
        elif kind == "end":
            self._add(now, "note", text="The line ended the call.")
        self._now(now)

    def _held(self, now: float) -> bool:
        """The caller's turn is open and held: words are kept, nothing new is arriving, no asked-for wait."""
        f = self.s.floor
        return bool(f.buffer) and not f.partial and not f.pending and f.hold_until <= now and self.word_at is not None

    # -------------------------------------------------------------- the live "now"
    def _now(self, now: float) -> None:
        """What the line is waiting for right now, and when it will act: the page counts up to it."""
        s, f = self.s, self.s.floor
        if s.stage == "over":
            st = {"mode": "over"}
        elif self._held(now) and (now >= f.agent_speaking_until or (f.saying and f.saying[-1] in NUDGES)):
            # One quiet, one count: from the caller's last new word, through Relay closing the turn
            # and through the line's "I'm still here". The mark is where the next nudge really
            # fires: the floor times it from its own silence_started (Relay's close), not from here.
            # A nudge already said into this quiet keeps its mark where it was said.
            n = f.nudges_given
            at = f.first_nudge_s() if n == 0 else SECOND_NUDGE_S if n == 1 else SECOND_NUDGE_S + REPEAT_NUDGE_S * (n - 1)
            start = max(f.silence_started if f.silence_started is not None else now, f.hold_until)
            st = {"mode": "words", "held": True, "since": self._rel(self.word_at), "nudge": self._rel(start + at),
                  "rule": f"Holding {_q(_clip(' '.join(f.buffer), 80))} and waiting for the rest."}
            said = next((e["t"] for e in reversed(f.log) if e.get("agent") in NUDGES), None)
            if said is not None and said >= self.word_at:
                st["nudged"] = self._rel(said)
        elif now < f.agent_speaking_until and not f.partial:    # the caller's words win over our estimate
            st = {"mode": "line", "until": self._rel(f.agent_speaking_until)}
        elif f.partial:
            whole = " ".join(f.buffer + [f.partial]).strip()
            wait = s._settle(whole)
            st = {"mode": "words", "since": self._rel(f.partial_at)}
            if wait is not None:
                rule = settle_why(wait, whole, s, _full_date(whole, s))
                st.update(due=self._rel(f.partial_at + wait), rule=f"{rule[0].upper()}{rule[1:]}. If nothing more comes, the line answers at {_secs(wait)}.")
            elif f.unfinished(whole):
                why = held_why(whole, s)
                # No "I'm still here" mark yet: floor.py counts its 15 s from Relay's close, which has not
                # come. A mark at last word + 15 s would jump to 17 s when it does (live trace, 21.12).
                st.update(rule=f"{why[0].upper()}{why[1:]}. The line won't answer until more words come.")
            else:
                st.update(due=self._rel(f.partial_at + PARTIAL_FINAL_S),
                          rule=f"Relay decides when this turn ends. At {_secs(PARTIAL_FINAL_S)} the line takes the words itself.")
        elif f.pending:
            why = pending_why(f.pending[0], s)
            st = {"mode": "words", "since": self._rel(f.partial_at), "due": self._rel(f.pending[1]),
                  "rule": f"{why[0].upper()}{why[1:]}. If nothing more comes, the line answers at {_secs(f.pending[1] - f.partial_at)}."}
        elif s.stage == "disclose_offer" and f.hold_until <= now:
            st = {"mode": "quiet", "since": self._rel(f.agent_speaking_until),
                  "due": self._rel(getattr(s, "_disclose_until", None)),
                  "rule": "Silence is a no: if no key and no words come, the call goes through without the line."}
        else:
            start = max(f.silence_started or now, f.hold_until)
            st = {"mode": "quiet", "since": self._rel(start)}
            n = f.nudges_given
            at = f.first_nudge_s() if n == 0 else SECOND_NUDGE_S if n == 1 else SECOND_NUDGE_S + REPEAT_NUDGE_S * (n - 1)
            if f.hold_until > now:
                st.update(rule="The caller asked for more time. The line stays quiet.", nudge=self._rel(f.hold_until + at))
            elif f.buffer:
                held = " ".join(f.buffer)
                st.update(rule=f"Holding {_q(_clip(held, 80))} and waiting for the rest.", nudge=self._rel(start + at))
            else:
                st.update(rule="Listening.", nudge=self._rel(start + at))
        mark = tuple(sorted(st.items()))
        if mark != self.state:
            self.state = mark
            self._add(now, "now", **st)

    @_quiet
    def end(self, now: float) -> None:
        if self.c is None:
            return
        self._add(now, "now", mode="over")
        self.c.ended_at = time.time()
        prune()


def _r(x: Optional[float]) -> Optional[float]:
    return None if x is None else round(max(0.0, x), 2)


def _clip(t: str, n: int = TEXT_MAX) -> str:
    t = t or ""
    return t if len(t) <= n else t[: n - 1] + "\u2026"


def watch(base, outer=None) -> Watcher:
    """A watcher for one call; a do-nothing one when the trace is off (nothing is kept at all)."""
    return Watcher(base, outer, off=not key())
