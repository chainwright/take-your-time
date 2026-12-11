"""One phone call over Twilio ConversationRelay, without the network.

`Session.handle(message, now)` takes a Relay WebSocket message (dict) and
returns the messages to send back. `Session.tick(now)` handles silence. The
FastAPI server only pumps these; tests drive them directly with a fake clock.

Call shape:
  menu (pick a call) -> keypad choice for ID -> prediction 0-10
  -> the practice call (floor holder + receptionist) -> debrief -> end
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import date
from typing import List, Optional

from .floor import Action, Floor
from .normalize import collapse, looks_unfinished, tokens, UNITS, TENS
from .receptionist import SCENARIOS, Call, check_wording

INTRO = ("Hi, this is Take Your Time, a practice line. Nobody here will rush you, "
         "and I won't finish your words. Press star any time to stop. "
         "Which call do you want to practise? Press one for a pharmacy, "
         "two for a doctor's appointment, or three for a bank.")
ASK_KEYPAD = ("Good. When they ask for your date of birth, do you want to say it, "
              "or type it on the keypad? Press one to say it, two to type it.")
ASK_PREDICT = ("Before we start: from zero to ten, how likely is it this call goes badly? "
               "Say a number or press it.")
RINGING = "Thanks. Putting you through now."
OFFER_LEVEL = ("Thanks for telling me. If you like, we can do the same call again with a busier receptionist: "
               "a bit brisker, never rude, and I'll still wait as long as you need. Press one to try it, or star to stop.")
BUSY_GREETING = {"pharmacy": "Riverside Pharmacy, yep, what do you need?",
                 "doctor": "Park Lane Surgery, morning, it's busy, how can I help?",
                 "bank": "North Bank, go ahead."}
MENU = {"1": "pharmacy", "2": "doctor", "3": "bank"}
MENU_WORDS = {"pharmacy": "pharmacy", "chemist": "pharmacy", "prescription": "pharmacy",
              "doctor": "doctor", "gp": "doctor", "appointment": "doctor",
              "bank": "bank", "card": "bank"}


def text(t: str) -> dict:
    bad = check_wording(t)
    if bad:
        raise ValueError(f"banned wording {bad} in: {t}")
    return {"type": "text", "token": t, "last": True}


@dataclass
class Session:
    today: date = field(default_factory=date.today)
    stage: str = "menu"          # menu, keypad, predict, call, debrief, over
    call: Optional[Call] = None
    floor: Floor = field(default_factory=lambda: Floor(unfinished=_only_empty))
    prediction: Optional[int] = None
    call_sid: str = ""
    caller: str = ""
    transcript: List[dict] = field(default_factory=list)
    scenario_key: Optional[str] = None
    manner: str = "warm"
    level: int = 1
    levels_done: int = 0

    # Relay messages ----------------------------------------------------
    def handle(self, msg: dict, now: float) -> List[dict]:
        kind = msg.get("type")
        if kind == "setup":
            self.call_sid = msg.get("callSid", "")
            self.caller = msg.get("from", "")
            self.floor.agent_said(INTRO, now)
            return []          # INTRO goes out as welcomeGreeting in TwiML
        if kind == "prompt":
            acts = self.floor.on_prompt(msg.get("voicePrompt", ""), msg.get("last", True), now)
            return self._run(acts, now)
        if kind == "interrupt":
            return self._run(self.floor.on_interrupt(msg.get("utteranceUntilInterrupt", ""), now), now)
        if kind == "dtmf":
            digit = str(msg.get("digit", ""))
            if self.stage in ("menu", "keypad", "predict", "offer_level") and digit not in ("*",):
                return self._run([Action("reply", f"[key] {digit}")], now)
            return self._run(self.floor.on_dtmf(digit, now), now)
        if kind == "error":
            self.transcript.append({"t": now, "error": msg.get("description")})
        return []

    def tick(self, now: float) -> List[dict]:
        if self.stage == "over":
            return []
        return self._run(self.floor.tick(now), now)

    # internals ---------------------------------------------------------
    def _say(self, t: str, now: float) -> List[dict]:
        self.floor.agent_said(t, now)
        self.transcript.append({"t": now, "agent": t})
        return [text(t)]

    def _run(self, acts: List[Action], now: float) -> List[dict]:
        out: List[dict] = []
        for a in acts:
            if a.kind == "say":
                self.transcript.append({"t": now, "agent": a.text, "nudge": True})
                out.append(text(a.text))
            elif a.kind == "end":
                out += self._finish(now, early=True)
            elif a.kind == "reply":
                self.transcript.append({"t": now, "caller": a.text})
                out += self._turn(a.text, now)
        return out

    def _turn(self, said: str, now: float) -> List[dict]:
        if self.stage == "menu":
            key = _menu_choice(said)
            if not key:
                return self._say("Press one for a pharmacy, two for a doctor's appointment, or three for a bank.", now)
            self.scenario_key = key
            self.stage = "keypad"
            return self._say(ASK_KEYPAD, now)
        if self.stage == "keypad":
            typed = said.endswith(" 2") or "type" in said.lower() or "keypad" in said.lower()
            self.floor.keypad_id = typed
            self.stage = "predict"
            return self._say(ASK_PREDICT, now)
        if self.stage == "predict":
            self.prediction = _number(said)
            self.stage = "call"
            self.floor.unfinished = looks_unfinished   # blocks matter from here on
            self.call = Call(SCENARIOS[self.scenario_key], today=self.today,
                             keypad_id=self.floor.keypad_id)
            return self._say(RINGING + " " + self.call.opening(), now)
        if self.stage == "call":
            reply = self.call.hear(said)
            self.floor.collecting_digits = self.call.keypad_id and self.call.stage == "dob"
            out = self._say(reply, now)
            keep = re.search(r"the \d+(st|nd|rd|th) of [A-Z][a-z]+, \d{4}", reply)
            out[0]["_voice"] = {"line": reply, "must_keep": keep.group(0) if keep else None,
                                "caller": said, "place": self.call.scenario.place,
                                "manner": self.manner}
            if self.call.stage == "over":
                return out + self._debrief(now)
            return out
        if self.stage == "debrief":
            self.transcript.append({"t": now, "felt": said})
            self.levels_done = self.level
            if self.level == 1:
                # Harder levels only with consent, one step at a time, never rude (research R§8 idea 3)
                self.stage = "offer_level"
                self.floor.unfinished = _only_empty
                return self._say(OFFER_LEVEL, now)
            return self._finish(now)
        if self.stage == "offer_level":
            if _yes(said):
                return self._level_up(now)
            return self._finish(now)
        return []

    def _level_up(self, now: float) -> List[dict]:
        self.level, self.manner = 2, "busy"
        self.stage = "call"
        self.floor.unfinished = looks_unfinished
        self.call = Call(SCENARIOS[self.scenario_key], today=self.today, keypad_id=self.floor.keypad_id)
        out: List[dict] = []
        voice = os.environ.get("TYT_BUSY_VOICE")
        if voice:   # mid-call voice change through ConversationRelay's config message
            out.append({"type": "config", "language": {"voice": voice}})
        line = "Okay. Same call, busier receptionist. Putting you through. " + BUSY_GREETING.get(self.scenario_key, self.call.opening())
        out += self._say(line, now)
        return out

    def _debrief(self, now: float) -> List[dict]:
        self.stage = "debrief"
        msg = f"That's the end of the practice call. You did it: {self.call.scenario.task}."
        if self.prediction is not None:
            msg += (f" Before the call you said {self.prediction} out of ten that it would go badly."
                    " How did it actually go?")
        else:
            msg += " How did it actually go?"
        return self._say(msg, now)

    def _finish(self, now: float, early: bool = False) -> List[dict]:
        self.stage = "over"
        bye = ("Okay, stopping here. You can call back any time." if early else
               "Thanks for telling me. When you're ready, try the real call. Bye for now.")
        out = self._say(bye, now)
        out.append({"type": "end", "handoffData": json.dumps(self.summary())})
        return out

    def summary(self) -> dict:
        c = self.call
        return {
            "scenario": self.scenario_key,
            "completed": bool(c and c.stage == "over"),
            "prediction": self.prediction,
            "keypad_id": self.floor.keypad_id,
            "readback_corrections": c.readbacks if c else 0,
            "held_turns": sum(1 for e in self.floor.log if e.get("held")),
            "levels_done": self.levels_done,
        }


def _yes(said: str) -> bool:
    if said.startswith("[key] 1"):
        return True
    t = tokens(collapse(said))
    return bool(t) and t[0] in {"yes", "yeah", "yep", "sure", "ok", "okay", "one", "1"}


def _only_empty(t: str) -> bool:
    return not t.strip()


def _menu_choice(said: str) -> Optional[str]:
    m = re.match(r"\[key\] (\d)", said)
    if m:
        return MENU.get(m.group(1))
    for t in tokens(collapse(said)):
        if t in MENU_WORDS:
            return MENU_WORDS[t]
        if t in ("one", "1"):
            return "pharmacy"
        if t in ("two", "2"):
            return "doctor"
        if t in ("three", "3"):
            return "bank"
    return None


def _number(said: str) -> Optional[int]:
    m = re.search(r"\d+", said)
    if m:
        n = int(m.group())
        return n if 0 <= n <= 10 else None
    for t in tokens(collapse(said)):
        if t in UNITS and UNITS[t] <= 10:
            return UNITS[t]
        if t == "ten":
            return 10
    return None
