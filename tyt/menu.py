"""Which practice call the caller asked for at the menu, in their own words.

Until 27.12 the first word from a list won: "The second one." rang the pharmacy ("one"), "Not the bank, the
doctor." rang the bank, "I don't know which one to pick." rang the pharmacy. A wrong call is worse than a
question, so a choice is taken only when the words make one: what is turned down is not chosen, the last of a
correction is, and a question, a "not sure" or two places at once choose nothing (the menu is said again).
A place that is none of the three ("my landlord, about the boiler") is the caller's own call, already described.
"""
from __future__ import annotations

import re
from typing import List, NamedTuple, Optional, Tuple

from .normalize import FILLERS, collapse, tokens

_STRONG = {
    "pharmacy": r"pharmac(?:y|ies|ist|ists|ist's|y's)|chemist(?:s|'s)?|drug ?store|drug store|walgreens|cvs|boots",
    "doctor": r"doctor(?:s|'s|s')?|docs?|doc's|g p|gp(?:s|'s)?|physicians?(?:'s)?|surgery|medical (?:one|practice|centre|center|office)|primary care(?: (?:provider|doctor))?|family practice|health centre|p(?:a)?ediatrician(?:'s)?",
    "bank": r"bank(?:s|'s)?|banking|building society|credit union|money one",
}
# These name a call only when nothing stronger does: "an appointment with my landlord" is the landlord.
_WEAK = {
    "pharmacy": r"prescriptions?|refills?|medicines?|medications?|meds|pills?|tablets|antibiotics",
    "doctor": r"appointment|check ?up|medical",
    "bank": r"(?:debit |bank )?card|overdraft|(?:checking|savings|current|bank) account",
}
_OWN_KEY = (r"(?:my|your|our) own(?: (?:call|one|thing))?|own (?:call|one)|(?:something|somewhere|anything) (?:else|different)|(?:ring|call|phone) someone else|make one up|a different (?:call|place)|"
            r"one of my own|not any of (?:those|these|them|the (?:first )?three)|(?:none|neither) of (?:those|these|them|the above)|describe it(?: myself)?|my own")
# Places people dread ringing that are none of the three.
_OWN_PLACE = (r"vet(?:s|'s)?|vets'|veterinar\w+|dentist(?:s|'s)?|dental \w+|orthodontist|landlord(?:'s)?|landlady|letting agents?|estate agents?|realtor|council|town hall|city hall|"
              r"optician(?:s|'s)?|optometrist|eye doctor|gym|insurance(?: company| people)?|insurers?|school(?:'s)?|nursery|daycare|college|university|boss|manager|employer|office manager|"
              r"interview|recruiter|job ?cent(?:re|er)|benefits office|dmv|dvla|hmrc|irs|tax office|social security|passport office|embassy|garage|mechanic|plumber|electrician|locksmith|builder|roofer|"
              r"restaurant|takeaway|takeout|pizza|hotel|airline|airport|travel agents?|train (?:company|station)|taxi|cab|hairdresser(?:s|'s)?|hair salon|salon|barber(?:s|'s)?|nail \w+|library|"
              r"solicitors?|lawyers?|attorney|courts?|(?:gas|electric|electricity|energy|water|power|phone|cable|internet|broadband|utility) (?:company|board|people|supplier|provider|bill)|broadband|"
              r"customer (?:service|services|support)|post office|delivery company|courier|hospital|physio\w*|therapist|counsellor|counselor|midwife|housing (?:office|association|authority)|storage \w+|"
              r"car (?:dealer|dealership|rental|hire)|cinema|theatre|florist|bakery|church|police station")
_RING = r"(?:ring|ringing|call|calling|phone|phoning|contact|speak to|speaking to|talk to)"
# "I have to phone my brother in law": any call at all, named after the verb.
_RINGS = rf"(?:need|have|got|want|like|wanted|trying|going|practi[sc]e|practi[sc]ing|about) (?:to )?(?:practi[sc]e )?{_RING} (?:up )?(?:my|the|a|an|this) (?!practice\b|call\b|one\b|line\b)\w+"

# "I've got to cancel my internet": a call, though no place is named.
_DOES = r"(?:need|have|got) to (?:cancel|complain|order|report|chase|sort out|change|return|query|book) (?:about )?(?:my|the|a|an|some) \w+"

_NTH = {"first": "pharmacy", "1st": "pharmacy", "second": "doctor", "2nd": "doctor", "third": "bank", "3rd": "bank",
        "fourth": "own", "4th": "own", "last": "own", "final": "own"}
_NUM = {"one": "pharmacy", "1": "pharmacy", "two": "doctor", "2": "doctor", "too": "doctor", "three": "bank", "3": "bank", "four": "own", "4": "own"}
_HEARD_AS = {"won": "pharmacy", "to": "doctor", "too": "doctor", "tree": "bank", "free": "bank", "for": "own", "fore": "own"}
_NAMES_A_NUMBER = {"number", "numbers", "option", "press", "pressing", "choice", "choose", "pick", "say", "said", "do", "try", "take", "with", "for", "it's", "be", "make", "yes", "yeah", "please", "okay", "ok", "two", "2", "three", "3", "four", "4",
                   "just", "hi", "hello", "hey", "i'll", "have", "um", "want", "then", "actually", "sorry", "no", "meant", "mean", "maybe", "think", "probably", "wait", "and", "well", "so", "alright", "right"}
_AFTER_A_NUMBER = {"please", "thanks", "thank", "then", "i", "maybe", "actually", "sorry", "no", "yes", "yeah", "love", "dear", "if", "for", "the", "my", "your", "now", "again", "today", "wait", "pharmacy", "doctor", "bank", "oh", "and", "or", "it's", "two", "2", "three", "3", "four", "4"}

_NEG = re.compile(r"(?:not|nor|neither|except|without|instead of|rather than|anything but|don't (?:really )?(?:think i )?(?:want|need|like|fancy)(?: to)?(?: do| try| ring| call)?|"
                  r"(?:won't|can't|wouldn't|couldn't) (?:do|face|try|want)|rather not(?: do| try)?|no to|skip|forget|never mind|never|enough of|sick of)$")
_LINK = {"the", "my", "a", "an", "or", "and", "one", "do", "to", "ring", "call", "even", "really", "either", "nor", "with", "that", "your"}
_FIX = re.compile(r"\b(?:no|nope|sorry|actually|scratch that|make (?:it|that)|i meant|i mean|wait|hang on|hold on|instead|rather|on second thoughts?|changed? my mind|let's (?:do|go|try)|go with|i'll (?:do|take|go|have|try)|it's|but)\b")

_ASKS = re.compile(
    r"\b(?:which (?:one|call|of|would|is|do|should)\b(?! i (?:want|need|'d) is)|what (?:do(?:es)?|did|is|are|was|were|happens|would|should|kind|sort|if|about)\b|what's|whats|how (?:long|does|do|many|much|is|are|about we)|"
    r"why (?:do|is|are)|who (?:am|are|is)|where (?:am|is|are)|do (?:i|you) (?:have|need|want|get|do|record|keep)|does (?:the|it|that|this|a)|is (?:it|this|that|there) (?!ok|okay|all right|alright|possible)|are (?:you|there|these|they)|"
    r"will (?:it|they|you|someone|this)|(?:can|could|would|will) you (?:please |just |maybe )?(?:repeat|say|tell|explain|go (?:over|through|back|slower)|speak|slow|hold|wait|remind|read|list|give me a|run)|"
    r"(?:can|could|may) (?:i|we) (?:please |just |maybe )?(?:hear|listen|think|ask|get back|wait)|was that|is the \w+ one|"
    r"(?:mean|meant) by|come again|say (?:that|it|them) again|again\?|"
    r"(?:didn't|did not|couldn't|can't|don't) (?:quite |really )?(?:catch|hear|get what|understand|follow)|breaking up|missed (?:that|it|the|what|number)|"
    r"(?:can't|cannot|couldn't|haven't|not) (?:really )?(?:decide\w*|choose|chosen|made up)|undecided|(?:not (?:quite |really )?sure|don't know|dunno|no idea|wondering|unsure) (?:which|what|if|whether|how|about)|"
    r"(?:let me|need to|have to|i'll) think|(?:one|a|just a|half a) (?:moment|minute|second|sec|mo|tick)|two (?:seconds|minutes|ticks)|bear with me|whichever|any of them|either (?:one|of)|you (?:pick|choose|decide)|don't mind which|surprise me|not (?:really )?sure i (?:want|need)|last time)\b")
_ASKS_FOR_IT = re.compile(r"\b(?:is (?:it|that) (?:ok|okay|all right|alright|possible)|if (?:it|that)'s|(?:can|could|may|shall) (?:i|we) (?:please |maybe |just )?(?:do|try|have|practi[sc]e|go|start|ring|call|take|get))\b")
_PLACED = re.compile(r"\bones? (?:that's )?(?:just )?(?:before|after|between|next to|above|below|opposite)\b|\b(?:middle|other)(?: \w+)? (?:ones?|two|three)\b|\bmiddle of\b|\bbefore (?:your|my) own\b|\bother one\b")      # "the one before the bank"


_LETS_GO = re.compile(r"(?:^| )(?:no |actually |wait |sorry )*(?:hold on|hang on|wait|no actually|not that)$")


class Choice(NamedTuple):
    key: Optional[str]        # pharmacy, doctor, bank, own, or None
    described: bool = False   # own, and the words already say who is to be rung


class _Said(NamedTuple):
    at: int
    end: int
    key: str
    weight: int               # 3 a place, or its number; 2 "something else"; 1 a word that only leans to one; 0 a thing to do
    place: bool = False


def _find(t: str) -> List[_Said]:
    out: List[_Said] = []

    def add(rx, key, weight, place=False):
        for m in re.finditer(rf"\b(?:{rx})(?![\w'])", t):
            if not any(o.at < m.end() and m.start() < o.end for o in out):
                out.append(_Said(m.start(), m.end(), key, weight, place))
    add(_OWN_KEY, "own", 2)
    add(_OWN_PLACE, "own", 3, True)
    for k, rx in _STRONG.items():
        add(rx, k, 3)
    add(_RINGS, "own", 2, True)
    for k, rx in _WEAK.items():
        add(rx, k, 1)
    add(_DOES, "own", 0, True)
    ws = [(m.group(), m.start(), m.end()) for m in re.finditer(r"\S+", t)]
    for i, (w, a, b) in enumerate(ws):
        prev, nxt = ws[i - 1][0] if i else "", ws[i + 1][0] if i + 1 < len(ws) else ""
        if w in _NTH and prev not in ("a", "one", "my", "every", "just", "at") and nxt not in ("time", "times", "call", "thoughts", "thought", "two", "three", "week", "night", "year", "month", "thing", "of", "name") \
                and not (w == "first" and prev != "the") and (nxt in ("one", "option", "choice") or prev in ("the", "") or not nxt):
            out.append(_Said(a, b, _NTH[w], 3))
        elif prev == "number" and w in _HEARD_AS:
            out.append(_Said(a, b, _HEARD_AS[w], 3))        # "Number for.", as the recogniser may write it
        elif w in _NUM and (not prev or prev in _NAMES_A_NUMBER) and (not nxt or nxt in _AFTER_A_NUMBER) and not (w == "too" and prev) and (prev, w) != ("no", "one"):
            out.append(_Said(a, b, _NUM[w], 3))
    return sorted(out)


def _turned_down(t: str, found: List[_Said]) -> List[bool]:
    """Which of the named ones the caller turned down: "not the bank or the doctor"."""
    out: List[bool] = []
    for i, f in enumerate(found):
        lead = t[:f.at].split()
        while lead and lead[-1] in _LINK - {"or", "and", "nor"}:
            lead.pop()
        down = bool(_NEG.search(" ".join(t[:f.at].split()))) or bool(_NEG.search(" ".join(lead)))
        if not down and i and out[-1]:
            between = t[found[i - 1].end:f.at].split()
            down = bool(between) and between[0] in ("or", "nor", "and") and set(between) <= _LINK
        out.append(down)
    return out


def choose(said: str) -> Choice:
    t = " ".join(w for w in tokens(collapse(said or "")) if w not in FILLERS)
    if not t:
        return Choice(None)
    found = _find(t)
    down = _turned_down(t, found)
    kept = [f for f, d in zip(found, down) if not d]
    if not kept or _ASKS.search(t) and not _ASKS_FOR_IT.search(t):
        return Choice(None)
    if _PLACED.search(t) and not any(f.weight == 3 and f.key == "own" for f in kept):
        return Choice(None)
    if _LETS_GO.search(t[kept[-1].end:]):
        return Choice(None)                        # "The second… no, actually, hold on."
    best = max(f.weight for f in kept)
    top = [f for f in kept if f.weight == best]
    if len({f.key for f in top}) > 1:
        # "Pharmacy, no, make it the bank": the last one, when the words between take the first back.
        last = top[-1]
        before = [f for f in top if f.key != last.key][-1]
        if not _FIX.search(t[before.end:last.at]):
            return Choice(None)
        top = [last]
    key = top[-1].key
    return Choice(key, key == "own" and any(f.place for f in kept if f.key == "own"))


_CLINICAL = re.compile(r"\b(?:dent\w+|orthodontist|hospital|midwife|physio\w*|nurse)\b")


def names_another_place(said: str) -> bool:
    """A place that is none of the three, and not one of them named beside it."""
    t = " ".join(w for w in tokens(collapse(said or "")) if w not in FILLERS)
    found = _find(t)
    kept = [f for f, d in zip(found, _turned_down(t, found)) if not d and f.weight == 3]
    return bool(kept) and kept[0].place and not _CLINICAL.search(t[kept[0].at:kept[0].end])


def turned_down_only(said: str) -> bool:
    """"Not the bank" [block] "the doctor": what they do want is still to come."""
    t = " ".join(w for w in tokens(collapse(said or "")) if w not in FILLERS)
    found = _find(t)
    return bool(found) and all(_turned_down(t, found)) and not t[found[-1].end:].strip()


_TAKES_BACK = re.compile(r"^(?:oh |no |sorry |wait |actually |hang on |hold on |not |i meant |i mean |scratch that |make it |i said )+")


def corrected(said: str) -> Choice:
    """Right after the menu: "No, sorry, the doctor." Only words that open by taking the choice back."""
    t = " ".join(w for w in tokens(collapse(said or "")) if w not in FILLERS)
    return choose(said) if _TAKES_BACK.match(t) and len(t.split()) <= 12 else Choice(None)
