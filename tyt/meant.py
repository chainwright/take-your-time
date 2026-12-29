"""What an answer comes to, where its first word points the other way.

"No, I did it! Can you believe it?" was taken for "not yet"; "No worries, fire away" for a goodbye; "No, wait,
actually yes" for a no; "It's not them hanging up, it's my own name" for the fear of being hung up on. `settle`
rewrites the words so that the plain rules read them right; the others answer one question each, or say None,
and then the line asks.
"""
from __future__ import annotations

import re
from typing import Optional

from .normalize import FILLERS, collapse, tokens

_JUST_SAYING = re.compile(r"\bno (?:problems?(?: at all)?|worries|trouble(?: at all)?|word of a lie|joke|doubt|kidding|question(?: about it)?|bother|lie|lies|surprise|big deal|harm(?: in (?:trying|it|that))?|rush|stopping me|need to stop)\b|\bnever mind(?: that)?\b")
_WHO = r"(?:i|it|they|that|she|he|we|you)"
_NOT_NOT = re.compile(r"\b(?:didn't|did not) not\b|\b(?:can't|couldn't|wouldn't) say i haven't\b")
_NOT_SAY_NOT = re.compile(rf"\b(?:wouldn't|can't|couldn't|not going to|won't) (?:say|claim|tell you) (?:that )?({_WHO}) (?:didn't|did not)\b")
_NOT_SAY = re.compile(rf"\b(?:wouldn't|can't|couldn't) (?:say|claim) (?:that )?({_WHO}) did\b")
_WAIT = r"(?:wait|hang on|hold on|sorry|actually|i mean|well|scratch that|no wait|let me think)"
_TURN = re.compile(rf"^(?:.*?\b)?(?:yes|yeah|yep|no|nope|nah)\b(?: \w+){{0,2}}? (?:{_WAIT} )+(?:{_WAIT} )*(?=(?:yes|yeah|yep|no|nope|nah|(?:i|it|they|she|he) (?:did|didn't))\b)")
_YEAH_NO = re.compile(r"^(?:well |oh |so )*(?:yes|yeah|yep)(?: well| but)? (?=(?:no|nope|nah)\b)")
_NO_YEAH = re.compile(r"^(?:well |oh |so )*(?:no|nah|nope) (?=(?:yes|yeah|yep)\b)")
_BUT_DID = re.compile(rf"^.*\bbut (?:then |actually |yes |in the end )*({_WHO} (?:\w+ )?(?:did|didn't|did not)(?: (?:it|that|manage|get|make|didn't i)\b.*)?)$")
_NO_I_DID = re.compile(rf"^(?:well |oh )*(?:no|nope|nah) (?=(?:i|they|she|he|it) (?:actually |really |totally |definitely )?did\b(?! not\b))")


# "Is this a robot?", "Are you a real person?": what the line is, never left to the model that plays the receptionist.
_REAL = r"(?:(?:real|actual|live|proper|genuine) )"
_THING = (rf"(?:(?:a |an |the |some )?(?:real |actual |live |talking )?(?:robot|robots|bot|chatbot|machine|computer|ai|artificial intelligence|computer voice|answering machine|recording|"
          rf"human|human being|person)|automated|(?:just )?recorded voice|(?:a |an )?{_REAL}(?:someone|somebody|voice|receptionist))")
_LEAD = r"(?:(?:sorry|oh|and|but|so|um|uh|er|well|hang on|wait|hello|hi|okay|ok|excuse me|no|just checking|can i ask|may i ask|hey) )*"
_TAIL = r"(?: (?:or (?:what|not|something|anything)|at all|then|please|though|sorry|by the way|here|there|right now|on the line|aren't you|isn't it|right|am i|i'm (?:talking|speaking) to))*"
_ASKS_AI = re.compile(rf"{_LEAD}(?:(?:are you|is this|is that|is it|you're|you are|this is|am i (?:talking|speaking|chatting) (?:to|with)|have i got|did i get) (?:just |even |actually |really |only |still |like )*"
                      rf"{_THING}(?: or (?:just |actually )?{_THING})?|(?:can|could|may) i (?:please )?(?:talk|speak) (?:to|with) (?:a |an )?(?:{_REAL}(?:person|human|human being|someone|somebody)|human|human being)|"
                      rf"is there (?:a |an )?(?:{_REAL}(?:person|human)|human|person) (?:there|here|on the line|on this line)){_TAIL}")
_ASKS_RECORDED = re.compile(rf"{_LEAD}(?:(?:is|are) (?:this|this call|the call|it|you|we|my voice|my call) (?:being |getting |all )?(?:recorded|recording|recording (?:this|me|it|the call|this call))|"
                            rf"(?:do|will|are) you (?:going to )?(?:record|keep) (?:this|me|it|calls|my voice|the call|this call|what i say)|is (?:anyone|anybody|someone|somebody) (?:else )?listening(?: in| to this)?){_TAIL}")


def _begun_again(t: str) -> str:
    """"are you a, are you a robot": a start said again after a block counts once."""
    at = [m.start() for m in re.finditer(r"\b(?:are you|is this|is it|is that|am i|can i|do you)\b", t)]
    if len(at) > 1:
        first, last = t[at[0]:at[-1]].split(), t[at[-1]:]
        if set(first) <= set(last.split()) | FILLERS:
            return t[:at[0]] + last
    return t


_ASK_BEGUN = re.compile(rf"{_LEAD}(?:are you|is this|is that|am i|am i (?:talking|speaking)(?: to| with)?|can i (?:talk|speak)(?: to| with)?|is there)(?: (?:a|an|just|even))?(?: (?:real|actual|live))?")


def question_begun(said: str) -> bool:
    """"Are you" [block] "a robot?": a question to the line has begun, and it is nobody's name."""
    return bool(_ASK_BEGUN.fullmatch(_begun_again(" ".join(tokens(collapse(said))))))


def about_the_line(said: str) -> tuple:
    """("ai" | "recorded" | None, what else was said). One sentence of the turn has to be the question and nothing more."""
    if said.startswith("["):
        return None, said
    parts = [s for s in re.split(r"(?<=[.?!])\s+", re.sub(r"\b([Aa])\.\s?([Ii])\b\.?", "AI", said).strip()) if s]
    for whole in ([" ".join(parts)] if len(parts) > 1 else []) + parts:
        t = _begun_again(" ".join(tokens(collapse(whole))))
        kind = "ai" if _ASKS_AI.fullmatch(t) else "recorded" if _ASKS_RECORDED.fullmatch(t) else None
        if kind:
            rest = "" if len(whole) >= len(" ".join(parts)) else " ".join(x for x in parts if x is not whole)
            return kind, "" if re.fullmatch(_LEAD, " ".join(tokens(rest)) + " ") else rest
    return None, said


def words(said: str) -> str:
    return " ".join(w for w in tokens(collapse(said)) if w not in FILLERS)


_ABOUT_ME = re.compile(r"\bi(?:'m| am| feel)(?: \w+)? (?:a (?:little )?bit|a little|kind of|kinda|sort of|slightly|half) \w+")   # "Yes. I'm a bit surprised, actually."
_SURE_BUT = re.compile(r"\bi (?:guess|think|suppose|believe) (?=(?:i|they|it|she|he) did\b)|^pretty much (?=(?:yes|yeah|yep)\b)")
_NOWHERE = re.compile(r"\b(?:never|not|nowhere|didn't) (?:even |come |came |anywhere )*(?:near|close)\b")


def settle(s: str) -> str:
    s = _SURE_BUT.sub("", _ABOUT_ME.sub("", _JUST_SAYING.sub("", s)))
    s = re.sub(r"\s+", " ", _NOWHERE.sub("not at all", s)).strip()
    s = re.sub(r"\b(?:didn't|did not|never) (?:chicken(?:ed)? out|bottle(?:d)? it)\b", "did it", s)
    s = _NOT_NOT.sub("i did", s)
    s = _NOT_SAY_NOT.sub(r"\1 did", s)
    s = _NOT_SAY.sub(r"no \1 didn't", s)
    s = _TURN.sub("", s)
    s = _YEAH_NO.sub("", s)
    s = _NO_YEAH.sub("", s)
    m = _BUT_DID.match(s)
    if m:
        s = m.group(1)
    return _NO_I_DID.sub("yes ", s)


_VERDICT = re.compile(r"(?:(?:and|so|but|then|oh|well|actually|okay|ok|sorry|wait|i mean|definitely|um|make that|let's say|say) )*(yes|yeah|yep|yup|no|nope|nah|star|one|two|1|2)(?: (?:please|thanks|thank you|then|definitely|i did|i didn't|it did|it didn't|they did|they didn't|not really|sorry|one|yes|no))*")


def last_word(said: str) -> Optional[str]:
    """The last plain yes or no, when an earlier one was taken back: "Star… no, sorry, one." None when there was one only."""
    found = []
    for c in re.split(r"[.,;:!?\u2026]+|\bbut\b", said):
        m = _VERDICT.fullmatch(words(c))
        if m:
            found.append({"yes": "yes", "yeah": "yes", "yep": "yes", "yup": "yes", "one": "yes", "1": "yes"}.get(m.group(1), "no"))
    return found[-1] if len(set(found)) > 1 else None


def both(s: str) -> bool:
    return bool(re.match(r"(?:well |so |oh )*(?:yes|yeah) and no\b", s))


# "Did you still say what you rang for?": said it, in words that are not yes or no.
_SAID = re.compile(r"\bi (?:just |still |finally |eventually |actually )?(?:said|told (?:them|her|him)|got)\b (?:\w+ ){0,3}?(?:it all|it out|it in|it across|it|every\w*|all|the lot|my message|the message|what i|exactly|the whole)\b|\bmessage got (?:across|through)\b|\bgot (?:my|the) (?:message|point) across\b")
_UNSAID = re.compile(r"\b(?:bottled it|chickened out|punted|gave up|froze|hung up (?:first|before)|never (?:actually |really |even )?(?:did|got|said|managed|asked|came out)|came out wrong|stayed in my head)\b")


def said_it(s: str) -> Optional[str]:
    if _UNSAID.search(s):
        return "no"
    m = _SAID.search(s)
    if m and not re.search(r"\b(?:no|not|never|\w+n't|half|some|most|part|bit|wrong|nearly|almost)\b", re.split(r"\b(?:but|and|though)\b", s[:m.start()])[-1] + " " + m.group()):
        return "yes"
    return None


# "Did you make the real call?"
_ALMOST = re.compile(r"\b(?:not|hasn't|didn't) happen(?:ed)?\b|\bnot (?:quite|really|exactly|as such|that one|today)\b|\b(?:almost|nearly)\b|\bjust not\b|\b(?:chickened out|bottled it|keep putting it off|putting it off|hung up before|put it (?:back )?down|froze|still need to|still got to|"
                     r"(?:next|this coming) \w+|tomorrow|going to|gonna|planning to|will do|i'll)\b")
_DID_RING = re.compile(r"\bi (?:actually |really |finally |totally |just )?(?:rang|called|phoned|made (?:it|the call)|did it|did ring|did call|did$)\b|\b(?:it|that) (?:was|wasn't|went) (?:\w+ ){0,3}?(?:bad|fine|okay|ok|well|good|great|better|easy|easier|worse|awful|hard|terrible|horrible|alright)\b|\b(?:it happened|it's done|got it done)\b|\b(?:receptionist|lady|woman|man|person|doctor|nurse|she|he|they) (?:was|were) (?:\w+ ){0,2}(?:lovely|nice|kind|great|patient|rude|short|horrible|friendly)\b|\b(?:followed through|got through it)\b|^wasn't as bad\b|\ball sorted\b|\bgot it sorted\b")


def rang(s: str) -> Optional[str]:
    """"yes", "not_yet", "ask" (words that settle nothing), or None: read on."""
    if both(s) or re.search(r"^(?:yes |yeah )?about that\b", s):
        return "ask"
    s = re.sub(r"\b(?:didn't|did not|never) (?:chicken(?:ed)? out|bottle(?:d)? it)\b", "did it", s)
    if thinking(s) or re.search(r"^what (?:happens|if|was|do|does)\b|\bpractice (?:one|call)\b|\b(?:does|if) (?:that|it) counts?\b", s):
        return "ask"
    tail = re.split(r"\bbut (?:then )?", s)[-1]
    if tail != s and _DID_RING.search(tail) and not _ALMOST.search(tail) and not re.search(r"\b(?:not|never|\w+n't)\b", tail):
        return "yes"
    if _ALMOST.search(s):
        return "not_yet"
    m = _DID_RING.search(s)
    if m and not re.search(r"\b(?:no|not|never|\w+n't|if|before|when|until|once)\b", re.sub(r"\bnever thought\b.*?\b(?=i\b)|\b(?:it|that) wasn't\b", "", s[:m.end()])):
        return "yes"
    return None


# "Want the same call again?"
_GO = re.compile(r"\b(?:go ahead|fire away|bring it on|hit me|let's (?:do|go|try|have)|one more|once more|why not|go on then|i'm (?:game|up for)|(?:good|ready|happy) to go|not done yet|run it back|(?:don't|daft to|silly to|not going to|can't) stop)\b")
_ENOUGH = re.compile(r"\b(?:head(?:ing)? (?:out|off)|get(?:ting)? off|call it a (?:day|night)|leave it (?:there|at that|here)|had my fill|(?:one|once|that|that's|it's|is|was|plenty|quite) (?:was |is )?(?:quite |more than |plenty |about )*enough|i'm (?:good(?! to go)|tired|beat|knackered|exhausted|wiped|spent)|"
                     r"(?:some )?other time|another (?:day|time)|not (?:for me|tonight|tonight thanks|up to it|right now)|wrap (?:it|this) up|log off|done in|(?:was|is|that's|been) plenty|bail|hang up)\b")
_NO_GO = re.compile(r"\b(?:not|don't|can't|won't|rather not|never)\b(?: \w+){0,3} (?:go ahead|let's|one more|once more|again|another)\b|\bone more (?:thing|question|second)\b|\bbefore i\b|\?$")


def again(s: str) -> Optional[str]:
    if both(s):
        return "ask"
    if _ENOUGH.search(s) or re.match(r"(?:no|nope|nah)\b", s):
        return "no"
    if _GO.search(s) and not _NO_GO.search(s):
        return "yes"
    if s.endswith("?") or re.match(r"(?:okay|ok|alright|one|1)\b", s) and len(s.split()) > 5 or re.search(r"\bis (?:the|this|that|it)\b.*\b(?:harder|longer|worse|different)\b", s):
        return "ask"
    return None


# "What are you most worried will happen?": a kind that is named to be ruled out is not the worry.
_NOT_THIS = re.compile(r"\b(?:not|isn't|never|ain't)(?: (?:so much|really|that|too|just|even|particularly|as|actually|the))*(?: (?:worried|bothered|fussed|scared|afraid|concerned|about|that|them|they|if|they'll|i|think|by|of|my|own|their|getting|being))*$|"
                       r"\b(?:don't|didn't|wouldn't) (?:really |even )?(?:care|mind)(?: (?:if|about|that|them|they|when|being))*$")
# "They won't hang up", "they can hang up all they like", "I'll hang up on them": but "I won't get my name out" is the worry itself.
_WILL_NOT = re.compile(r"\b(?:won't|don't|wouldn't|doesn't)(?: \w+){0,2}$|\b(?:can|could)$|\bi(?:'ll|'d|'m going to| will| might)(?: \w+){0,4}$")
_BACK_AT_YOU = re.compile(r"^(?:sorry |wait |hang on |hold on |okay |well |but |so )*(?:what do you mean|what does|what's the|can (?:i|you)|could (?:i|you)|do (?:i|you)|does (?:it|this|that)|is (?:this|it|that|there)|are (?:you|these|they)|which one|who|how (?:do|long|many)|why (?:do|are)|say (?:that|those|them) again|what (?:were|was|is) (?:number|the))\b")
_WONT_SAY = re.compile(r"\b(?:hash|pound|skip|pass)\b|\b(?:don't|do not|rather not|not going to|prefer not to|won't) (?:want to |wanna |really want to )?(?:say|answer|talk about|get into|go into|think about)\b|"
                       r"\b(?:nothing (?:really|much|comes to mind|in particular|specific)|can't think of (?:anything|one)|not (?:fussed|bothered|worried)(?: (?:about|by) (?:it|any of (?:it|them|that)|anything|much))?$|not worried (?:today|really|to be honest)|"
                       r"not fussed next|no worries|feeling (?:alright|all right|okay|fine|good)|move on|crack on|next(?: question)?$|i'm (?:good|fine|okay)$|(?:let's|just) (?:get on with it|start|go)$)")


def ruled_out(kind: str, s: str, at: int, end: int) -> bool:
    """The words at at:end name a worry only to say it is not that."""
    before = s[:at].rstrip()
    if re.match(r"(?:'s| is| isn't| hanging up)?(?: not| never| isn't)? (?:the|a|my|really the) (?:problem|issue|worry)\b", s[end:]) and re.search(r"not|never|isn't", s[end:end + 14]):
        return True
    return bool(_NOT_THIS.search(before)) or kind == "hang_up" and bool(_WILL_NOT.search(before)) or bool(re.match(r" (?:all they (?:like|want)|i (?:can|could) (?:live|cope|deal) with|(?:is|would be) fine|doesn't bother|i don't mind)", s[end:]))


def asks_back(said: str, s: str) -> bool:
    return bool(_BACK_AT_YOU.match(s)) and ("?" in said or len(s.split()) <= 8)


# "How sure, zero to ten?": a number named only to be ruled out, asked about, or that is a stretch of time.
_NO_NUMBER = re.compile(r"\b(?:not|isn't|wouldn't (?:say|call it|go)|don't (?:say|think)|never)(?: (?:it's|that's|it|that|quite|exactly|really|as high as|as low as|even|at|a|an))* (?:\d+|zero|one|two|three|four|five|six|seven|eight|nine|ten)\b(?!.*\b(?:more like|maybe|say|it's|probably|but)\b)|"
                        r"\bwhat (?:does|is|was|do|did)\b|\bno way (?:it's|that's|it is)\b|\bcan't (?:really )?put (?:one|a number)\b|\bis (?:it )?(?:zero|ten|\d+)\b|\bwhich (?:way|end)\b|\b(?:just shy of|shy of|short of|below|under|minus|after|do you mean|in two minds|not saying)\b|\b(?:no idea|i don't know|not sure)$")
_TIME = re.compile(r"\b(?:that|this|which|put|another|first|last|hard|tough|easy|good) one\b|\bone(?= (?:of|on)\b)|\b(?:one|two|a|1|2) (?:secs?|seconds?|moments?|minutes?|mo|ticks?)\b")
_ALL_OF_IT = re.compile(r"\b(?:one |a |1 )?hundred(?: percent)?\b|\b100(?: percent)?\b")


def no_number(s: str) -> bool:
    return bool(_NO_NUMBER.search(s))


def plain_number(s: str) -> str:
    s = re.sub(r"\b(\w+) (?:out of|outta|outa) (?:ten|10)\b", r"\1", s)
    return _TIME.sub(" ", s) if re.search(r"\bnot (?:a |one )?hundred\b", s) else _ALL_OF_IT.sub("ten", _TIME.sub(" ", s))


_THINKING = re.compile(r"\b(?:let me (?:have a )?think|good question|could be any|not sure which|can't (?:decide|choose|pick)|need to think|hold on|hang on|give me a (?:sec|second|minute|moment))\b")


def thinking(s: str) -> bool:
    return bool(_THINKING.search(s))


def wont_say(s: str) -> bool:
    return bool(_WONT_SAY.search(s))
