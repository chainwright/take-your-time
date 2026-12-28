"""What the receptionist says got done, from what the caller rang for.

Until 27.12 each built-in call had one ending. "I need to cancel my appointment" was told "I've got you
down for ten forty tomorrow", and "my dad passed away, it's about his account" was told a new card was
on its way. A named ending is used only when the words plainly ask for it. Everything else gets one that
is true of any request: it has been passed on. A wrong ending is worse than a plain one.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, Optional

from .care import mentions_harm
from .normalize import FILLERS, collapse, tokens


@dataclass(frozen=True)
class Outcome:
    done: str
    busy: str      # the brisker receptionist's
    task: str      # the debrief's words for it
    us: str = ""   # the done line for a +1 caller, where a word changes
    us_task: str = ""


PASSED_ON = Outcome("Thank you. I've passed that on, and someone will get back to you today.",
                    "Passed that on. Someone will get back to you today.", "you got your request through")
OUTCOMES: Dict[str, Dict[str, Outcome]] = {
    "doctor": {
        "cancel": Outcome("That's cancelled for you.", "That's cancelled.", "you cancelled your appointment"),
        "move": Outcome("I've moved you to ten forty tomorrow with Doctor Shah.", "Moved to ten forty tomorrow, Doctor Shah.", "you moved your appointment"),
        "meds": Outcome("That's gone through. It'll be at the pharmacy on Thursday after two.", "Gone through. At the pharmacy Thursday after two.",
                        "you ordered your repeat prescription", us_task="you ordered your prescription refill"),
        "other": PASSED_ON},
    "pharmacy": {
        "cancel": Outcome("That's cancelled for you.", "That's cancelled.", "you cancelled your order"),
        "ready": Outcome("Yes, that's ready. You can collect it any time before six.", "It's ready. Any time before six.", "you asked about your prescription",
                         us="Yes, that's ready. You can pick it up any time before six."),
        "other": PASSED_ON},
    "bank": {
        "other": Outcome("Thanks, you're verified. I've passed that on, and someone will get back to you today.",
                         "You're verified. Passed on, someone will get back to you today.", "you got through security and got your request through")},
}

_APPT = r"(?:appointments?|slots?|check-?ups?|physicals?|bookings?)"
_CANCEL = re.compile(r"\bcancel(?:l?ed|l?ing)?\b")
_MOVE = re.compile(r"\b(?:reschedul\w*|rearrang\w*|postpone\w*)\b"
                   rf"|\b(?:move|change|swap|push|switch|shift|bring forward)\b(?: \w+){{0,3}} {_APPT}\b"
                   rf"|\b{_APPT}\b(?: \w+){{0,8}} (?:move|change|swap|push|switch|shift) (?:it|that|this)\b(?! (?:to|over to) (?:the|a) (?:phone|telephone|video))")
_MEDS = r"(?:prescriptions?|scripts?|refills?|repeats?|medications?|medicines?|meds|tablets?|pills?|inhalers?|patches|cream|drops|insulin|antibiotics)"
_GET = r"(?:order\w*|re-?order\w*|refill\w*|renew\w*|request|need|needs|want|get|like|after|have|put (?:in|through)|send|running (?:out|low)|run out|almost out|nearly out)"
_ORDER = re.compile(rf"\b{_GET}\b(?: \w+){{0,6}} {_MEDS}\b|\brefill\b|\brepeat prescription\b|\b{_MEDS}\b(?: \w+){{0,3}} (?:refilled|renewed|again|please)\b")
# There is a prescription in it, and it is not an order for one.
_NOT_ORDER = re.compile(rf"\b(?:don't|do not|get rid of|old|ready|wrong|review|question|advice|transfer\w*|instead|charge|cost|costs|price|pay|side effects?|safe|mix\w*|missing|"
                        rf"(?:has|have|had|did|is|are|was|were|isn't|hasn't|haven't|why|when|what|how|which|if)\b(?: \w+){{0,4}} {_MEDS}|{_MEDS}(?: \w+){{0,3}} (?:is|are|was|were|has|have|hasn't|isn't|card)|"
                        rf"(?:sick|fit|doctor's) note|letter|results?|test|tests|blood ?work|referral|bill|insurance|appointment|yesterday|last week|already|still)\b")
_BOOK = re.compile(rf"\b(?:book|make|schedule|arrange|need|want|like|get|have (?:you )?(?:got )?|see if|after|for|is there|are there|any chance of)\b(?: \w+){{0,3}} "
                   rf"(?:an?|another|any|the next|the first|the earliest|a new|urgent|emergency)\b(?: \w+){{0,2}} {_APPT}\b"
                   r"|\b(?:need|like|want|wanted|have|hoping|able|get|can i|could i|possible) (?:to )?(?:be seen|see|come in|speak to|talk to)(?: (?:and )?see)?\b(?: (?:a|an|the|my|someone|somebody|anyone|dr|doctor|gp|nurse|by))"
                   r"|\b(?:need|like|want|hoping|get) (?:to )?(?:be seen|book in)\b|\b(?:look|looked) at\b|\bget in to see\b")
_HAS_ONE = re.compile(rf"\b(?:i|i've|we|we've|he|she|he's|she's|has|had|have|my \w+'s|my \w+ has) (?:already )?(?:have |had |got |has )?(?:an?|my|the) (?:\w+ )?{_APPT}\b"
                      rf"|\b(?:my|his|her|our|the) (?:\w+ ){{0,2}}{_APPT}\b|\b{_APPT} (?:on|at|tomorrow|today|yesterday|is|was)\b")
_ASKS_SOMETHING_ELSE = re.compile(r"\b(?:results?|bill|insurance|register\w*|referral|note|letter|form|forms|records|what time|how much|how long|do i need|complain\w*|charge\w*|open|close|closing|directions|parking|prescriptions?|"
                                  r"refills?|inhaler|copay|vaccin\w*|mortgage|on behalf)\b")
_READY = re.compile(rf"\b(?:is|are|if|whether|see if|says|said|text|has|have)\b(?: \w+){{0,6}} (?:ready|come in|in yet|arrived|done yet)\b|\bready (?:yet|to (?:collect|pick up|be collected|be picked up)|for (?:collection|pick ?up))\b"
                    rf"|\b(?:collect|pick up|picking up|collecting)\b(?: \w+){{0,3}} {_MEDS}\b")
_NOT_READY = re.compile(r"\b(?:also|next|wrong|short|instead|transfer\w*|cancel\w*|order|refill|again|more|flu|covid|jab|shot|open|close|how much|how long|cost)\b")
_CARD = re.compile(r"\b(?:new|replacement|another|replace|replaced) (?:\w+ ){0,3}(?:card|cards)\b"
                   r"|\b(?:lost|lose|losing|stolen|broken|broke|damaged|snapped|cracked|swallowed|stole|find|replace|missing|expired|expires|order)\b(?: \w+){0,4} (?:card|cards)\b"
                   r"|\b(?:card|cards)(?:'s| is| was| has| has been| got| been| are| were| have been)? (?:\w+ )?(?:lost|stolen|missing|broken|gone|damaged|snapped|cracked|swallowed|expired|expiring)\b")
_NOT_CARD = re.compile(r"\b(?:activat\w*|pin|declin\w*|charge\w*|transaction|limit|balance|statement|got my new|have my new|received|came|arrived|fraud|dispute|payment|loan|mortgage|appointment|account closed|"
                       r"application|apply|fee|fees|business)\b")
_DEFAULT_WORDS = {"doctor": {"appointment", "checkup", "appointments"}, "pharmacy": {"prescription", "prescriptions", "refill", "repeat", "order", "my"}, "bank": {"card", "order"}}
_SMALL = {"please", "a", "an", "the", "for", "i", "i'd", "like", "need", "want", "just", "to", "it's", "its", "new", "hi", "hello", "morning", "thanks", "thank", "you",
          "doctor's", "book", "make", "get", "good", "afternoon", "yes", "yeah", "calling", "ringing", "i'm", "im"} | set(FILLERS)
_NAME_ONLY = re.compile(r"^(?:(?:hi|hello|hey|good|morning|afternoon|evening|yes|yeah|um|uh|er) )*(?:(?:it's|it is|this is|i'm|i am|my name is|my name's) (?!about|for|my|the|a|an|not|to|just|calling|ringing)(?:\w+ ){0,2}\w+)?$")
_TWO = re.compile(r"\b(?:and|also|plus|as well)\b")


def wants(place: str, said: str) -> Optional[str]:
    """Which ending: None for the call's own ("a new appointment", "a prescription", "a card"), else a key of OUTCOMES."""
    t = " ".join(w for w in tokens(collapse(said)) if w not in FILLERS)
    if not t or _NAME_ONLY.match(t):
        return None                        # nothing asked yet: the menu said what this call is
    if mentions_harm(said):
        return "other"
    left = set(t.split()) - _SMALL
    if left <= _DEFAULT_WORDS[place]:
        return None                        # "Appointment, please."
    kinds = []
    if place == "doctor":
        if _CANCEL.search(t):
            kinds.append("cancel")
        if _MOVE.search(t):
            kinds.append("move")
        if _ORDER.search(t) and not _NOT_ORDER.search(t):
            kinds.append("meds")
        if _BOOK.search(t) and not _HAS_ONE.search(t) and not _ASKS_SOMETHING_ELSE.search(t):
            kinds.append("book")
        if kinds == ["cancel"] and (_ASKS_SOMETHING_ELSE.search(t) or re.search(rf"\balso\b|\b{_MEDS}\b", t) or re.search(r"\b(?:book|instead|another|already|didn't|not cancel|don't cancel)\b", t)):
            return "other"
    elif place == "pharmacy":
        if _CANCEL.search(t):
            kinds.append("cancel")
        if _READY.search(t) and not _NOT_READY.search(t):
            kinds.append("ready")
        if _ORDER.search(t) and not _NOT_ORDER.search(t):
            kinds.append("order")
        if kinds == ["cancel"] and (_ORDER.search(_CANCEL.split(t, maxsplit=1)[-1]) and _TWO.search(t) or re.search(r"\b(?:why|who|already|didn't|not cancel|don't cancel|appointment|jab|shot)\b", t)):
            return "other"
    elif _CARD.search(t) and not _NOT_CARD.search(t):
        kinds.append("card")
    if len(kinds) != 1:
        return "other"                     # nothing plain, or two things at once
    return None if kinds[0] in ("book", "order", "card") else kinds[0]


def outcome(place: str, said: str) -> Optional[Outcome]:
    kind = wants(place, said) if place in OUTCOMES else None
    return OUTCOMES[place][kind] if kind else None
