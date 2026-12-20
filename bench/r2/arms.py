"""The four arms of Bench R v2, and one call of an arm around the shipped session.

An arm is two things: the turn settings in the <ConversationRelay> TwiML, and whether
the floor holder is on. Everything else (speech-to-text, voice, hints, the receptionist,
the reply code) is taken from the shipped line unchanged.
"""
from __future__ import annotations

import os
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

from tyt.floor import Floor
from tyt.session import PATIENCE, Session

TURN_KEYS = ("turnDetection", "eotThreshold", "turnMinSilence", "speechTimeout")
SCENARIO_KEY, PREDICTION_KEY = "1", "5"      # pharmacy; any prediction but "1", which waits for a "0"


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


class PlainFloor(Floor):
    """What a plain Relay app does: every finished turn with words in it is answered.
    The session switches the floor holder on by assigning `unfinished` when the practice
    call starts; here that assignment has no effect."""

    @property
    def unfinished(self) -> Callable[[str], bool]:
        return _only_empty

    @unfinished.setter
    def unfinished(self, value) -> None:
        pass


def make_session(arm: Arm) -> Session:
    if arm.layer:
        return Session(ring_url="", adaptive_patience=True)          # as shipped
    return Session(ring_url="", adaptive_patience=False, floor=PlainFloor())


# ----------------------------------------------------------------------- TwiML
def production_attrs(host: str) -> Dict[str, str]:
    """The <ConversationRelay> attributes of the shipped line."""
    saved = {k: os.environ.get(k) for k in ("TYT_RELAY_DEFAULTS", "TYT_VOICE")}
    os.environ.pop("TYT_RELAY_DEFAULTS", None)   # v1's baseline switch must not leak in
    os.environ["TYT_VOICE"] = "scripted"         # importing the server must not build a model client
    try:
        from tyt import server
        root = ET.fromstring(server.twiml(host))
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    return dict(root.find("./Connect/ConversationRelay").attrib)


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
    session: Session = field(init=False)
    started_in_call: bool = False
    _seen: int = 0

    def __post_init__(self) -> None:
        self.session = make_session(self.arm)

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

    def _turns(self) -> None:
        """Log each caller turn the session answered (the words it acted on)."""
        tr = self.session.transcript
        for e in tr[self._seen:]:
            if "caller" in e and not str(e["caller"]).startswith("[key]"):
                self.sink({**self._state(), "turn": e["caller"]})
        self._seen = len(tr)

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
        out = self.session.tick(now)
        self._turns()
        return self._outs(out, tick=True)
