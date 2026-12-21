"""The four arms of Bench R v2, and one call of an arm around the shipped session.

An arm is two things: the turn settings in the <ConversationRelay> TwiML, and whether
the floor holder is on. Everything else (speech-to-text, voice, hints, the receptionist,
the reply code) is taken from the shipped line unchanged.
"""
from __future__ import annotations

import os
import time
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterator, List, Optional

from tyt.floor import Floor
from tyt.session import PATIENCE, Session

TURN_KEYS = ("turnDetection", "eotThreshold", "turnMinSilence", "speechTimeout")
SCENARIO_KEY, PREDICTION_KEY = "1", "#"      # pharmacy; hash skips the worry question (and how sure)


@dataclass(frozen=True)
class Arm:
    key: str
    name: str
    turn: Optional[Dict[str, int]]   # None: no turnDetection. {}: on, Twilio's defaults.
    layer: bool                      # the floor holder
    what: str


ARMS: Dict[str, Arm] = {a.key: a for a in (
    Arm("A", "relay_default", None, False, "Relay without Smart Turn; answer every finished turn"),
    Arm("B", "smart_turn_default", {}, False, "Smart Turn, Twilio's defaults; answer every finished turn"),
    Arm("C", "smart_turn_max", dict(PATIENCE["long"]), False, "Smart Turn at its documented maxima; answer every finished turn"),
    Arm("D", "ours", dict(PATIENCE["long"]), True, "same settings as C, plus the floor holder"),
)}


def _only_empty(text: str) -> bool:
    return not text.strip()


def _never(text: str) -> bool:
    return False


class PlainFloor(Floor):
    """What a plain Relay app does: a turn is answered when Relay ends it, if it has words.
    Not before (no answer from a partial that has stood still), not later (no extra wait
    after Relay has ended it), and every one ("Hi." and "Sorry." are answered too).

    The session wires its own rules into the floor (it assigns `unfinished` when the
    practice call starts and `settle`, `linger`, `hollow` when it is built); here those
    assignments have no effect, so the arm stays plain whatever the session switches on.
    What is left is shared by every arm: the silence nudges, the question said again after
    a sound cut it off, and the filter for the line's own words heard back."""

    @property
    def unfinished(self) -> Callable[[str], bool]:
        return _only_empty

    @unfinished.setter
    def unfinished(self, value) -> None:
        pass

    @property
    def settle(self) -> Callable[[str], Optional[float]]:
        return lambda whole: None

    @settle.setter
    def settle(self, value) -> None:
        pass

    @property
    def linger(self) -> Callable[[str], float]:
        return lambda whole: 0.0

    @linger.setter
    def linger(self, value) -> None:
        pass

    @property
    def hollow(self) -> Callable[[str], bool]:
        return _never

    @hollow.setter
    def hollow(self, value) -> None:
        pass


def make_session(arm: Arm, hush_url: str = "") -> Session:
    """Every switch is set here, not read from the bench machine's environment.
    Arm D is the session as tyt/server.py builds it for a call (no ring: the bench call
    opens at the receptionist)."""
    if arm.layer:
        return Session(ring_url="", hush_url=hush_url, adaptive_patience=True, early_close=True, disclose_offer=False, keypad_plan=False)
    return Session(ring_url="", hush_url=hush_url, adaptive_patience=False, early_close=False, floor=PlainFloor(),
                   disclose_offer=False, keypad_plan=False)


# ----------------------------------------------------------------------- TwiML
@contextmanager
def _shipped_server() -> Iterator[object]:
    """tyt.server as the shipped line imports it, without the bench machine's switches."""
    saved = {k: os.environ.get(k) for k in ("TYT_RELAY_DEFAULTS", "TYT_VOICE")}
    os.environ.pop("TYT_RELAY_DEFAULTS", None)   # v1's baseline switch must not leak in
    os.environ["TYT_VOICE"] = "scripted"         # importing the server must not build a model client
    try:
        from tyt import server
        yield server
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def production_attrs(host: str) -> Dict[str, str]:
    """The <ConversationRelay> attributes of the shipped line."""
    with _shipped_server() as server:
        root = ET.fromstring(server.twiml(host))
    return dict(root.find("./Connect/ConversationRelay").attrib)


def shipped_tick_s() -> float:
    """How often the shipped line's ticker runs. An answer the session decides on its own
    clock (a partial that has stood still) goes out at the first tick after it is due."""
    with _shipped_server() as server:
        return float(server.TICK_S)


def hush_url(host: str) -> str:
    """The moment of silence the session plays to stop its own guarded answer (tyt/server.py
    serves it at /hush.wav). Without it a guarded answer cannot be stopped at all."""
    return f"https://{host}/r2/hush.wav"


def relay_attrs(arm: Arm, host: str) -> Dict[str, str]:
    attrs = production_attrs(host)
    attrs["url"] = f"wss://{host}/r2/relay"
    for k in ("welcomeGreeting", "welcomeGreetingInterruptible") + TURN_KEYS:
        attrs.pop(k, None)                     # the call starts at the receptionist, no menu
    if arm.turn is not None:
        attrs["turnDetection"] = "true"
        attrs.update({k: str(v) for k, v in arm.turn.items()})
    attrs["events"] = "config-updated"
    return attrs


def twiml(arm: Arm, host: str, run: str) -> str:
    resp = ET.Element("Response")
    relay = ET.SubElement(ET.SubElement(resp, "Connect"), "ConversationRelay", relay_attrs(arm, host))
    ET.SubElement(relay, "Parameter", {"name": "run", "value": run})
    return '<?xml version="1.0" encoding="UTF-8"?>' + ET.tostring(resp, encoding="unicode")


def echo_mismatch(arm: Arm, echoed: Dict[str, str]) -> List[str]:
    """Compare Relay's settings echo (the `info` message at session start) with the arm.
    Only what the arm sets is checked; Twilio's own defaults are reported, not judged."""
    want = {"turnDetection": "true" if arm.turn is not None else "false"}
    want.update({k: str(v) for k, v in (arm.turn or {}).items()})
    bad = []
    for k, v in want.items():
        got = echoed.get(k)
        same = got is not None and (str(got).lower() == v or _num(got) == _num(v) is not None)
        if not same:
            bad.append(f"{k}: wanted {v}, Relay says {got}")
    return bad


def _num(v) -> Optional[float]:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


# -------------------------------------------------------------------- one call
@dataclass
class ArmCall:
    """One call of one arm. The live server and the dry run both drive this, so what
    the dry run proves about the wiring holds for the live server too."""

    arm: Arm
    run: str = ""
    fast_forward: bool = True          # False rebuilds v1: the caller is left in the menu
    sink: Callable[[dict], None] = lambda e: None
    clock: Callable[[], float] = time.time
    hush_url: str = ""                 # the shipped line's way to stop a guarded answer
    session: Session = field(init=False)
    started_in_call: bool = False
    _seen: int = 0

    def __post_init__(self) -> None:
        self.session = make_session(self.arm, self.hush_url)

    # what goes into the log with every event
    def _state(self) -> dict:
        s = self.session
        return {"run": self.run, "arm": self.arm.key, "t": self.clock(), "stage": s.stage,
                "slot": s.call.stage if s.call else None,
                "held": sum(1 for e in s.floor.log if e.get("held") and e.get("caller"))}

    def _outs(self, out: List[dict], **extra) -> List[dict]:
        for m in out:
            m.pop("_voice", None)                 # scripted wording in every arm
            ev = {**self._state(), "out": m.get("type"), "token": m.get("token"), **extra}
            if m.get("type") == "config":
                ev["config"] = {k: m[k] for k in ("language", "session") if k in m}
            self.sink(ev)
        return out

    def _turns(self) -> bool:
        """Log each caller turn the session answered (the words it acted on).
        -> whether there was one since the last call."""
        tr = self.session.transcript
        took = False
        for e in tr[self._seen:]:
            if "caller" in e and not str(e["caller"]).startswith("[key]"):
                self.sink({**self._state(), "turn": e["caller"]})
                took = True
        self._seen = len(tr)
        return took

    def on_message(self, msg: dict, now: float) -> List[dict]:
        t0 = time.perf_counter()
        kind = msg.get("type")
        out = self.session.handle(msg, now)
        ev = {"in": kind, "text": msg.get("voicePrompt"), "last": msg.get("last")}
        if kind == "info":
            ev["info"] = msg.get("value")
        if kind == "error":
            ev["error"] = msg.get("description")
        if kind == "interrupt":
            ev["text"] = msg.get("utteranceUntilInterrupt")
        if kind == "setup" and self.fast_forward:
            # The two keys a caller presses before the receptionist picks up. The coach's
            # question between them is not sent: the bench call opens at the receptionist.
            self.session.handle({"type": "dtmf", "digit": SCENARIO_KEY}, now)
            out = self.session.handle({"type": "dtmf", "digit": PREDICTION_KEY}, now)
            self._seen = len(self.session.transcript)
        if kind == "setup":
            self.started_in_call = self.session.stage == "call"
            ev["started_in_call"] = self.started_in_call
        self.sink({**self._state(), **ev, "ms": round((time.perf_counter() - t0) * 1000, 2)})
        self._turns()
        return self._outs(out)

    def tick(self, now: float) -> List[dict]:
        """A tick says a nudge or a question again, or answers a turn the session decided on
        its own clock (a partial that stood still, a turn that had to wait). `reply` tells
        the analysis which: on main a tick can do both."""
        out = self.session.tick(now)
        took = self._turns()
        return self._outs(out, tick=True, reply=took)
