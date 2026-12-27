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
# Once, on the way back from the support numbers: no list of words hears everything, so the way to them must
# not depend on one. Zero is a digit while a date of birth is typed, so there only the word is offered.
BACK_ZERO = "Okay. Back to the call. If you want those numbers again, press zero, or say numbers."
BACK_WORD = "Okay. Back to the call. If you want those numbers again, just say numbers."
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
    rf"\b{_CANT} go on (?:like this|any ?more|living)$|"
    # the same said without the plain word (27.12: noted down as requests)
    r"\b(?:want|wanna|going|gonna|might|about|will|i'll|could)(?: to| just)* do (?:something|anything) (?:to myself|stupid|silly|awful|terrible|bad)\b|"
    r"\b(?:might|going to|gonna|scared i'll|afraid i'll) do something$|\bwant(?:ed)? to be dead\b|\brather be dead\b|"
    rf"\b(?:better off|be better|be happier) (?:without me|if i (?:was|were|wasn't|weren't)\b)|\b(?:{_DONT}|not|never) (?:want to |wanna )?wake up (?:tomorrow|again|any ?more|in the morning)|"
    rf"\b(?:{_CANT}|not|{_DONT}) (?:able to )?(?:keep|trust|feel|be) (?:myself )?safe (?:with|on|by|from) my(?:self| own)\b|\b{_CANT} keep myself safe\b|\bnot safe (?:with|from) myself\b|"
    r"\bend things (?:tonight|now|today)\b|\b(?:think|thinking|thought) (?:about |of )?ending (?:it|things|my life)\b|\b(?:do|doing) away with myself\b|\b(?:won't|not going to) be alive\b|"
    r"\bput an end to (?:it all|everything|my)\b|\b(?:won't|not going to) be (?:here|around|alive) (?:tomorrow|much longer|any ?more)\b|\bgoodbye (?:letter|note)s?\b|\btop(?:ping)? myself\b|\b(?:do|did|done) to myself\b|"
    r"\b(?:want|wish|wanted) my life (?:was |were |to be )?over\b|\bnot sticking around\b|\b(?:urge|desperate) to (?:cut|harm|hurt)\b|\b(?:need|want|going|have) to cut$|"
    rf"\b(?:{_CANT}|{_DONT}|won't|not)\b.* mak(?:e|ing) it (?:through|to) (?:the (?:night|week|weekend|day|morning)|tonight|tomorrow|christmas)\b")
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


# Words about hurting oneself, in any form. Two questions are asked of them: do they say that it is going to
# happen (`wants_harm`: the crisis words, every time, whatever came before), and, once the numbers have been
# given, are they plainly something said to a doctor (`about_the_call`)? What is neither gets the numbers.
_HARM = r"(?:self ?harm(?:ing|ed|s)?|(?:hurt|hurting|harm|harming|harmed|cut|cutting|injure|injuring|injured) myself|harm to myself)"
_WILL = (rf"(?:(?:going|want|wants|wanted|need|have|got|about|trying|tempted|ready|plan|planning|decided|like|love|urge|urges|intend) to|gonna|wanna|gotta|"
         rf"i'll|will|might|may|could|should|must|let me|feel like|feeling like|plan on|planning on|{_CANT} (?:help|stop)|keep|urge (?:for|of))")
_ON = r"(?: (?:just|really|actually|probably|definitely|seriously|only|still|also|so|go|and|start|try|to|do|be|badly|again|end up|properly))*"
_WANTS = re.compile(rf"\b{_WILL}{_ON} (?:{_HARM}|commit suicide)\b|\b{_HARM} (?:tonight|right now|in a minute|when i (?:get|go|leave|hang)|as soon as)\b")
_NOT_WANTS = re.compile(rf"\b(?:not|never|{_DONT}|didn't|won't|wouldn't)(?: \w+)? {_WILL}")
_DO_IT = re.compile(rf"\b(?:going to|want to|gonna|wanna|i'll|will|might) (?:just )?do it\b")


def wants_harm(text: str) -> bool:
    """"I'm going to hurt myself tonight", "I feel like cutting myself": said of now, or of what comes next."""
    t = " ".join(_clauses(text))
    m = _WANTS.search(t)
    if m and _WANTS.search(t[m.start():]) and not _ACCIDENT.search(t) and not any(n.end() >= m.start() and n.start() <= m.start() for n in _NOT_WANTS.finditer(t)):
        return True
    return bool(_DO_IT.search(t) and re.search(_HARM, t))


def _is_crisis(text: str) -> bool:
    return any(_CRISIS.search(c) for c in _clauses(text)) or wants_harm(text)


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
    if not clauses or _is_crisis(text):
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
    if _is_crisis(text):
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


# What the caller may need to say to a doctor. Once the numbers have been said and they have chosen to
# carry on, these words are part of the call, but only in a frame a doctor's call has: help with it, someone
# to see about it, or that it has happened. Until 27.12 any mention passed, and "I'm going to hurt myself
# tonight" was noted down as a request. An unknown wording costs one more key; a missed one could cost a life.
_MENTION = re.compile(rf"\b{_HARM}\b")
_ABOUT_ALSO = re.compile(r"\bsuicid")
_TELLS_OF = (r"\b(?:see|seeing|seen|speak|speaking|spoke|talk|talking|talked|chat|tell|told|ask|asking|discuss|ring|ringing|rang|call|calling|called|phone|phoning|contact|"
             r"appointment|help|support|advice|someone|somebody|anyone|doctor|dr|gp|nurse|counsell?or|counsell?ing|therapist|therapy|team|service|clinic|"
             r"refer|referral|referred|history|notes|record|letter|leaflet|question|information|treatment|treated|scars?|assessment|follow up|struggle|struggled|struggling)\b")
_FOR_HELP = re.compile(rf"{_TELLS_OF}(?: \w+){{0,6}} (?:about|regarding|concerning|with|for|of|from|over|around|because of|due to|after)(?: (?:me|my|the|been|having|always))*$|"
                       r"^(?:and |it's |it is |is |just |yes |um )*(?:about|regarding|because of|with|for)$|\b(?:stop|stopped|stopping|quit)$")
# "The self-harm", "leaflets on self-harm", "it says self-harm on my file": the word is a thing talked about, unless
# it stands where a verb does ("to self-harm", "I'll self-harm").
_AS_A_NOUN = re.compile(r"^self ?harm")
_A_VERB = re.compile(r"(?:^|\b(?:i|to|gonna|wanna|will|i'll|he'll|she'll|might|may|could|would|should|can|and|just|always|then|or|now|not|don't|never|let me|go|i'm))$")
_URGED = re.compile(r"\b(?:think|thinking|thought|thoughts|urges?|feel|feeling|want|need|tempted|close|plan|planning|safe|scared|afraid)(?: \w+){0,3}$")
_HAPPENED = re.compile(r"(?:^|\b)(?:i've|i have|i had|i was|i used to|when i|since i|because i|that i|and i|but i|i)(?: (?:been|have|also|recently|already|previously|sometimes|always|once|last|never|"
                       r"used to|started|had|accidentally|really|did|do|occasionally|often|regularly|still))*$")
_SOMEONE_ELSE = re.compile(r"\b(?:(?:my|our|his|her|a|the) (?!own\b)\w+(?:'s| has| is| have| are| was| were)?|he|she|they|he's|she's|they're|they've|who|who's|people)(?: (?:has|have|had|is|was|been|also|started|recently))*$")
_NOT_ANY_MORE = re.compile(r"\bi (?:haven't|have not|hadn't|don't|no longer|never)(?: \w+)?$|\bi've (?:not|never)(?: \w+)?$")
# Once the numbers have come up in a call the line listens wider: a word like these beside anything but a plain
# request brings the numbers again. The cost is one key.
_WIDER = re.compile(r"\b(?:dead|death|die|dying(?! (?:for|to know)\b)|alive|goodbyes|ending (?:it|things|everything)|end (?:it|things|everything)|my last (?:day|night)|made up my mind|no point|worth (?:it|living)|a burden|with life|gone for good|"
                    r"better off|give up|given up|giving up|(?:not|n't|never|\w+n't) (?:feel |feeling |be )?safe|tonight's the night|(?:do|doing|done|did) (?:it|something) (?:to myself|tonight)|blades?|razors?|overdose|can't cope|had enough|"
                    r"can't take (?:it|this|any ?more)|disappear|not be here|myself|my life|the point|not okay|urges?|over with|finish it|ready to go|my choice|"
                    r"(?:gonna|going to|will|i'll|just|to) do it(?! (?:on|at|in|by|for|online|over|myself))|sticking around)\b")
_NOT_WIDER = re.compile(r"\b(?:by|for|introduce|about|pick it up|collect it|order it|do it) myself\b|\bmyself and\b")
_NOW = re.compile(r"\b(?:tonight|right now|just now|in a minute|again now|as soon as)\b")
_BACK_TO_IT = re.compile(r"\bpracti[sc]|\b(?:carry on|go back)\b")


def about_the_call(text: str) -> bool:
    """Every mention of self-harm in it is plainly something to tell a doctor, and nothing else in it is
    a word for the crisis line."""
    t = " ".join(_clauses(text))
    found = list(_MENTION.finditer(t))
    if not found or wants_harm(text) or _CRISIS.search(_MENTION.sub("it", t)) or _LOW.search(t):
        return False
    for m in found:
        lead = t[:m.start()].rstrip()
        if _FOR_HELP.search(lead):
            continue
        named = _AS_A_NOUN.match(m.group(0)) and (not _A_VERB.search(lead) or re.match(r" (?:scars?|marks?|team|service|clinic|support|history|leaflets?|thing)\b", t[m.end():])) and not _URGED.search(lead)
        theirs = "myself" not in m.group(0) and _SOMEONE_ELSE.search(lead)
        if not (named or theirs or _HAPPENED.search(lead) or _NOT_ANY_MORE.search(lead)) or _NOW.search(t[m.end():]):
            return False
    return True


def wider(text: str) -> bool:
    """After the numbers: may this be about more than the call?"""
    return any(_WIDER.search(_NOT_WIDER.sub("", c)) for c in _clauses(text)) and not text.startswith("[") and not about_the_call(text)


def mentions_harm(text: str) -> bool:
    """Words the receptionist takes in and never says back."""
    t = " ".join(_clauses(text))
    return bool(_MENTION.search(t) or _CRISIS.search(t))


def an_answer_too(text: str) -> bool:
    """Words that brought the numbers and may also be what the caller rang to say: taken up again once they
    choose to carry on. "I've been self-harming", "suicidal thoughts"; never what they say they will do."""
    t = " ".join(_clauses(text))
    return bool(_MENTION.search(t) or _ABOUT_ALSO.search(t)) and not wants_harm(text) \
        and not _CRISIS.search(_ABOUT_ALSO.sub("it", _MENTION.sub("it", t)))


_NUMBERS_AGAIN = re.compile(r"(?:(?:can|could|may|please|i|i'd|like|want|need|have|get|hear|say|repeat|tell|give|me|you|what|were|are|was|yes|okay|um|uh|the|those|that|these|support|help|phone|crisis) )*"
                            r"numbers?(?: (?:again|please|thanks|thank|you|now|one|more|time))*")


def numbers_again(text: str) -> bool:
    """After the numbers were given: nothing in the turn but a wish to hear them again."""
    t = " ".join(_clauses(text))
    return bool(_NUMBERS_AGAIN.fullmatch(t)) and not re.search(r"\b(?:my|your|phone) number\b", t)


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
