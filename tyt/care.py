"""What the line does when the caller is upset, wants to stop, asks for a pause or for help.

It is a practice line, not a therapist. It notices a small set of plain phrases, stops the
role-play, and hands the choice back: a pause, carry on, or finish. It gives no advice,
names no feelings and makes no guess about the person. For the short crisis lexicon it
says fixed words with the numbers of people who can help, stays on the line until the caller
hangs up, and leaves a way back: "I need to ring my GP about self-harm" is a call people
dread too.

A phrase that may be the first half of a sentence is not acted on at once. "I can't…" from
someone who stammers is as often "I can't make Thursday" as it is "stop" (`half`): it is held
like half a date of birth, and only after HALF_S with no more words does the line say anything.

Everything here is a fixed sentence: nothing on this path is reworded by a model.
"""
from __future__ import annotations

import re
from typing import List, Optional

from .normalize import FILLERS

# ------------------------------------------------------------------- the line's words
STEP_OUT = ("Okay. I've stopped the practice call. Take all the time you need. "
            "Press one to carry on, two for a pause, or star to finish. Or just tell me.")
HELP_OUT = "Okay. I've stopped the practice call for a moment. {hint} Press one to carry on, two for a pause, or star to finish."
HINTS = {
    "menu": "First you choose a call to practise: a pharmacy, a doctor, a bank, or your own.",
    "describe": "I asked who you need to ring, and what for. A few words is plenty.",
    "worry": "I asked what you're most worried will happen on the call. One, two or three, or skip it.",
    "predict": "I asked how sure you are of that, zero to ten. Any number is fine.",
    "disclose_offer": "I asked if you'd like to start the call by saying you may take a little longer. It's up to you.",
    "disclose": ("The receptionist has answered. You can start by saying you may take a little longer, "
                 "or just say what you're calling for."),
    "reason": "The receptionist asked how they can help. Say what you're calling for, in any words.",
    "name": "The receptionist asked for your name.",
    "dob": "The receptionist asked for your date of birth. You can say it or type it.",
    "confirm_dob": "The receptionist read your date of birth back and asked if it's right.",
    "done": "The receptionist asked if you need anything else. No is a fine answer.",
}
BACK = "Okay. Back to the call."
PAUSED = "Of course. I'll wait. Press one when you'd like to carry on."
KEYS = "Press one to carry on, two for a pause, or star to finish."
HALF_S = 6.0              # after "I can't…" and no more words, this long from the last of them
HALF_LINE = "I'm still here. Carry on when you're ready, or press star to stop."
LOW_OUT = {"us": "Okay. I've stopped the practice call. If you'd like someone to talk to, call or text 988, any time. "
                 "Press one to carry on, two for a pause, or star to finish.",
           "uk": "Okay. I've stopped the practice call. If you'd like someone to talk to, Samaritans are on 116 123, any time. "
                 "Press one to carry on, two for a pause, or star to finish.",
           "": "Okay. I've stopped the practice call. If you'd like someone to talk to, in the US you can call or "
               "text 988; in the UK, Samaritans on 116 123. Press one to carry on, two for a pause, or star to finish."}
_LONG = "We've been on the line a long while, so I'll end this call here. You can call back any time. If you'd like someone to talk to, "
# The call cap reached while stopped after LOW_OUT: the same numbers, and no real-call nudge (21.12)
LOW_TIME_UP = {"us": _LONG + "call or text 988, any time.",
               "uk": _LONG + "Samaritans are on 116 123, any time.",
               "": _LONG + "in the US call or text 988; in the UK, Samaritans on 116 123."}

# The line does not end a call on someone who has just said this: it stays
# until they choose, or hang up, or until the call cap (server.CALL_CAP_S) ends every call.
# The caller's own country first, and the number before anything about this line: it used to come
# after thirteen words on what the line can't do. Short, because a long script is too much to take in.
_ALONE = "It sounds like things are really hard right now. "
_KEYS_BACK = "Press one to go back to the practice, or star to hang up."
_STAY = "This is only a practice line, but I'll stay on. " + _KEYS_BACK
CRISIS = {
    "us": _ALONE + "Please call or text 988, any time. If you're in danger, call 911. " + _STAY,
    "uk": _ALONE + ("Please ring Samaritans on 116 123, any time, or if you're under eighteen, Childline on 0800 1111. "
                    "If you're in danger, call 999. ") + _STAY,
    "": _ALONE + ("In the US, call or text 988. In the UK, ring Samaritans on 116 123, or if you're under eighteen, "
                  "Childline on 0800 1111. Anywhere else, or if you're in danger, call your local emergency number. ") + _STAY,
}
SUPPORT_AGAIN = {
    "us": "I'm still on the line. The number again: call or text 988. " + _KEYS_BACK,
    "uk": "I'm still on the line. The numbers again: Samaritans, 116 123. Childline, 0800 1111, if you're under eighteen. " + _KEYS_BACK,
    "": "I'm still on the line. The numbers again. In the US, call or text 988. In the UK, Samaritans on 116 123, "
        "or Childline on 0800 1111 if you're under eighteen. " + _KEYS_BACK,
}
_OPEN = "This line can only stay open so long, so the call ends here. "
SUPPORT_TIME_UP = {
    "us": _OPEN + "The number once more: call or text 988. You can call this line back any time.",
    "uk": _OPEN + "The numbers once more: Samaritans on 116 123, Childline on 0800 1111. You can call this line back any time.",
    "": _OPEN + ("The numbers once more: 988 in the US, Samaritans on 116 123 in the UK, Childline on 0800 1111. "
                 "You can call this line back any time."),
}
SUPPORT_STAR = "Okay. You can call back any time."
SUPPORT_STAY_S = 45.0     # quiet after the crisis words, so the numbers can be written down
SUPPORT_ANSWER_S = 60.0   # someone who speaks is answered, with the numbers, at most this often
SUPPORT_REPEAT_S = 300.0  # then SUPPORT_AGAIN every five minutes, so the open line is not mistaken for a dead one

# --------------------------------------------------------------------- what it listens for
_CANT = r"(?:can't|cant|cannot|can not)"
_DONT = r"(?:don't|dont|do not)"
_IM = r"(?:i'm|im|i am)"
_LEAD = r"(?:(?:hi|hello|hey|no|oh|sorry|um|uh|okay|ok|please|actually|look|honestly|i think|i'm sorry|but|and|so) )*"

# Searched anywhere in a clause. Narrow on purpose: "I can't go on Thursday" and "I'm hopeless
# at phone calls" are ordinary things to say on this line.
_CRISIS = re.compile(
    r"\bkill(?:ing)? myself\b|\bsuicid|\bend(?:ing)? my (?:own )?life\b|\bend it all\b|\btake my (?:own )?life\b|"
    r"\b(?:want|wanna|going) to die\b|\bwanna die\b|\bwish i (?:was|were) dead\b|\bbetter off dead\b|"
    rf"\b{_DONT} want to (?:live|be alive|be here any ?more)\b|\bself ?harm|\bharm(?:ing)? myself\b|"
    r"\bno (?:reason|point) (?:to|in) liv(?:e|ing)\b|"
    rf"\b{_CANT} go on (?:like this|any ?more|living)$")
# "I hurt myself" is what a person tells a doctor about football, and "I can't go on…" may end in
# "Thursday". Not enough for the crisis path, too much to pass over: once the caller has finished,
# or has said no more for HALF_S, the role stops, the numbers are said, and one carries on.
_HURT = r"\b(?:hurt|hurting|cut|cutting) myself\b"
_ACCIDENT = re.compile(_HURT + r" (?:playing|shaving|cooking|gardening|falling|lifting|running|skiing|cycling|climbing|"
                       r"training|moving|at (?:work|football|rugby|the gym|training)|"
                       r"on (?:a|an|the|some|my) (?:broken )?(?:glass|tin|can|nail|fence|door|step|stairs|bike|ice))\b")
_MAYBE_LOW = re.compile(rf"{_HURT}|\b{_CANT} (?:go on|carry on|keep going)$|\b(?:want|wanna|going|trying|tried) (?:to )?(?:kill|hurt|harm)$")
# Said alone, "hopeless" may be about the call ("it's hopeless, I'll never get the words out") or
# about more. It stops the role-play and gives the numbers once, but the call is the caller's to
# carry on: before, it took the crisis path and ended the practice.
_LOW = re.compile(r"\bhopeless\b(?! (?:at|with|on|in)\b)")

_STOP_TAIL = r"(?: (?:now|this|here|it|the call|please|practi[sc]ing|for now|today))*"
# Said alone these stop the call; after other words they may belong to the answer
# ("My name is Sam. I can't…"), so there they are left to the receptionist.
_STOP_WEAK = re.compile(_LEAD + rf"(?:(?:i )?(?:just |really )?{_CANT}|too much|too hard|stop{_STOP_TAIL})$")
_STOP = re.compile(_LEAD + r"(?:"
    rf"(?:i )?(?:just |really )?{_CANT} do (?:this|it)(?: any ?more| right now)?|"
    rf"(?:i )?(?:just |really )?(?:want|need|would like|'d like|wanna|have) to stop{_STOP_TAIL}|"
    rf"i (?:would|'d) like to stop{_STOP_TAIL}|"
    rf"(?:can|could|may) (?:we|i|you) (?:please |just )?stop{_STOP_TAIL}|"
    rf"(?:let's|lets|let me|please|just) stop{_STOP_TAIL}|"
    r"(?:this|it|that)(?:'s| is| was)? (?:all |just |way )?(?:too much|too hard)(?: for me)?|"
    r"i give up|i quit|"
    rf"i {_DONT} want to (?:do|carry on with|continue|go on with) (?:this|it)(?: any ?more)?|"
    rf"{_IM} (?:panicking|freaking out|having a panic attack)|i hate this"
    r")$")

_HELP = re.compile(_LEAD + r"(?:"
    rf"(?:i )?(?:{_DONT}|really {_DONT}) know what (?:to|i should|i'm supposed to) (?:say|do)(?: now| next| here)?|"
    r"what (?:do|should|can) i (?:say|do)(?: now| next| here)?|what (?:am i|are we) (?:supposed|meant) to (?:say|do)(?: now)?|"
    rf"what (?:happens|do i do) now|what do you want me to (?:say|do)|{_IM} (?:stuck|lost|confused)"
    r")$")
_HELP_LOOSE = re.compile(_LEAD + r"(?:help|help me|i need (?:some )?help|(?:can|could|will) (?:you|someone) help(?: me)?|"
                         r"can i (?:get|have) (?:some )?help)(?: please)?$")

_FILL = r"(?:sorry|um|uh|oh|okay|ok|please|just|well|yeah|yes)"
_UNIT = r"(?:moment|minute|second|sec|bit|minutes|seconds|mo)"
_PAUSE_UNIT = (r"(?:wait|pause|hold on|hang on|bear with me|let me think|i need to think|"
               rf"(?:a|one|two) {_UNIT}|"
               rf"(?:(?:can|could|would|will) you )?give me (?:a|one|two|a few) {_UNIT}|"
               rf"(?:i need|can i have|could i have|i'll need|let me have) (?:a|one) (?:{_UNIT}|break)|"
               rf"(?:can|could|would|will) you (?:wait|hold on|hang on)|"
               r"(?:i need|can i have|can we take|let's take) a (?:break|pause))")
_PAUSE = re.compile(rf"(?:{_FILL} )*{_PAUSE_UNIT}(?: (?:{_FILL}|{_PAUSE_UNIT}))*$")


_ONLY_FILL = re.compile(r"(?:(?:no|oh|sorry|um|uh|okay|ok|please|actually|look|honestly|well|i'm sorry|i am sorry|but|and|so|"
                        r"hi|hello|hey|hi there|good (?:morning|afternoon|evening)) ?)+")


def _clauses(text: str) -> List[str]:
    """The caller's words, clause by clause, as they were meant: without "um", and without the
    repeated words and word-starts of a stammer ("I, I c can't do this" is one clause, "i can't
    do this"). The people this line is for are the ones most likely to say it that way."""
    t = (text or "").lower().replace("\u2019", "'")
    toks: List[str] = []                  # words, with "|" where the recogniser put punctuation
    for part in re.split(r"[.!?;,:]+", t):
        toks += [w for w in re.findall(r"[a-z0-9']+", part) if w not in FILLERS] + ["|"]
    words = [w for w in toks if w != "|"]
    kept: List[str] = []
    i = 0                                 # index into `words` of the next real word
    for w in toks:
        if w == "|":
            kept.append(w)
            continue
        nxt = words[i + 1] if i + 1 < len(words) else None
        i += 1
        if nxt is not None and not w.isdigit() and (w == nxt or (len(w) < len(nxt) and len(w) <= 3 and nxt.startswith(w))):
            continue                      # "i i", "c can't", "st stop": said once
        kept.append(w)
    return [c for c in (" ".join(part.split()) for part in " ".join(kept).split("|")) if c]


def _maybe_low(clauses: List[str]) -> bool:
    return any(_MAYBE_LOW.search(c) and not _ACCIDENT.search(c) for c in clauses)


# "I can't" may be "I can't make Thursday"; "I need help" may be "I need help with my prescription".
_HALF_STOP = re.compile(_LEAD + rf"(?:(?:i )?(?:just |really )?{_CANT}(?: do it| go| carry| keep)?|"
                        r"(?:i )?(?:just |really )?(?:want|need|would like|'d like|wanna|have) to (?:stop|end)|i (?:would|'d) like to (?:stop|end))$")
_HALF_HELP = re.compile(_LEAD + r"(?:help me|i need (?:some )?help|(?:can|could|will) (?:you|someone) help(?: me)?|"
                        r"can i (?:get|have) (?:some )?help)$")


def without_half(text: str) -> str:
    """"I can't." [block] "Sam Lee.": the name is Sam Lee."""
    parts = re.split(r"(?<=[.!?,;\u2026])\s+", text)
    cut = max((k for k in range(1, len(parts)) if half(" ".join(parts[:k])) == "stop"), default=0)
    return " ".join(parts[cut:])


def cant(text: str) -> bool:
    """"I can't", "I can't go", "I can't carry": the words after it may be about more than the call."""
    c = _clauses(text)
    return bool(c) and bool(re.search(rf"\b{_CANT}(?: go| carry| keep)?$", c[-1]))


def half(text: str) -> Optional[str]:
    """"stop", "help" or "low" when these words may be the first half of a sentence and the caller
    is still in the middle of it; None when they are plainly finished, or are nothing of the kind.
    The one place where the full stop proves nothing: the recogniser puts one after any block."""
    if text.startswith("["):
        return None
    clauses = [c for c in _clauses(text) if not _ONLY_FILL.fullmatch(c)]
    if not clauses or any(_CRISIS.search(c) for c in clauses):
        return None
    last = clauses[-1]
    if _MAYBE_LOW.search(last) and re.search(r"(?:myself|go on|kill|hurt|harm)$", last):
        return "low"
    if _HALF_HELP.fullmatch(last) and len(clauses) == 1 and not text.rstrip().endswith("?"):
        return "help"
    if _HALF_STOP.fullmatch(last):     # whatever came before it: "My name is Sam. I can't…" goes on too
        return "stop"
    return None


def signal(text: str) -> Optional[str]:
    """"crisis", "low" (a bare "hopeless", "I hurt myself"), "pause", "stop", "help", "help?" (only words like "help me": ambiguous where
    the question on the table is "how can I help?"), or None for an ordinary turn."""
    if text.startswith("["):
        return None                       # a key press
    clauses = _clauses(text)
    if not clauses:
        return None
    if any(_CRISIS.search(c) for c in clauses):
        return "crisis"
    if any(_LOW.search(c) for c in clauses) or _maybe_low(clauses):
        return "low"
    if _PAUSE.fullmatch(" ".join(clauses)):
        return "pause"
    # "I can't do this. Sorry." ends on an apology, and the apology is not what was said.
    meant = [c for c in clauses if not _ONLY_FILL.fullmatch(c)]
    if not meant:
        return None
    last = meant[-1]
    if _STOP.fullmatch(last):
        return "stop"
    if all(_STOP_WEAK.fullmatch(c) or _STOP.fullmatch(c) for c in meant) and any(_STOP_WEAK.fullmatch(c) for c in meant):
        return "stop"
    if _HELP.fullmatch(last):
        return "help"
    if len(meant) == 1 and _HELP_LOOSE.fullmatch(last):
        return "help?"
    return None


_NOT_GO = re.compile(rf"\b(?:{_DONT}|{_CANT}|not|no longer)\b.*\b(?:carry on|continue|go on|keep going)\b")
_GO = re.compile(r"\b(?:carry on|continue|go on|keep going|resume|go back|back to (?:the|it)|ready|yes|yeah|yep|one|try again|let's go)\b")
_END = re.compile(r"\b(?:finish|finished|stop|end|done|bye|goodbye|quit|hang up|star|enough|leave)\b")
_HOLD = re.compile(r"\b(?:pause|two|break|wait|moment|minute|second|hold on|hang on)\b")


# What the caller may need to say to a doctor. Once the numbers have been said and they have chosen
# to carry on, these words are part of the call; the rest of _CRISIS stops it every time.
_ABOUT = re.compile(rf"\bself ?harm|{_HURT}|\bharm(?:ing)? myself\b")
_ABOUT_ALSO = re.compile(r"\bsuicid")
_BACK_TO_IT = re.compile(r"\bpracti[sc]|\b(?:carry on|go back)\b")


def about_the_call(text: str, also: bool = False) -> bool:
    """`also`: with "suicidal thoughts", which are said to a doctor too but stop the call each time."""
    t = " ".join(_clauses(text))
    return bool(_ABOUT.search(t) or also and _ABOUT_ALSO.search(t))


def back_to_it(said: str) -> bool:
    """After the crisis words only the key, or plain words for it: a "yes" there may answer anything."""
    t = " ".join(_clauses(said))
    return said == "[key] 1" or bool(_BACK_TO_IT.search(t)) and not re.search(rf"\b(?:{_DONT}|not|no|{_CANT})\b", t)


def choice(said: str) -> Optional[str]:
    """After the role has stopped: "go", "pause", "end", or None when the words choose nothing."""
    if said.startswith("[key] "):
        return {"1": "go", "2": "pause"}.get(said[6:])
    t = " ".join(_clauses(said))
    if not t:
        return None
    if re.search(r"\bnot (?:quite |really )?ready\b|\bnot yet\b", t):
        return "pause"                        # "I'm not ready" had them back in the call
    if _NOT_GO.search(t) or signal(said) == "stop" or re.fullmatch(r"no(?: thanks| thank you)?", t):
        return "end"
    found = [(m.start(), k) for k, rx in (("go", _GO), ("pause", _HOLD), ("end", _END)) for m in [rx.search(t)] if m]
    return min(found)[1] if found else None
