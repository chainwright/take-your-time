"""One phone call over Twilio ConversationRelay, without the network.

`Session.handle(message, now)` takes a Relay WebSocket message (dict) and
returns the messages to send back. `Session.tick(now)` handles silence. The
FastAPI server only pumps these; tests drive them directly with a fake clock.

Call shape:
  menu (pick a call) -> prediction 0-10 (one key) -> ring -> the practice call
  (floor holder + receptionist; keypad offered at the date-of-birth question)
  -> debrief -> end

Two voices: the coach (welcome, prediction, debrief) and the receptionist,
switched with ConversationRelay `config` messages, with a ring between them.
Patience follows the question: long while the caller says something open
(reason, name, date of birth), short when the line waits for a yes or no.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import date
from typing import List, Optional

from .floor import Action, Floor
from .normalize import collapse, date_started, looks_unfinished, tokens, UNITS, TENS
from .receptionist import SCENARIOS, Call, check_wording
from .ring import RING_S

# Said as the TwiML welcomeGreeting, in the coach voice. Keys interrupt it.
INTRO = ("Take Your Time: an AI practice line for people who stammer. "
         "Take all the time you need. Star ends the call. "
         "One: pharmacy. Two: doctor. Three: bank.")
ASK_PREDICT = "Zero to ten: how badly might it go?"
OFFER_LEVEL = ("Thanks for telling me. If you like, we can do the same call again with a busier receptionist: "
               "a bit brisker, never rude, and I'll still wait as long as you need. Press one to try it, or star to stop.")
LEVEL_UP = "Okay. Same call, busier receptionist."
BUSY_GREETING = {"pharmacy": "Riverside Pharmacy, yep, what do you need?",
                 "doctor": "Park Lane Surgery, morning, it's busy, how can I help?",
                 "bank": "North Bank, go ahead."}
MENU = {"1": "pharmacy", "2": "doctor", "3": "bank"}
MENU_WORDS = {"pharmacy": "pharmacy", "chemist": "pharmacy", "prescription": "pharmacy",
              "doctor": "doctor", "gp": "doctor", "appointment": "doctor",
              "bank": "bank", "card": "bank"}
ONE_WAIT_S = 1.5    # after "1" in the prediction, wait this long for a "0" (ten)

# ElevenLabs voice ids. Coach: ConversationRelay's documented en-US default. Receptionist:
# the documented en-GB default (twilio.com/docs/voice/conversationrelay/voice-configuration),
# a different voice for a UK pharmacy, surgery and bank. "off" keeps one voice.
COACH_VOICE = "UgBBYS2sOqTuMpoF3BR0"
RECEPTIONIST_VOICE = "Fahco4VZzobUeiPqni1S"

# Turn-detection settings per question, sent as `config` {"session": {...}}
# (twilio.com/docs/voice/conversationrelay/turn-detection: turnMinSilence 100-2000 ms,
# speechTimeout 600-5000 ms and >= turnMinSilence + 300, eotThreshold 0.5-0.9).
# LONG is also the TwiML starting point: the most patience Relay allows.
PATIENCE = {
    "long": {"turnMinSilence": 2000, "speechTimeout": 5000, "eotThreshold": 0.9},
    "quick": {"turnMinSilence": 700, "speechTimeout": 1500, "eotThreshold": 0.8},
}


def text(t: str) -> dict:
    bad = check_wording(t)
    if bad:
        raise ValueError(f"banned wording {bad} in: {t}")
    return {"type": "text", "token": t, "last": True}


def _env_voice(name: str, default: str) -> str:
    v = os.environ.get(name, default)
    return "" if v.lower() in ("", "off", "none") else v


@dataclass
class Session:
    today: date = field(default_factory=date.today)
    stage: str = "menu"          # menu, predict, call, debrief, offer_level, over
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
    ring_url: str = ""           # set by the server from PUBLIC_HOST; no ring without it
    coach_voice: str = field(default_factory=lambda: _env_voice("TYT_COACH_VOICE", COACH_VOICE))
    receptionist_voice: str = field(default_factory=lambda: _env_voice("TYT_RECEPTIONIST_VOICE", RECEPTIONIST_VOICE))
    adaptive_patience: bool = field(default_factory=lambda: os.environ.get("TYT_RELAY_DEFAULTS") != "1")
    speaker: str = "coach"       # who is talking now
    voice: str = ""              # the voice id Relay is set to (the TwiML voice = coach)
    patience: str = "long"       # turn-detection settings in force (TwiML starts at long)
    _one_at: Optional[float] = None

    def __post_init__(self) -> None:
        self.voice = self.voice or self.coach_voice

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
            if self.stage == "predict" and digit.isdigit():
                return self._predict_key(digit, now)
            if self.stage in ("menu", "predict", "offer_level") and digit not in ("*",):
                return self._run([Action("reply", f"[key] {digit}")], now)
            return self._run(self.floor.on_dtmf(digit, now), now)
        if kind == "info":     # config-updated echo: proof a voice or patience change took effect
            self.transcript.append({"t": now, "info": msg.get("name"), "value": msg.get("value")})
        if kind == "error":
            self.transcript.append({"t": now, "error": msg.get("description")})
        return []

    def tick(self, now: float) -> List[dict]:
        if self.stage == "over":
            return []
        if self.stage == "predict" and self._one_at is not None and now - self._one_at >= ONE_WAIT_S:
            self._one_at = None
            return self._run([Action("reply", "[key] 1")], now)
        return self._run(self.floor.tick(now), now)

    # internals ---------------------------------------------------------
    def _predict_key(self, digit: str, now: float) -> List[dict]:
        """One key is the whole answer; only "1" waits briefly in case "0" follows (ten)."""
        if self._one_at is not None:
            self._one_at = None
            return self._run([Action("reply", "[key] 10" if digit == "0" else "[key] 1")], now)
        if digit == "1":
            self._one_at = now
            return []
        return self._run([Action("reply", f"[key] {digit}")], now)

    def _wanted_patience(self) -> str:
        if self.stage == "offer_level":
            return "quick"
        if self.stage == "call" and self.call and self.call.stage == "confirm_dob":
            return "quick"
        return "long"

    def _say(self, t: str, now: float, speaker: str = "coach") -> List[dict]:
        out: List[dict] = []
        ring = False
        if speaker != self.speaker:
            voice = self.coach_voice
            if speaker == "receptionist":
                voice = (self.level == 2 and _env_voice("TYT_BUSY_VOICE", "")) or self.receptionist_voice or voice
            if voice and voice != self.voice:
                out.append({"type": "config", "language": {"voice": voice}})   # applies from the next text
                self.voice = voice
            if speaker == "receptionist" and self.ring_url:
                out.append({"type": "play", "source": self.ring_url})
                ring = True
            self.speaker = speaker
        want = self._wanted_patience()
        if self.adaptive_patience and want != self.patience:
            out.append({"type": "config", "session": dict(PATIENCE[want])})
            self.patience = want
        self.floor.agent_said(t, now + (RING_S if ring else 0.0))
        self.transcript.append({"t": now, "agent": t})
        out.append(text(t))
        return out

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
            self.stage = "predict"
            return self._say(ASK_PREDICT, now)
        if self.stage == "predict":
            self.prediction = _number(said)
            self.stage = "call"
            self.floor.unfinished = looks_unfinished   # blocks matter from here on
            self.call = Call(SCENARIOS[self.scenario_key], today=self.today)
            return self._say(self.call.opening(), now, "receptionist")
        if self.stage == "call":
            reply = self.call.hear(said)
            self.floor.collecting_digits = self.call.stage == "dob"
            # While the date of birth is open, a date that has begun is a held turn too.
            self.floor.unfinished = self._date_unfinished if self.call.stage == "dob" else looks_unfinished
            out = self._say(reply, now, "receptionist")
            keep = re.search(r"the \d+(st|nd|rd|th) of [A-Z][a-z]+, \d{4}", reply)
            out[-1]["_voice"] = {"line": reply, "must_keep": keep.group(0) if keep else
                                 ("keypad" if self.call.stage == "dob" and "keypad" in reply else None),
                                 "caller": said, "place": self.call.scenario.place,
                                 "manner": self.manner}
            if self.call.stage == "over":
                return out + self._debrief(now + len(reply.split()) / 2.4)
            return out
        if self.stage == "debrief":
            self.transcript.append({"t": now, "felt": said})
            self.levels_done = self.level
            if self.level == 1:
                # Harder levels only with consent, one step at a time, never rude (research R§8 idea 3)
                self.stage = "offer_level"
                self.floor.unfinished = looks_unfinished   # quick patience: a cut "y-" must not read as "no"
                return self._say(OFFER_LEVEL, now)
            return self._finish(now)
        if self.stage == "offer_level":
            if _yes(said):
                return self._level_up(now)
            return self._finish(now)
        return []

    def _date_unfinished(self, t: str) -> bool:
        return looks_unfinished(t) or date_started(t, self.today)

    def _level_up(self, now: float) -> List[dict]:
        self.level, self.manner = 2, "busy"
        self.stage = "call"
        self.floor.unfinished = looks_unfinished
        self.floor.collecting_digits = False
        self.call = Call(SCENARIOS[self.scenario_key], today=self.today)
        out = self._say(LEVEL_UP, now)
        out += self._say(BUSY_GREETING.get(self.scenario_key, self.call.opening()), now + len(LEVEL_UP.split()) / 2.4,
                         "receptionist")
        return out

    def _debrief(self, now: float) -> List[dict]:
        self.stage = "debrief"
        self.floor.collecting_digits = False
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
            "keypad_id": bool(c and c.keypad_id),
            "readback_corrections": c.readbacks if c else 0,
            "held_turns": sum(1 for e in self.floor.log if e.get("held")),
            "levels_done": self.levels_done,
            "requests": len(c.requests) if c else 0,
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
