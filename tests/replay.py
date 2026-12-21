"""Replay recorded ConversationRelay events (tests/fixtures) through a real Session.

The recorded clock is kept: every inbound message is handled at its recorded second and
the session is ticked every `step` seconds in between, as the server's ticker does.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from tyt.session import Session

FIXTURES = Path(__file__).parent / "fixtures"
STEP = 0.25


def events(name: str) -> List[dict]:
    return [json.loads(l) for l in (FIXTURES / name).read_text().splitlines() if l.strip()]


def inbound(name: str) -> List[dict]:
    """The messages Relay sent us. The calls were recorded when the line asked "Zero to ten: how
    badly might it go?"; that question is gone (judge review r2, W4). The caller's answer to it is
    replayed as the hash key, the new question's skip, at the second it was given: the call then
    goes on as it did when recorded, and its debrief asks the same after question."""
    out: List[dict] = []
    asked = False
    for e in events(name):
        if e.get("out") == "text" and "how badly might it go" in e.get("token", ""):
            asked = True
        if not e.get("in"):
            continue
        if asked and e["in"] == "prompt":
            if e.get("last"):
                out.append({"t": e["t"], "in": "dtmf", "digit": "#"})
                asked = False
            continue
        out.append(e)
    return out


def to_message(e: dict) -> dict:
    if e["in"] == "prompt":
        return {"type": "prompt", "voicePrompt": e.get("text") or "", "last": e.get("last")}
    if e["in"] == "interrupt":
        return {"type": "interrupt", "utteranceUntilInterrupt": e.get("utterance", "")}
    if e["in"] == "dtmf":
        return {"type": "dtmf", "digit": e.get("digit")}
    return {"type": e["in"], "callSid": "CAreplay"}


def run(evs: List[dict], until: Optional[float] = None, session: Optional[Session] = None,
        step: float = STEP) -> Tuple[Session, List[Tuple[float, dict]]]:
    """-> (session, [(second, outbound message), ...])"""
    s = session or Session(today=date(2026, 12, 20))
    out: List[Tuple[float, dict]] = []
    evs = sorted(evs, key=lambda e: e["t"])
    end = until if until is not None else (evs[-1]["t"] + step if evs else 0.0)
    now, i = (evs[0]["t"] if session and evs else 0.0), 0
    while now <= end + 1e-9 and s.stage != "over":
        while i < len(evs) and evs[i]["t"] <= now + 1e-9:
            out += [(evs[i]["t"], m) for m in s.handle(to_message(evs[i]), evs[i]["t"])]
            i += 1
        out += [(now, m) for m in s.tick(now)]
        now = round(now + step, 2)
    return s, out


def spoken(out, since: float = 0.0, before: float = 1e9) -> List[Tuple[float, str]]:
    return [(t, m["token"]) for t, m in out if m.get("type") == "text" and since <= t < before]
