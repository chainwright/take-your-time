"""The practice receptionist: one rehearsal call, slot by slot.

Slots are the parts of a real call that people who stammer name as hardest:
the opening reason, their name, date of birth (in STAMMA's 2025 survey, giving
information was among the hardest parts of a call). The receptionist never finishes a word, never comments on fluency, and
confirms numbers by reading back what it understood, the way a good agent does,
instead of "sorry, can you repeat that?".

Wording comes from a `Voice` (scripted here; an LLM voice plugs in later and is
held to the same banned-phrase check).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Dict, List, Optional

from .care import mentions_harm
from .outcome import outcome
from .normalize import (DATE_LEAD_INS, DateReading, _chunks, _date_words_only, _mk, _ordinal_suffix, _readback, _year,
                        as_letters, collapse, day_and_month, letters_at_end, letters_only, parse_date,
                        says_again, spelled_span, spelling_cut, tokens, year_only)

BANNED = [
    r"\brelax\b", r"\bcalm down\b", r"\bdeep breath\b", r"\btake a breath\b",
    r"\bspit it out\b", r"\bwell done\b", r"\bgreat job\b", r"\bfluent",
    r"\bsmooth(ly)?\b", r"\bslow down\b", r"\bsuffer", r"\bovercome\b",
    r"\bcure\b", r"\bforgot(ten)? your (own )?name\b",
    # verdicts on the person or their speech, and hurry-ups
    r"\bbrave", r"\binspir", r"\bdon't worry\b", r"\bnervous\b", r"\bare you (still )?there\b",
    r"\byou sound\b", r"\byour speech\b", r"\beveryone stammers\b", r"\byou did it\b", r"\bproud\b",
    r"\bhurry\b", r"\bcome on\b", r"\bbe quick\b",
    # heard as a polite "slow down", a comment on the caller. The coach's
    # "Take the time you need" (STAMMA's listener wording) is not caught by these.
    r"\bno rush\b", r"\btake your time\b", r"\bin your own time\b",
]


def check_wording(text: str) -> List[str]:
    """Phrases the line must never say (BANNED above)."""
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
    busy: Dict[str, str] = field(default_factory=dict)   # the same slots at level 2: brisker, never rude
    # A landlord, a plumber or a restaurant does not ask for a date of birth: name, then done.
    needs_dob: bool = True
    # The one question a real person there asks next and no script can prepare for ("What day
    # would suit you?", "What's it about?"). Any answer is taken: it is not parsed, said back
    # or kept, and detail_ack takes it in. Empty: straight to done (the built-in calls).
    ask_detail: str = ""
    detail_ack: str = ""


SCENARIOS: Dict[str, Scenario] = {
    "pharmacy": Scenario(
        key="pharmacy", place="Riverside Pharmacy",
        greeting="Riverside Pharmacy, how can I help?",
        ask_name="Sure. Can I take your name, please?",
        ask_dob="Thanks. And your date of birth?",
        done="That's all ordered. It'll be ready to collect on Thursday after two.",
        task="you ordered your repeat prescription",
        busy={"greeting": "Riverside Pharmacy, yep, go ahead.",
              "ask_name": "Okay. Name, please?",
              "ask_dob": "Date of birth?",
              "done": "Ordered. Ready Thursday after two."},
    ),
    "doctor": Scenario(
        key="doctor", place="Park Lane Surgery",
        greeting="Good morning, Park Lane Surgery.",
        ask_name="Okay. What's the patient's name?",
        ask_dob="And the date of birth?",
        done="I've got you down for ten forty tomorrow with Doctor Shah.",
        task="you booked an appointment",
        busy={"greeting": "Park Lane Surgery, morning.",
              "ask_name": "Patient's name?",
              "ask_dob": "Date of birth?",
              "done": "Ten forty tomorrow, Doctor Shah."},
    ),
    "bank": Scenario(
        key="bank", place="North Bank",
        greeting="Thanks for calling North Bank, what can I do for you today?",
        ask_name="I can help with that. First, can I have your full name?",
        ask_dob="And to confirm it's you, your date of birth?",
        done="Thanks, you're verified. I've ordered the new card, it'll arrive in three to five days.",
        task="you got through security and ordered a card",
        busy={"greeting": "North Bank, go ahead.",
              "ask_name": "Full name, please?",
              "ask_dob": "Date of birth?",
              "done": "You're verified. New card in three to five days."},
    ),
}


# The same calls for a caller on a US number: a refill picked up at a pharmacy, a doctor's
# office rather than a surgery. Only the words a US caller would trip on change.
US_SCENARIOS: Dict[str, Dict[str, object]] = {
    "pharmacy": {"done": "That's all set. It'll be ready to pick up Thursday after two.",
                 "task": "you ordered your prescription refill",
                 "busy": {"done": "All set. Ready Thursday after two."}},
    "doctor": {"place": "Park Lane Medical",
               "greeting": "Good morning, Park Lane Medical.",
               "busy": {"greeting": "Park Lane Medical, morning."}},
    "bank": {},
}


def scenario_for(key: str, us: bool = False) -> Scenario:
    """The scenario in the caller's English: UK unless the call comes from a US number."""
    s = SCENARIOS[key]
    if not us:
        return s
    over = dict(US_SCENARIOS.get(key, {}))
    busy = {**s.busy, **over.pop("busy", {})}
    return replace(s, busy=busy, **over)


# Lines every scenario shares, per level. Level 2 is a receptionist with a queue: fewer
# words, no small talk, still polite. What does not change with the level is the line's
# patience: the floor holder, the silence ladder and Relay's turn settings are the same.
# No "hello? are you there?", no "say again?": those belong a level higher,
# and this line does not go there.
LINES = {
    1: {"keypad": "Say it, or type it on the keypad: day, month, year, then hash.",
        "missed": "Sorry, I missed part of that. Could you give me the day, month and year again?",
        "year_only": "Thanks, I've got {dm}. And the year?",
        "told_dm": "Sorry, you did. I've got {dm}. It's just the year I missed.",
        "told": "Sorry, you did, and I missed it. Could you type it on the keypad, then hash?",
        "told_skip": "Sorry, you did. That's fine, I can find you by your name.",
        "keypad_again": "Sorry about that. If it's easier, type the date on the keypad, then hash.",
        "skip_dob": "That's fine, I can find you by your name.",
        "readback": "Thank you. That's {date}?",
        "readback_again": "Sorry about that. Is it {date}?",
        "once_more": "My mistake. Could you give me the date of birth once more, whenever you're ready?",
        "anything_else": "Anything else?",
        "noted": "You asked: {req}. I've noted that, and it'll be checked for you.",
        "noted_all": "So you asked: {req}. I've noted all of that, and it'll be checked for you.",
        "noted_private": "Of course. I've noted that, and it'll be checked for you.",
        "heard_you": "Thank you for telling me. If you want the support numbers, press zero.",
        "go_ahead": "Sure, go ahead. What else do you need?",
        "why_name": "It's just so I know who it's for. Can I take the name?",
        "why_dob": "It's just to find the right record. You can say it, or type it on the keypad.",
        "without": "That's fine, we can do without it.",
        "type_it": "Of course. Type it on the keypad: day, month, year, then hash.",
        "first_name": "Your first name is fine.",
        "whose": "{whose}, please.",
        "bye": "No problem. Have a good day."},
    2: {"keypad": "Say it, or use the keypad: day, month, year, then hash.",
        "missed": "Sorry, missed part of that. Day, month and year?",
        "year_only": "Got {dm}. And the year?",
        "told_dm": "Sorry, you did. Got {dm}. Just the year.",
        "told": "Sorry, I missed it. Type it on the keypad, then hash?",
        "told_skip": "Sorry. That's fine, I'll find you by name.",
        "keypad_again": "Sorry. Or type it on the keypad, then hash.",
        "skip_dob": "That's fine, I'll find you by name.",
        "readback": "So {date}?",
        "readback_again": "Sorry. Is it {date}?",
        "once_more": "My mistake. The date of birth once more?",
        "anything_else": "Anything else?",
        "noted": "Noted: {req}. We'll check that.",
        "noted_all": "So you asked: {req}. We'll check that.",
        "noted_private": "Of course. Noted, we'll check that.",
        "heard_you": "Thank you for telling me. If you want the support numbers, press zero.",
        "go_ahead": "Go ahead.",
        "why_name": "So I know who it's for. The name?",
        "why_dob": "To find the right record. Say it, or type it on the keypad.",
        "without": "That's fine, we'll do without it.",
        "type_it": "Sure. On the keypad: day, month, year, then hash.",
        "first_name": "First name's fine.",
        "whose": "{whose}, please.",
        "bye": "Okay. Bye now."},
}


# "I told you." / "I just said that." / "I already said it": the caller has given the date and
# the line did not hear it (our test call, 21.12: it got "Sorry, I missed part of that" again).
_TOLD_YOU = re.compile(r"\bi (?:just |already )?(?:told|said|gave)(?: you| it| that| this)?\b")


# What a caller asks back at "What's your name?" and "And your date of birth?". Until 26.12 "Why do you
# need that?" was met with silence, and "I'd rather not say" was taken down as the name.
_SO = r"(?:(?:sorry|oh|and|but|so|um|uh|er|well|hang on|wait|no|okay|ok) )*"
_ASKS_BACK = [(kind, re.compile(_SO + "(?:" + rx + r")(?: please| though| sorry| then)?")) for kind, rx in (
    ("why", r"why|what for|why(?: do| would| did)? (?:you|they)(?: \w+)? (?:need|want|ask|asking)(?: for)?(?: to know)?(?: that| it| this| my .+| the .+)?|"
            r"what do you (?:need|want) (?:that|it|this|my .+|the .+) for|what(?:'s| is) (?:that|it|this) for|who wants to know|why(?: is|'s) that|why does (?:that|it) matter|"
            r"is (?:that|it|this) (?:really )?(?:necessary|needed|required|important|something you need)|do i (?:really )?(?:have|need) to(?: say| give| tell| answer)?(?: .+)?|"
            r"do you (?:really )?(?:need|want) (?:that|it|this|to know(?: that| it)?)"),
    ("no", r"i(?:'d| would) (?:rather|prefer) not(?: to)?(?: say| give| tell| answer)?(?: you)?(?: (?:it|that|you that))?|i(?:'d| would) prefer not to(?: say)?|"
           r"i (?:don't|do not) want to (?:say|tell you|give (?:it|that|you that)|answer(?: that)?)(?: (?:it|that))?|"
           r"i (?:don't|do not|can't|cannot) (?:know|remember)(?: (?:it|that|his|hers|theirs|the date|the year))?|i(?:'m| am) not (?:telling you|saying)(?: that)?"),
    ("type", r"(?:can|could|may|shall|should) i (?:just )?(?:type|key|enter|use the key|put it in|do it on the key)\w*(?: .+)?"),
    ("first", r"(?:can|could|may|shall) i (?:just )?(?:give|use|say|tell)(?: you)? (?:you )?(?:just |only )?my first name(?: only)?|just (?:my|the) first name|is (?:just )?my first name (?:okay|ok|enough|fine|all right)"),
    ("whose", r"(?:(?:do you (?:mean|want|need)|is (?:that|it)) )?(?:(?:for )?(?:mine|me|my (?:name|date of birth|own))|the patient's|my \w+'s) or .+|"
              r"(?:do you (?:mean|want|need)|is (?:that|it)) (?:mine|my own|the patient's|my \w+'s)(?: name| date of birth)?|whose(?: name| date of birth| one| birthday)?(?: do you (?:want|need|mean))?"))]


@dataclass
class Call:
    scenario: Scenario
    today: date = field(default_factory=date.today)
    level: int = 1                   # 2 = the busier receptionist (only ever on the caller's say-so)
    stage: str = "reason"            # reason -> name -> dob -> confirm_dob -> [detail] -> done
    name: Optional[str] = None
    name_said: str = ""              # the words the name came from: a surname can follow a block
    dob_options: List = field(default_factory=list)
    dob: Optional[date] = None
    dob_raw: str = ""                # what was said for the date, kept in memory only until it is confirmed
    refused: Optional[date] = None   # the date read back and turned down: never offered again unless it is said again
    readbacks: int = 0
    misses: int = 0                  # date turns not understood in a row
    got_dm: Optional[tuple] = None   # (month, day) heard while the year was not
    quick_nudged: bool = False       # "I'm still here" already came early once inside this date
    year_asked: bool = False         # "Is that the whole year?" has been asked: once per date
    keypad_id: bool = False          # the caller typed the date of birth
    keypad_ask: bool = True          # the keypad offered in the question; False: the coach said it before the ring
    us: bool = False                 # a +1 caller: month before day, said and typed
    requests: List[str] = field(default_factory=list)   # asked after "Anything else?"
    request_said: str = ""           # the caller's own words of the last one, in memory only: a block can fall inside it
    request_asked: bool = False      # the recogniser ended it with "?"
    why: str = ""                    # what the caller rang for, in memory only: it decides what the receptionist says got done
    quiet: bool = False              # the support numbers have come up: no words of the caller's are said back from then on

    def _slot(self, name: str) -> str:
        """A scenario line at this call's level."""
        o = outcome(self.scenario.key, self.why) if name == "done" else None
        if o:
            return o.busy if self.level == 2 else self.us and o.us or o.done
        return (self.level == 2 and self.scenario.busy.get(name)) or getattr(self.scenario, name)

    @property
    def task(self) -> str:
        """What got done, for the debrief: "you booked an appointment", "you cancelled your appointment"."""
        o = outcome(self.scenario.key, self.why)
        return (self.us and o.us_task or o.task) if o else self.scenario.task

    def _line(self, name: str, **kw) -> str:
        line = LINES[2 if self.level == 2 else 1][name]
        if self.us:
            line = line.replace("day, month, year", "month, day, year").replace("day, month and year", "month, day and year").replace("then hash", "then pound")
        return line.format(**kw)

    def asks_back(self, turn: str) -> Optional[str]:
        """At the name or the date of birth: is this no answer but a question about it, or a "no"?"""
        if self.stage not in ("name", "dob") or turn.startswith("["):
            return None
        t = " ".join(tokens(collapse(turn)))
        kind = next((k for k, rx in _ASKS_BACK if rx.fullmatch(t)), None)
        return None if kind == ("first" if self.stage == "dob" else "type") else kind

    def _answer_back(self, kind: str) -> str:
        if kind == "why":
            return self._line("why_" + self.stage)
        if kind == "whose":
            theirs = "patient" in self.scenario.ask_name.lower()
            return self._line("whose", whose="The patient's" if theirs else "Yours")
        if kind == "no":                       # asked once and turned down: nobody has to say it
            line = self._line("without") + " "
            if self.stage == "dob" or not self.scenario.needs_dob:
                self.dob_raw, self.got_dm = "", None
                return line + self._after_id()
            self.stage = "dob"
            return line + self._slot("ask_dob")
        return self._line({"type": "type_it", "first": "first_name"}[kind])

    def opening(self) -> str:
        return self._slot("greeting")

    def hear(self, turn: str) -> str:
        """Caller finished a turn (floor holder decided). Return what to say."""
        back = self.asks_back(turn)
        if back:
            return self._answer_back(back)
        if self.stage == "reason":
            self.why = turn
        if self.stage == "name":
            turn = as_letters(turn)
        text = collapse(turn)
        s = self.scenario
        if self.stage in ("reason", "name"):
            # Many callers rehearse the whole opening and say it in one go. Being asked for a
            # name they have just got out is the worst thing this line could do to them, so
            # what was said is taken wherever it was said. The date is read back either way.
            told = given_name(text)
            if told or self.stage == "name":
                self.name_said = " ".join(tokens(turn))      # not collapsed: "a n n" [block] "a" keeps both n's
            self.name = told or self.name or ((letters_only(turn).title() or _name_from(text)) if self.stage == "name" else None)
            if s.needs_dob and not self.dob_options and (told or self.stage == "name" or _BIRTH.search(text)):
                self.dob_options = parse_date(turn, self.today, self.us)
                self.dob_raw = turn if self.dob_options else ""
            if not self.name:
                self.stage = "name"
                return self._slot("ask_name")
            if not s.needs_dob:
                return self._after_id()
            if self.dob_options:
                self.stage = "confirm_dob"
                return self._line("readback", date=self.dob_options[0].text)
            self.stage = "dob"
            # The keypad is offered with the question, before any block, never in the
            # silence after it (choosing it up front cost 8 s of every call).
            # With the coach's word before the ring (session.KEYPAD_PLAN),
            # only the question: typed digits still answer it.
            return self._slot("ask_dob") + (" " + self._line("keypad") if self.keypad_ask else "")
        if self.stage == "dob":
            if turn.startswith("[keypad]"):
                self.keypad_id = True
                typed = "".join(turn.split()[1:])
                self.dob_options = parse_date(typed, self.today, self.us)
                if not self.dob_options and len(typed) > 8:
                    # A stray key before the date, a second try without hash, two-two for more
                    # time: the date is the eight digits at one end. It is read back either way.
                    self.dob_options = parse_date(typed[-8:], self.today, self.us) or parse_date(typed[:8], self.today, self.us)
            else:
                self.dob_options = parse_date(turn, self.today, self.us)
                if not self.dob_options and self.dob_raw:
                    # The rest of a date said over two turns: "the 3rd of March, nineteen" … "'85."
                    self.dob_options = parse_date(f"{self.dob_raw} {turn}", self.today, self.us)
                y = year_only(turn, self.today)
                if not self.dob_options and self.got_dm and y:
                    self.dob_options = [DateReading(d, _readback(d, self.us))
                                        for d in _mk(y, self.got_dm[0], self.got_dm[1], self.today)]
                if not self.dob_options and self.refused:
                    # After "once more": only the part that was wrong ("eighty six", "the fourth").
                    # "I said no" had the refused date read back to them again.
                    fixed = self._amended(text, self.refused)
                    if fixed and fixed != self.refused:
                        self.dob_options = [DateReading(fixed, _readback(fixed, self.us))]
                self.got_dm = day_and_month(turn, self.us) or self.got_dm
                self.dob_raw = turn if day_and_month(turn, self.us) or not self.dob_raw else self.dob_raw
            if not self.dob_options:
                # Never the same question over and over (our test call, 21.12: "Sorry, I missed
                # part of that" six times in a row, and "I told you." went unanswered). What was
                # heard is kept and only the missing part is asked for; then the keypad; then the
                # receptionist does what a real one does and goes on without the date.
                self.misses += 1
                if _TOLD_YOU.search(text.lower()):
                    # "I told you." The receptionist owns the miss and says what was heard.
                    if self.misses >= 3 and not self.got_dm:
                        self.dob_raw = ""
                        return self._line("told_skip") + " " + self._after_id()
                    return self._line("told_dm", dm=self._dm_text()) if self.got_dm else self._line("told")
                if self.misses >= 3:
                    self.dob_raw, self.got_dm = "", None
                    return self._line("skip_dob") + " " + self._after_id()
                if self.misses == 2 and not self.keypad_id:
                    return self._line("keypad_again")
                if self.got_dm:
                    return self._line("year_only", dm=self._dm_text())
                # Not "please repeat": ask for the part we lack, kindly.
                return self._line("missed")
            self.misses = 0
            self.stage = "confirm_dob"
            return self._line("readback", date=self.dob_options[0].text)
        if self.stage == "confirm_dob":
            shown = self.dob_options[0].value
            if _is_no(text):
                fixed = self._amended(_after_no(text), shown)
                self.readbacks += 1
                if fixed and fixed != shown:
                    self.dob_options = [DateReading(fixed, _readback(fixed, self.us))]
                    if (fixed.month, fixed.day) == (shown.month, shown.day):
                        # A new year may still be on its way: "No, nineteen eighty" … "six" was 2006.
                        self.dob_raw = f"{fixed.strftime('%B')} {fixed.day}{_ordinal_suffix(fixed.day)} {_after_no(text)}"
                    return self._line("readback_again", date=self.dob_options[0].text)
                self.dob_options = self.dob_options[1:]
                if self.dob_options:
                    return self._line("readback_again", date=self.dob_options[0].text)
                self.stage = "dob"
                self.refused, self.dob_raw, self.got_dm = shown, "", None
                return self._line("once_more")
            if not _is_yes(text) and _date_words_only(tokens(text)) and _chunks(tokens(text)):
                # Not yes, not no, and it is made of date words: the caller is still saying
                # the date. The read-back came inside a block ("nineteen eighty" … "five");
                # taking this turn as a yes would confirm a year they never said.
                more = self._amended(text, shown)
                if more and more != shown:
                    self.dob_raw = f"{self.dob_raw} {turn}".strip()
                    self.dob_options = [DateReading(more, _readback(more, self.us))]
                    return self._line("readback", date=self.dob_options[0].text)
            self.dob = self.dob_options[0].value
            self.dob_raw = ""
            return self._after_id()
        if self.stage == "detail":
            # Whatever came is the answer: a day, a reason, "I don't mind", a block that ended
            # in half a word. Nothing in it can be wrong, so nothing is checked or said back.
            self.stage = "done"
            ack = self._slot("detail_ack")
            return (ack + " " if ack else "") + self._slot("done") + " " + self._line("anything_else")
        if self.stage == "done":
            # Only a "no" ends the call. Anything else is a request: say back what it
            # was and ask again (before, "can it be delivered?" got "No problem.
            # Have a good day." and the call ended on an unanswered question).
            if _is_done(text):
                self.stage = "over"
                return self._line("bye")
            if _late_tail(text):
                return self._line("anything_else")
            req = _as_request(text)
            if not req:
                return self._line("go_ahead")
            self.requests.append(req)
            self.request_said, self.request_asked = " ".join(tokens(turn)), turn.rstrip().endswith("?")
            return self._noted("noted", req)
        return ""

    def add_to_request(self, more: str) -> str:
        """The rest of the last request, said after it had been read back: "Can they ring me before" … "they come"."""
        self.request_said, self.request_asked = f"{self.request_said} {' '.join(tokens(more))}", more.rstrip().endswith("?")
        self.requests[-1] = _as_request(collapse(self.request_said)) or self.requests[-1]
        return self._noted("noted_all", self.requests[-1])

    def _noted(self, line: str, req: str) -> str:
        """The request, said back. Never words about self-harm, and nothing at all once the support numbers
        have come up: no list hears every way of saying it, and "You asked: …" must not be the answer to one."""
        if self.quiet and not self.request_asked and _TELLS.search(self.request_said) and not _ASKS.search(self.request_said):
            return self._line("heard_you") + " " + self._line("anything_else")      # it asks for nothing: never an errand
        private = self.quiet or mentions_harm(self.request_said) or _is_statement(self.request_said) and not self.request_asked
        return self._line("noted_private" if private else line, req=req) + " " + self._line("anything_else")

    def add_to_name(self, more: str) -> None:
        """The rest of the name, said after the line had gone on: "Daniel" … "Harper", "d a n" … "i e l"."""
        more = as_letters(more)
        letters = letters_at_end(tokens(more)) == 0
        more = " ".join(tokens(more)) if letters else collapse(more)
        if not letters and f" {self.name.lower()}".endswith(f" {more}"):
            return                       # the surname said again, not a second one
        said = f"{self.name_said} {more}".strip()
        whole = collapse(said)
        name = letters_only(said).title() or given_name(whole) or _name_from(whole)
        spelled = letters                # letters it already has are not a second name
        self.name = name if name != self.name or spelled else f"{self.name} {more.title()}"
        self.name_said = said

    def _dm_text(self) -> str:
        """The day and month heard so far, as the receptionist says them: "3rd of March" / "March 3rd"."""
        m, d = self.got_dm
        month = date(2000, m, 1).strftime("%B")
        return f"{month} {d}{_ordinal_suffix(d)}" if self.us else f"the {d}{_ordinal_suffix(d)} of {month}"

    def _after_id(self) -> str:
        """Who they are is settled: the place's open question if it has one, else done."""
        if self.scenario.ask_detail:
            self.stage = "detail"
            return self._slot("ask_detail")
        self.stage = "done"
        return self._slot("done") + " " + self._line("anything_else")

    def _amended(self, text: str, shown: date) -> Optional[date]:
        """The date after the caller adds to it or corrects part of it at the read-back.

        Tried in order: a whole date in this turn; what was said before plus this turn
        (the end of a year arriving late: "nineteen eighty" + "five"); one part replaced
        (a year, a month, a day said as an ordinal, or day and month)."""
        if not text:
            return None
        whole = parse_date(text, self.today, self.us)
        if whole:
            return whole[0].value
        joined = parse_date(f"{self.dob_raw} {text}", self.today, self.us) if self.dob_raw else []
        if joined:
            return joined[0].value
        ch = _chunks([t for t in tokens(text) if t not in DATE_LEAD_INS])
        year, month, day = shown.year, shown.month, shown.day
        months = [c for c in ch if isinstance(c.value, tuple)]
        nums = [c for c in ch if isinstance(c.value, int)]
        if len(months) == 1 and len(nums) <= 1:
            month = months[0].value[1]
            if nums:
                if nums[0].year or nums[0].value > 31:
                    return None
                day = nums[0].value
        elif not months and len(nums) == 1 and nums[0].ordinal:
            day = nums[0].value
        elif not months and nums:
            y = _year(nums, self.today)
            if not y:
                return None
            year = y
        else:
            return None
        return (_mk(year, month, day, self.today) or [None])[0]


KEYPAD_OFFER = LINES[1]["keypad"]
ANYTHING_ELSE = LINES[1]["anything_else"]
# Everything a caller says to mean "nothing else". A turn is a closing only when it is made
# of these and nothing more: "No. Actually, one more thing" and "no, can it be delivered"
# are not (a leading "no" used to end the call whatever followed it).
_CLOSERS = sorted((
    "no", "nope", "nah", "nothing", "nothing else", "nothing more", "not right now", "not today",
    "not at the moment", "i don't think so", "i dont think so", "don't think so",
    "that's all", "that is all", "thats all", "that's it", "that is it", "thats it",
    "that's everything", "that is everything", "thats everything", "that's all i need", "that's all i needed",
    "that is all i need", "all good", "all done", "i'm good", "i am good", "im good", "i'm fine",
    "i am fine", "i'm done", "we're done", "for now", "for today", "thank you very much",
    "thank you so much", "thanks very much", "thanks a lot", "thank you", "thanks", "cheers",
    "all", "everything", "thank", "very", "very much",   # "that's" … "all, thank you"; "thank you very" … "much"
    "bye", "goodbye", "bye bye", "ok", "okay", "great", "lovely", "perfect",
), key=len, reverse=True)
_CLOSER = re.compile(r"(?:%s)(?:\s+|$)" % "|".join(re.escape(c) for c in _CLOSERS))
_BARE = {"no", "nope", "nah", "nothing", "ok", "okay", "great", "lovely", "perfect"}
# Starters around a closing: "Oh, that's all", "Um, no, that's it", "Right, that's everything".
# People who stammer often lead with one, and the recogniser writes "No" as "Oh" (self-call
# 21.12: "Oh, that's all. Thank you." was said back as a request). Never a closing alone.
_FILLER = re.compile(r"(?:oh|um+|uh+|erm?|ah|hmm+|well|so|right|alright|all right|yeah|yep|yes)(?:\s+|$)")
_SWAP = {"i": "you", "i'm": "you're", "im": "you're", "me": "you", "my": "your", "mine": "yours",
         "myself": "yourself", "i've": "you've", "i'd": "you'd", "i'll": "you'll", "am": "are"}


# With both in one request, "can you ring me" was said back as "can you ring you" (26.12): the caller's
# "you" is the place, so it becomes "we", "us", "our". Alone it stays: "what time do you close".
_PLACE = {"your": "our", "yours": "ours", "yourself": "ourselves", "you're": "we're", "you've": "we've", "you'd": "we'd", "you'll": "we'll"}
_AUX = {"can", "could", "would", "will", "do", "did", "does", "are", "were", "have", "had", "should", "may", "might", "must", "don't", "didn't",
        "can't", "couldn't", "won't", "aren't", "haven't", "need", "want"}
_THEN_WE = _AUX | {"if", "when", "what", "where", "which", "who", "how", "why", "because", "that", "and", "so", "but", "or", "until", "whether", "while", "as",
                   "before", "since", "unless", "than", "once"}
_YOU_DID = {"gave", "sent", "said", "told", "asked", "rang", "called", "wrote", "got", "made", "took", "put", "booked", "ordered", "changed", "use", "open", "close"}


def _swapped(t: list) -> list:
    """The caller's words in the receptionist's mouth: I -> you, and you -> we or us."""
    if not set(t) & set(_SWAP):
        return t
    out = []
    for i, w in enumerate(t):
        prev, nxt = t[i - 1] if i else "", t[i + 1] if i + 1 < len(t) else ""
        if w == "you" and prev != "thank":
            w = "we" if not prev or prev in _THEN_WE - {"need", "want"} or nxt in _AUX | _YOU_DID else "us"
        out.append(_SWAP.get(w) or _PLACE.get(w) or w)
    return out


def _is_done(text: str) -> bool:
    """The caller has nothing else: "no", "no thanks", "that's all", "thanks, bye"."""
    t, seen = text.strip(), False
    while t:
        m = _CLOSER.match(t)
        if m and not t.startswith("all right"):     # "All right" [block] "can I ask…" has not said goodbye
            seen, t = True, t[m.end():]
            continue
        m = _FILLER.match(t)
        if not m:
            return False
        t = t[m.end():]
    return seen


def _is_bare_closing(text: str) -> bool:
    """A closing of one small word ("No.", "Okay."): the likeliest to be the start of more."""
    t = text.split()
    return bool(t) and all(w in _BARE for w in t) and len(t) == 1


_LEADS = {"yes", "yeah", "yep", "yup", "sure", "actually", "oh", "and", "also", "please", "no", "wait", "sorry", "well"}
# The caller announces a request without making it yet: the receptionist says "go ahead".
# A late "Yes, it is." to the read-back, landing after "Anything else?": a confirmation, not a
# request (live 21.12: "You asked: it is. I've noted that").
_CONFIRM_ONLY = re.compile(r"^(?:it is|it was|that was|it is correct|it is right|that is|that's|that's right|that is right|"
                           r"that's correct|that is correct|that's it|correct|right|exactly|mhm)$")
_OPENER_ONLY = re.compile(
    r"^(?:(?:there is|there's|there was|i have|i've got|i had|just)\s+)?"
    r"(?:one more thing|one other thing|one more|one thing|something else|another thing|"
    r"a question|another question|one more question|a quick question)$"
    r"|^(?:can|could|may) i ask(?: you)?(?: something| a question| one more thing)?$")


_OPENER_THEN = re.compile(
    r"^(?:(?:there is|there's|there was|i have|i've got|i had|just)\s+)?"
    r"(?:one more thing|one other thing|one more question|one thing|something else|another thing|"
    r"another question|a quick question|a question)\s+")


_COURTESY = {"please", "thanks", "thank", "you", "very", "much", "so"}


# "I also have a cough", "I'm on my own": told, not asked, so it is not said back as "You asked: …". Whatever the
# lists in care.py miss is among these, and a person's own trouble is never read out to them as a request.
_STATES = re.compile(r"(?:(?:and|also|so|but|well|look|sorry|yes|yeah|no|oh|actually|honestly) )*"
                     r"(?:i'm|i've|i'll|im|ive|my|they'd|they'll|everyone|nobody|nothing's|i (?:am|feel|think|can't|won't|will|might|wish|hate|keep|took|tried)) ")
_ASKS = re.compile(r"\b(?:i need|i want|i wanted|i'd like|i would like|i'd love|i was (?:hoping|wondering)|i'm (?:hoping|wondering|calling|ringing|looking|trying|after|just calling|just ringing|due)|i have a question|"
                   r"can|could|would|will you|do you|does|is there|are there|please|order|book|cancel|change|collect|deliver\w*|refill|prescription|appointment|check|send|ask)\b")


# Somebody does or is something in it: "It'll all be quiet soon", not "some paracetamol".
_TELLS = re.compile(r"\b(?:(?:i|you|he|she|it|we|they|that|there)(?:'m|'ve|'ll|'d|'re|'s)?|im|ive|everyone|everybody|nobody|no one|nothing|everything)\b")


def _is_statement(text: str) -> bool:
    return bool(_STATES.match(text)) and not _ASKS.search(text)


def _late_tail(text: str) -> bool:
    """The end of an answer already taken: "please", "you", "that's right, thank you". It asks for
    nothing, and read back as a request it tells the caller their thanks was noted."""
    t = text.split()
    n = len(t)
    while t and t[-1] in _COURTESY:
        t = t[:-1]
    return not t or (len(t) < n and (t in (["is"], ["was"]) or bool(_CONFIRM_ONLY.match(" ".join(t)))))


REQUEST_WORDS = 16               # as much of a request as is read back
_THEN_BYE = re.compile(r"\s+no(?: (?:that's|that is) (?:all|everything|it)| (?:thanks|thank you))\b.*$")   # "…delivered? No, that's all."


def _as_request(text: str) -> str:
    """The caller's request in the receptionist's mouth: "can I have it delivered to my
    flat" -> "can you have it delivered to your flat". "" when no request has been made
    yet: a bare "yes", "actually, one more thing", "can I ask something"."""
    t = text.split()
    while t and t[0] in _LEADS:
        t = t[1:]
    if not t or _OPENER_ONLY.match(" ".join(t)) or _CONFIRM_ONLY.match(" ".join(t)):
        return ""
    # "one more thing, can it be in the morning": the announcement is not part of what was asked
    t = _OPENER_THEN.sub("", " ".join(t)).split()
    while t and t[0] in _LEADS:
        t = t[1:]
    if not t:
        return ""
    t = _THEN_BYE.sub("", " ".join(t)).split() or t
    words = _swapped(t[:REQUEST_WORDS])
    req = re.sub(r"\byou (was|am)\b", lambda m: "you were" if m.group(1) == "was" else "you are", " ".join(words))
    return req if not check_wording(req) else "something you need"


_NO = {"no", "nope", "nah", "wrong", "not"}
_YES = {"yes", "yeah", "yep", "yup", "correct", "right", "exactly", "mhm"}
# "That's wrong.", "It isn't.", "That's not my birthday.": taken as a yes, they confirmed the wrong date.
_REFUSES = re.compile(r"\b(?:wrong|incorrect|isn't|wasn't|(?:that's|that is|it's|it is|is|was) not)\b")


def _is_no(text: str) -> bool:
    t = text.split()
    return bool(t) and (t[0] in _NO or t[-1] == "no" or (t[0] not in _YES and bool(_REFUSES.search(text))))


def _is_yes(text: str) -> bool:
    t = text.split()
    return bool(t) and (t[0] in _YES or text.startswith(("that's right", "that is right", "that's it", "it is")))


def _after_no(text: str) -> str:
    """What follows the "no": "no, it's eighty five" -> "eighty five"."""
    t = text.split()
    if t and t[0] in ("oh", "o"):
        t = t[1:]                      # "Oh, it's wrong.": a sound, not the nought of a year
    while t and (t[0] in _NO or t[0] in DATE_LEAD_INS - {"yes", "yeah", "okay", "ok", "sure"}):
        t = t[1:]
    return " ".join(t)


_BIRTH = re.compile(r"\b(?:birth|born|birthday|dob)\b")
_TOLD = re.compile(r"\b(?:my|the) (?:full )?(?:name is|name's|names)\s+"
                   r"(?!(?:wrong|not|on|spelled|spelt|missing|misspelled|different|still|a|in|under)\b)(.+)")
_NAME_ENDS = re.compile(r"\s*\b(?:and|date|born|birth|birthday|dob|the|i|i'd|i'm|i've|my|sorry|calling|from|please|\d\S*)\b.*")


def given_name(text: str) -> Optional[str]:
    """The name in "… my name is Daniel Harper, I'd like …"; None when none was said that plainly.
    `text` is collapsed. "This is …" is left out: it opens a reason as often as a name."""
    m = _TOLD.search(text)
    return (_NAME_ENDS.sub("", spelled_name(m.group(1))).strip().title() or None) if m else None


def _name_from(text: str) -> str:
    text = re.sub(r"^(?:(?:um|uh|er|oh) )*(?:and|also|plus) (?=\w)", "", text)          # "And it's Sam Lee."
    text = re.sub(r"^for (?=\w+ \w+$)(?!my |his |her |our |the )", "", text)              # "For Omar Haddad."
    t = re.sub(r"^(?:(?:um|uh|er|yes|yeah|yep|sure|okay|ok|hi|hello|sorry|oh|so|well)\s+)*(?:(?:it's for|it is for|that's for|that is for|that's|that is|it's|it is|(?:my|the) (?:full |last |first )?(?:name|surname)(?:'s| is|s)|i'm|i am|this is|name's|surname's)\s+)", "", text)
    t = re.sub(r"(?: (?:speaking|please|here|thanks|thank you|mate|love))+$", "", t)
    return spelled_name(t.strip()).title()


def spelled_name(text: str) -> str:
    """The name as spelled, when part of it was: "harper h a r p e r" -> "harper";
    "daniel p e a r s o n" -> "daniel pearson"; "daniel pearsen p e a r s o n" -> "daniel
    pearson" (the letters correct what the recogniser heard). Else `text` as it was."""
    toks = text.split()
    span = spelled_span(toks)
    if not span:
        return " ".join(toks[:letters_at_end(toks)]) if spelling_cut(toks) else text      # "lee l e"
    word = "".join(toks[span[0]:span[1]])
    before, after = toks[:span[0]], toks[span[1]:]
    if says_again(toks, *span):
        return " ".join(before + after)                    # "sam lee s a m l e e", "o'brien o b r i e n"
    first = before[-2] if len(before) > 1 else ""
    if first and word.startswith(first) and word[len(first):][:1] == before[-1][0]:
        before, word = before[:-1], word[len(first):]      # "daniel harpur d a n i e l h a r p e r"
    elif before and before[-1][0] == word[0]:
        before = before[:-1]
    return " ".join(before + [word] + after)
