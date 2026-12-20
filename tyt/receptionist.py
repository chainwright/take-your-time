"""The practice receptionist: one rehearsal call, slot by slot.

Slots are the parts of a real call that people who stammer name as hardest:
the opening reason, their name, date of birth (STAMMA 2025: 94% find ID words
hard). The receptionist never finishes a word, never comments on fluency, and
confirms numbers by reading back what it understood, the way a good agent does,
instead of "sorry, can you repeat that?".

Wording comes from a `Voice` (scripted here; an LLM voice plugs in later and is
held to the same banned-phrase check).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Dict, List, Optional

from .normalize import collapse, parse_date

BANNED = [
    r"\brelax\b", r"\bcalm down\b", r"\bdeep breath\b", r"\btake a breath\b",
    r"\bspit it out\b", r"\bwell done\b", r"\bgreat job\b", r"\bfluent",
    r"\bsmooth(ly)?\b", r"\bslow down\b", r"\bsuffer", r"\bovercome\b",
    r"\bcure\b", r"\bforgot(ten)? your (own )?name\b",
]


def check_wording(text: str) -> List[str]:
    """Phrases the line must never say (STAMMA editorial guidance)."""
    return [p for p in BANNED if re.search(p, text, re.I)]


@dataclass
class Scenario:
    key: str
    place: str
    greeting: str
    ask_name: str
    ask_dob: str
    done: str
    task: str  # what "success" means, in the caller's words


SCENARIOS: Dict[str, Scenario] = {
    "pharmacy": Scenario(
        key="pharmacy", place="Riverside Pharmacy",
        greeting="Riverside Pharmacy, how can I help?",
        ask_name="Sure. Can I take your name, please?",
        ask_dob="Thanks. And your date of birth?",
        done="That's all ordered. It'll be ready to collect on Thursday after two.",
        task="you ordered your repeat prescription",
    ),
    "doctor": Scenario(
        key="doctor", place="Park Lane Surgery",
        greeting="Good morning, Park Lane Surgery.",
        ask_name="Okay. What's the patient's name?",
        ask_dob="And the date of birth?",
        done="I've got you down for ten forty tomorrow with Doctor Shah.",
        task="you booked an appointment",
    ),
    "bank": Scenario(
        key="bank", place="North Bank",
        greeting="Thanks for calling North Bank, what can I do for you today?",
        ask_name="I can help with that. First, can I have your full name?",
        ask_dob="And to confirm it's you, your date of birth?",
        done="Thanks, you're verified. I've ordered the new card, it'll arrive in three to five days.",
        task="you got through security and ordered a card",
    ),
}


@dataclass
class Call:
    scenario: Scenario
    today: date = field(default_factory=date.today)
    stage: str = "reason"            # reason -> name -> dob -> confirm_dob -> done
    name: Optional[str] = None
    dob_options: List = field(default_factory=list)
    dob: Optional[date] = None
    readbacks: int = 0
    keypad_id: bool = False          # the caller typed the date of birth
    requests: List[str] = field(default_factory=list)   # asked after "Anything else?"

    def opening(self) -> str:
        return self.scenario.greeting

    def hear(self, turn: str) -> str:
        """Caller finished a turn (floor holder decided). Return what to say."""
        text = collapse(turn)
        s = self.scenario
        if self.stage == "reason":
            self.stage = "name"
            return s.ask_name
        if self.stage == "name":
            self.name = _name_from(text)
            self.stage = "dob"
            # The keypad is offered with the question, before any block, never in the
            # silence after it (judges r1: choosing it up front cost 8 s of every call).
            return s.ask_dob + " " + KEYPAD_OFFER
        if self.stage == "dob":
            if turn.startswith("[keypad]"):
                self.keypad_id = True
                self.dob_options = parse_date(" ".join(turn.split()[1:]), self.today)
            else:
                self.dob_options = parse_date(turn, self.today)
            if not self.dob_options:
                # Not "please repeat": ask for the part we lack, kindly.
                return "Sorry, I didn't catch all of that. Take your time. The day, month and year?"
            self.stage = "confirm_dob"
            return f"Thank you. That's {self.dob_options[0].text}?"
        if self.stage == "confirm_dob":
            if _is_no(text):
                self.dob_options = self.dob_options[1:]
                self.readbacks += 1
                if self.dob_options:
                    return f"Sorry about that. Is it {self.dob_options[0].text}?"
                self.stage = "dob"
                return "My mistake. Could you give me the date of birth once more, whenever you're ready?"
            self.dob = self.dob_options[0].value
            self.stage = "done"
            return s.done + " " + ANYTHING_ELSE
        if self.stage == "done":
            # Only a "no" ends the call. Anything else is a request: say back what it
            # was and ask again (judges r1: "can it be delivered?" got "No problem.
            # Have a good day." and the call ended on an unanswered question).
            if _is_done(text):
                self.stage = "over"
                return "No problem. Have a good day."
            req = _as_request(text)
            if not req:
                return "Sure, go ahead. What else do you need?"
            self.requests.append(req)
            return f"You asked: {req}. I've noted that, and it'll be checked for you. {ANYTHING_ELSE}"
        return ""


KEYPAD_OFFER = "Say it, or type it on the keypad: day, month, year, then hash."
ANYTHING_ELSE = "Anything else?"
_DONE_PHRASES = ("that's all", "that is all", "that's it", "that is it", "nothing else",
                 "all good", "i'm good", "i am good", "i'm fine", "i am fine", "all done")
_SWAP = {"i": "you", "i'm": "you're", "im": "you're", "me": "you", "my": "your", "mine": "yours",
         "myself": "yourself", "i've": "you've", "i'd": "you'd", "i'll": "you'll", "am": "are"}


def _is_done(text: str) -> bool:
    """The caller has nothing else: "no", "no thanks", "that's all", "thanks, bye"."""
    t = text.split()
    if not t:
        return False
    if t[0] in {"no", "nope", "nah", "nothing", "bye", "goodbye"} and "but" not in t:
        return True
    if any(p in text for p in _DONE_PHRASES):
        return True
    return all(w in {"thanks", "thank", "you", "cheers", "bye", "ok", "okay", "great", "lovely"} for w in t)


def _as_request(text: str) -> str:
    """The caller's request in the receptionist's mouth: "can I have it delivered to my
    flat" -> "can you have it delivered to your flat". "" for a bare "yes"."""
    t = text.split()
    while t and t[0] in {"yes", "yeah", "yep", "yup", "sure", "actually", "oh", "and", "also", "please"}:
        t = t[1:]
    if not t:
        return ""
    words = [_SWAP.get(w, w) for w in t[:16]]
    req = " ".join(words)
    return req if not check_wording(req) else "something you need"


def _is_no(text: str) -> bool:
    t = text.split()
    return bool(t) and t[0] in {"no", "nope", "nah", "wrong", "not"}


def _name_from(text: str) -> str:
    t = re.sub(r"^((um|uh|er)\s+)*(it's|it is|my name is|my name's|my names|i'm|i am|this is|name's)\s+", "", text)
    return t.strip().title()
