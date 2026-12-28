"""Read stammered transcripts by meaning, not word by word.

Speech-to-text on stammered speech keeps repetitions ("my my my name"),
part-words ("Ja Ja James") and fillers. Repetitions raise word error rate the
most (Mujtaba et al., NAACL 2024), so a receptionist that takes the transcript
literally will ask people to repeat themselves, which is the exact thing that
makes these calls hard. This module turns a transcript into what the caller
meant, and tells the caller-facing logic when a fragment still looks unfinished.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from itertools import product
from typing import Iterable, List, Optional, Sequence, Tuple

FILLERS = {"um", "uh", "er", "erm", "uhm", "hmm", "mm", "ah", "eh"}

# A turn that ends on one of these is very likely cut off by a block.
TRAILING_INCOMPLETE = {
    "a", "an", "the", "my", "is", "it's", "its", "to", "for", "of", "and", "or",
    "but", "i", "i'm", "im", "on", "in", "at", "with", "from", "was",
    "be", "like", "need", "want", "would", "could", "can", "name", "birth",
    "date", "number", "account", "name's", "names", "called", "it's", "because", "so", "that", "this", "your",
}

# Request verbs that need what they act on: "I'd like to change" is not a request yet.
OBJECT_VERBS = {"move", "change", "book", "cancel", "reschedule", "rebook", "make", "order",
                "renew", "collect", "arrange", "report", "pay", "transfer", "update", "get", "pick"}
LONE_STARTS = {"any", "every", "some", "next"}   # not "early", "first": those answer a choice
WANT_WORDS = {"need", "want", "like", "wanted", "trying", "hoping", "calling", "going"}

ANSWER_OPENERS = {"yes", "yeah", "yep", "yup", "no", "nope", "sure", "correct", "right"}
ELLIPTIC_ENDINGS = {"is", "can", "would", "could", "was", "need", "want", "do", "am", "are", "did", "will", "have", "does"}
PRONOUN_SUBJECTS = {"i", "it", "you", "we", "they", "he", "she", "that", "this"}

# "Yes, it is." / "No, I can." end a short answer; "No, I need" does not.
SHORT_ANSWER_ENDINGS = {"is", "was", "can", "could", "would", "do", "did", "does", "am", "are", "will", "have"}
# "can you", "could I": a question that stopped after its first two words.
QUESTION_STARTS = {"can", "could", "would", "will", "do", "did", "does", "should", "may"}

WHOLE_BEFORE_THAT = {"was", "is", "repeat", "about", "do", "for", "mean", "what's", "whats", "spell", "catch",
                     "before", "after", "like", "with", "of", "than", "all", "did", "see", "exactly"}

# Words a sentence does not stop on, by kind (bench/half_sentences.py counts what gets past them).
# "There's…", "I've…", "they'd…": the verb is still to come.
OPEN_CONTRACTIONS = {"i've", "i'd", "i'll", "we've", "we'd", "we'll", "we're", "you've", "you'd", "you'll", "you're",
                     "they've", "they'd", "they'll", "they're", "he's", "he'd", "he'll", "she's", "she'd", "she'll",
                     "there's", "what's", "where's", "who's", "it'd", "it'll"}
OPEN_WORDS = {"if", "whether", "whose", "since", "until", "than", "into", "onto", "between", "during", "our", "their",
              "every", "another", "has", "are", "were", "been", "tell"}
# "I'm calling about…" is open; "what it's about" and "about?" are not.
ASKING = {"what", "which", "when", "where", "who", "how", "why"}
KNOWING = {"know", "sure", "say", "remember", "sorry", "so", "no", "forget", "forgot"}      # "I don't know when."
# A subject and its verb end a sentence only when an earlier clause has already said the rest:
# "that's all I have", "I think it is", "if I can". "And then I have…" has said nothing yet.
SAID_ALREADY = {"all", "what", "that", "that's", "whatever", "everything", "anything", "think", "hope", "guess", "suppose",
                "believe", "wish", "know", "as", "than", "one", "where", "how", "who", "said", "soon", "more", "like"}
NEEDS_OBJECT = {"have", "need", "want", "wanted", "got", "should", "would", "will", "could", "can", "were", "has"}
SUBJECTS = PRONOUN_SUBJECTS | {"i've", "we've", "you've", "they've", "he's", "she's"}
LINKING = {"if", "whether", "and", "but", "so", "because", "what", "when", "that", "said", "which", "where", "while"}
OWN_NOUNS = {"name", "birth", "date", "number", "account", "names"}     # "my date of birth…" waits for it

UNITS = {
    "zero": 0, "oh": 0, "o": 0, "nought": 0, "one": 1, "two": 2, "three": 3,
    "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19,
}
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
        "seventy": 70, "eighty": 80, "ninety": 90}
ORDINALS = {
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6,
    "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10, "eleventh": 11,
    "twelfth": 12, "thirteenth": 13, "fourteenth": 14, "fifteenth": 15,
    "sixteenth": 16, "seventeenth": 17, "eighteenth": 18, "nineteenth": 19,
    "twentieth": 20, "thirtieth": 30,
}
MONTHS = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3,
    "april": 4, "apr": 4, "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7,
    "august": 8, "aug": 8, "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12,
    "dec": 12,
}

_TOKEN = re.compile(r"[a-z0-9']+")


_YEAR_APOSTROPHE = re.compile(r"(?<![a-z0-9])'(?=\d)")


def tokens(text: str) -> List[str]:
    # "'85": the recogniser writes a year's end said after a long block with an apostrophe; as a
    # token it read as a cut-off sound and the line held the turn for good (self-call gap20, 21.12)
    text = _YEAR_APOSTROPHE.sub("", text.lower().replace("-", " "))
    return _TOKEN.findall(text)


SPELLED_MIN = 3   # letters in a row, and different letters among them, that make a spelling


def spelled_span(toks: Sequence[str]) -> Optional[Tuple[int, int]]:
    """Where a word is spelled out letter by letter ("h a r p e r", "l l o y d"): (start, end)
    of the last such run, or None. A stammer on one sound repeats one or two letters
    ("p p p", "t h"); a spelling has at least three different ones. Receptionists ask callers
    to spell names, and spelling is a way round a block on the whole word."""
    best = None
    i = 0
    while i < len(toks):
        if len(toks[i]) == 1 and toks[i].isalpha():
            j = i
            while j < len(toks) and len(toks[j]) == 1 and toks[j].isalpha():
                j += 1
            if j - i >= SPELLED_MIN and len(set(toks[i:j])) >= SPELLED_MIN or j - i > 1 and says_again(toks, i, j):
                best = (i, j)
            i = j
        else:
            i += 1
    return best


def says_again(toks: Sequence[str], i: int, j: int) -> int:
    """How many words right before the letters toks[i:j] they spell: "lee l e e" 1, "sam lee s a m l e e" 2,
    else 0. Two different letters are enough then: Lee, Anna and Bob have no more."""
    word = "".join(toks[i:j])
    return next((k for k in range(1, min(i, 4) + 1) if "".join(toks[i - k:i]).replace("'", "") == word), 0)


def letters_at_end(toks: Sequence[str]) -> int:
    """Where the run of single letters that ends the words begins (len(toks): there is none)."""
    i = len(toks)
    while i and len(toks[i - 1]) == 1 and toks[i - 1].isalpha():
        i -= 1
    return i


def spelling_cut(toks: Sequence[str]) -> bool:
    """The word was said and its spelling has only begun: "harper h a r p", "lee l"."""
    i = letters_at_end(toks)
    word = "".join(toks[i:])
    return bool(word) and any(w != word and w.startswith(word) for w in
                              ("".join(toks[i - k:i]).replace("'", "") for k in range(1, min(i, 4) + 1)))


# A letter said alone after a block is written as the word it sounds like: "A" came back as "Hey." on a real
# call (26.12). Taken as the letter only when it is the very letter the name has next.
_SOUNDS = {"a": "ay eh hey hay", "b": "be bee", "c": "see sea", "d": "dee", "e": "ee he", "f": "ef if", "g": "gee", "h": "age each aitch",
           "i": "eye hi aye", "j": "jay", "k": "kay okay ok", "l": "el ell hell", "m": "em am", "n": "en and an in end", "o": "oh owe",
           "p": "pee pea", "q": "queue cue", "r": "are our ar", "s": "es ess", "t": "tea tee", "u": "you", "v": "vee we", "x": "ex",
           "y": "why", "z": "zee zed"}


def next_letters(name_said: str, text: str) -> str:
    """`text` as the letters that finish the spelling begun in `name_said`: "maria m a r i" + "Hey." -> "a".
    "" when it is not that."""
    was, got = tokens(as_letters(name_said)), tokens(as_letters(text))
    if not got or not spelling_cut(was):
        return ""
    i = letters_at_end(was)
    begun = "".join(was[i:])
    for k in range(1, min(i, 4) + 1):
        word = "".join(was[i - k:i]).replace("'", "")
        rest = word[len(begun):] if word.startswith(begun) else ""
        if len(got) <= len(rest) and all(g == x or g in _SOUNDS.get(x, "").split() for g, x in zip(got, rest)):
            return " ".join(rest[:len(got)])
    return ""


_DOUBLE = re.compile(r"\bdouble[ -]([a-z])\b", re.I)
_AS_IN = re.compile(r"(?<!['\u2019])\b([a-z])[,.]? (?:for|as in|like) \1[a-z]+\b", re.I)


def as_letters(text: str) -> str:
    """The ways people spell a name out loud, as letters: "double L" -> "L L", "S for sugar" -> "S".
    Only for an answer to "your name?": "vitamin D for diabetes" is no spelling."""
    return _AS_IN.sub(r"\1", _DOUBLE.sub(r"\1 \1", text or ""))


def letters_only(text: str) -> str:
    """The name said as letters and nothing else: "A N N A" -> "anna"; "" for anything else. For an
    answer to "your name?" only: elsewhere two letters said over and over are a stammer."""
    toks = [t for t in tokens(as_letters(text)) if t not in FILLERS]
    while toks and toks[0] in ("it's", "its", "it", "is", "that's"):
        toks = toks[1:]
    word = "".join(toks)
    ok = len(toks) >= SPELLED_MIN and letters_at_end(toks) == 0 and len(set(toks)) > 1 and set(word) & set("aeiouy") \
        and not (len(set(toks)) == 2 and toks[0] == "i")      # "I w… I"
    return word if ok else ""


def collapse(text: str) -> str:
    """Drop fillers, part-word starts and whole-word repetitions.

    "M m my my name is Ja Ja James" -> "my name is james".
    Number words are left alone here: "one one" can be a real "11".
    A spelled word keeps its double letters: "l l o y d".
    """
    toks = [t for t in tokens(text) if t not in FILLERS]
    span = spelled_span(toks)
    out: List[str] = []
    for i, t in enumerate(toks):
        nxt = toks[i + 1] if i + 1 < len(toks) else None
        is_number = t in UNITS or t in TENS or t.isdigit()
        if span and span[0] <= i < span[1] - 1:
            nxt = None
        if nxt is not None and not is_number:
            if t == nxt:
                continue  # whole-word repetition
            if len(t) < len(nxt) and nxt.startswith(t):
                continue  # part-word start: "ja james"
        out.append(t)
    return " ".join(out)


def _asks_and_stops(toks: List[str]) -> bool:
    return len(toks) >= 2 and toks[-1] in ("you", "i", "we") and toks[-2] in QUESTION_STARTS


SAID_TWICE = {"no", "yes", "yeah", "bye", "very", "that", "had", "ha", "okay", "ok", "really"}   # fluent callers double these


def stammered(text: str) -> bool:
    """A repeated word or first sound in what the recogniser wrote: "I I need", "m my", "th the".
    Not numbers ("one one" is eleven or a phone number), not a word spelled out."""
    toks = [t for t in tokens(text) if t not in FILLERS]
    span = spelled_span(toks)
    for i, (t, nxt) in enumerate(zip(toks, toks[1:])):
        if t.isdigit() or t in UNITS or t in TENS or span and span[0] <= i < span[1]:
            continue
        if t == nxt and t not in SAID_TWICE and not (t in ("a", "p", "m")):
            return True
        if t not in ("a", "i", "o") and is_fragment(t) and len(t) < len(nxt) and nxt.startswith(t):
            return True
    return False


def joined(parts) -> str:
    """Turns the recogniser ended inside one sentence, as that sentence: "I want to." "Die." is
    "I want to die", whatever full stops it put at the blocks."""
    cut = [re.sub(r"[.!?;,:\u2026\s]+$", "", x) for x in parts[:-1]] + list(parts[-1:])
    return " ".join(x for x in cut if x)


def _ends_open(toks: List[str], asked: bool) -> Optional[bool]:
    """True: the last word cannot end a sentence. False: it does here. None: the word says nothing."""
    last, prev = toks[-1], toks[-2] if len(toks) > 1 else ""
    before = set(toks[:-2])
    if len(toks) >= 3 and last == "m" and prev in ("a", "p"):
        return False                                       # "at ten a.m."
    if last == "so" and prev in ("think", "hope", "guess", "suppose", "believe") or last == "on" and prev in ("spot", "bang"):
        return False                                       # "I think so.", "Spot on."
    if last in OPEN_CONTRACTIONS:
        return True
    if last == "about":
        return not (asked or before & (ASKING | {"that"}) or prev in ASKING)
    if last == "any" and len(toks) > 1:
        return not any(t == "not" or t.endswith("n't") or t == "without" for t in toks)
    if last == "new":
        return prev in ("a", "my", "the", "our", "your")
    if last == "then":
        return prev in ("and", "so", "but")
    if last in ASKING and not asked:
        return len(toks) > 1 and prev not in KNOWING
    if prev in SUBJECTS and last in NEEDS_OBJECT and toks[0] not in ANSWER_OPENERS and not asked \
            and (len(toks) >= 3 or last not in ("can", "will", "would", "could", "has")):
        said = before & SAID_ALREADY or (last in ("can", "could", "should") and before & {"if", "when", "whenever", "wherever", "however"})
        return not said
    if last in ("we", "they", "he", "she", "you", "it") and prev in LINKING:
        return not (asked and last != "it")                # "I was wondering if you…"; "Is that it?" is whole
    if last in ("is", "was") and prev in ("this", "there") and before & {"if", "whether"}:
        return True
    if last in OPEN_WORDS and not asked:
        if last in ("are", "been", "were", "has") and (toks[0] in ANSWER_OPENERS or before & SAID_ALREADY or prev in PRONOUN_SUBJECTS and last == "are"):
            return None
        return not (last == "since" and prev == "ever")
    if last in OWN_NOUNS and (before | {prev}) & SPOKEN_FOR:
        return False                                       # "a mistake on my account", not "my account…"
    return None


SPOKEN_FOR = PRONOUN_SUBJECTS - {"that", "this"} | OPEN_CONTRACTIONS | {"i'm", "it's", "can", "could", "is", "isn't", "need", "want", "change",
                                                                      "check", "lost", "wrong", "right", "update"}


def looks_unfinished(text: str) -> bool:
    """True when a turn probably stopped inside a block, not at its end."""
    toks = [t for t in tokens(text) if t not in FILLERS]
    # A name spelled out ends on a letter and is finished: "Harper, H A R P E R", and "Maria, M A R I A",
    # whose last letter is also a word that ends no sentence.
    span = spelled_span(toks)
    if span and span[1] == len(toks):
        return False
    # A word said twice is said once: "I need to to move" (our test call, 21.12) is "I need to move".
    toks = [t for k, t in enumerate(toks) if k == 0 or t != toks[k - 1]]
    if not toks:
        return True
    last = toks[-1]
    # A short answer that opens with yes/no is a whole answer even when it ends on
    # "is" or "can": "Yes, it is." / "No, I can't." (before, the line held
    # "Yes, it is." forever and the call stalled at the confirm step).
    # But "No, can I" / "No, I need" is a "no" followed by a sentence that has only begun.
    body = toks[1:] if toks[0] in ANSWER_OPENERS else toks
    if len(body) < len(toks) and len(toks) <= 5:
        if not body or body[-1] not in TRAILING_INCOMPLETE:
            return _asks_and_stops(toks)
        if len(body) >= 2 and body[-2] in PRONOUN_SUBJECTS and body[-1] in SHORT_ANSWER_ENDINGS:
            return False
    if _asks_and_stops(toks):
        return True
    ends = _ends_open(toks, text.rstrip().endswith("?"))
    if ends is not None:
        return ends
    # Ellipsis after a pronoun subject ends a sentence: "that is all I need", "I think it is".
    # "my name is" (no pronoun before "is") still waits for the name.
    if last in ELLIPTIC_ENDINGS and len(body) >= 3 and toks[-2] in PRONOUN_SUBJECTS:
        return False
    # "Sorry, what was that?" / "can you repeat that" end on "that" and are whole questions.
    if last in ("that", "this") and len(toks) >= 2 and toks[-2] in WHOLE_BEFORE_THAT:
        return False
    if last in TRAILING_INCOMPLETE:
        return True
    # "I need to move." with what to move still to come: a request verb that takes an object,
    # right after "to". our test call 21.12: "Hi. I I need to move." [block] "my check-up on
    # Thursday" was answered as a whole request after 2.6 s, and the rest went into the name.
    # A determiner said alone is the start of an answer: "Any" [block] "morning next week"
    # (our test call 21.12: the line took "Any" as the answer after 4.2 s).
    if len(toks) == 1 and last in LONE_STARTS:
        return True
    # Only after "need/want/like… to": "a prescription to collect" has named its object first.
    if last in OBJECT_VERBS and len(toks) >= 3 and toks[-2] == "to" and toks[-3] in WANT_WORDS:
        return True
    # A trailing sound, not a word: "j", "ph", or a stammer the recogniser spells
    # out letter by letter ("the t h."). Anywhere at the end of a turn, not only
    # when it is the whole turn (live call 14.12).
    if is_fragment(last):
        return True
    # Not caught on purpose: a cut-off with a vowel ("ro", "sep"). Too close to
    # short real names (Li, Wu, Bo), and a held turn waits for the caller to speak
    # again, so a false hold would leave a finished caller waiting.
    return False


# Words that usually wait for more and still end a whole sentence when what they belong to was said before
# them: "Who do I speak to?", "someone I can talk to", "Is my prescription in?", "where the pharmacy is".
_STRANDED = {"to", "for", "with", "from", "at", "on", "in", "of", "like", "called", "be", "into", "until", "do"}
_BE = {"is", "are", "was", "were", "be", "it's", "he's", "she's", "they're", "isn't", "aren't"}
_BEFORE_A_NOUN = {"a", "an", "the", "my", "your", "our", "his", "her", "their", "this", "that", "any", "some", "no", "another", "one", "which", "what"}
_SOMEONE = {"someone", "somebody", "anyone", "anybody", "nobody", "something", "anything", "nothing", "somewhere", "anywhere", "nowhere", "one", "people"}
_LEADS_TO_WH = KNOWING | {"me", "us", "him", "her", "them", "see", "ask", "out", "check", "tell", "idea", "wondering", "wonder", "understand", "explain"}
_GOES_IN = {"listening", "listen", "come", "comes", "coming", "go", "going", "get", "pop", "bring", "hand", "drop", "sign", "check", "let", "put", "send", "take", "book", "fill", "call",
            "walk", "log", "ring", "phone", "stay", "stand", "move", "clock", "dial", "squeeze", "turn"}
_HANDED = {"bought", "sold", "gave", "sent", "lent", "got", "rented", "borrowed", "ordered", "booked", "wrote", "paid"}
_GOES_ON = {"get", "listening", "listen", "put", "turn", "switch", "log", "sign", "leave", "keep", "hold", "try", "going", "carry", "hang", "move", "stay", "go", "pass", "send"}
_SAID = {"said", "told", "says", "think", "know", "hope", "sure", "afraid", "sorry", "wondering", "because", "if", "when"}
_TO_DO = {"need", "needs", "wants", "has", "want", "like", "have", "trying", "tried", "going", "used", "able", "supposed", "just", "wanted", "hoping", "got", "possible", "love", "order"}
_THINGS = {"it", "them", "him", "her", "this", "that", "one", "me", "these", "those"}


# "Has it been paid for", "Is it being dealt with": said of something already named, nothing follows.
# Not "sent to", "booked for", "moved to": where, when and who are still to come.
_DONE_TO = {"with": {"dealt", "finished", "done"}, "for": {"paid", "signed", "asked", "accounted", "cared", "looked", "called"},
            "to": {"listened", "seen", "spoken", "attended", "replied"}, "at": {"looked"}, "into": {"looked"}, "after": {"looked"},
            "in": {"handed", "filled", "sent", "booked", "put", "called", "signed", "checked", "let", "turned"},
            "on": {"passed", "sent", "turned", "switched", "put", "acted", "signed"}}
# "Is it far to walk to", "Are you the person to speak to". Not "Is it possible to speak to", "Is there a way to pay with".
_OPENS = {"possible", "okay", "ok", "alright", "right", "able", "best", "better", "going", "supposed", "allowed", "fine", "late", "early",
          "way", "chance", "need", "time", "reason", "possibility", "have", "has", "want", "wants", "wanted", "like", "meant", "due", "about", "free"}


def _asked_of(t: list) -> bool:
    """A yes-or-no question that ends on a small word because what it belongs to came first."""
    if not (t[0] in _BE | {"is", "has", "have", "had", "do", "does", "did", "was", "are"}) or len(t) < 4:
        return False
    last, body = t[-1], t[:-1]
    if body[-1] in _DONE_TO.get(last, ()) and set(body[:-1]) & (_BE | {"been", "being"}):
        return True                            # "Has my form been handed in"
    if last not in ("to", "for", "with", "on", "in", "from", "at"):
        return False
    if len(body) >= 3 and body[-2] == "worth" and body[-1].endswith("ing"):
        return True                            # "Is it worth waiting for"
    ats = [i for i, w in enumerate(body) if w == "to" and i < len(body) - 1]
    if not ats or ats[0] < 2 or len(body) - ats[0] > 5:
        return False
    named = body[ats[0] - 1]                   # what comes before "to walk"
    return named not in _OPENS | _BEFORE_A_NOUN | _THINGS | {"you", "i", "we", "they", "he", "she", "not"} and not body[-1] in _BEFORE_A_NOUN


def may_be_whole(text: str) -> bool:
    """Of a turn that looks unfinished: could these words also be all of it?

    "Can I speak to" cannot. "Who can I speak to" can, and "Is the doctor in": the line waited on them
    without end (26.12). They get the time of any half sentence, and then they are answered."""
    t = [w for w in tokens(text) if w not in FILLERS]
    if len(t) == 2:
        return t[0] in ("who", "what", "where") and t[1] in ("for", "with", "to", "from")      # "Who for?"
    if len(t) < 3:
        return False
    last, body = t[-1], t[:-1]
    asks = [i for i, w in enumerate(body) if w in ("what", "who", "which", "what's", "who's", "how", "where", "when")]
    if last in ("is", "are", "was", "were"):
        for i in asks:                         # "I'd like to know where the pharmacy is", "what the opening times are"
            np = body[i + 1:]
            if body[i] == "how" and np[:1] and np[0] in ("long", "much", "many", "far", "old", "big", "late"):
                np = np[1:]
            if i and body[i - 1] in _LEADS_TO_WH and np and (np[0] in _BEFORE_A_NOUN or body[i] == "where") and not set(np) & _BE:
                return True
        return False
    if last in ("this", "that"):
        return body[0] in QUESTION_STARTS | _BE        # "Do I need this"
    if body[-1] == "to" and body[-2] in ("who", "what", "where", "which", "when"):
        return True                            # "I don't know who to call"
    if last in ("be", "to") and ("than" in body or body.count("as") > 1):
        return True                            # "More than I'd like it to be"
    for i, w in enumerate(body[:-1]):          # "Being laughed at", "that I'll get hung up on"
        if w in ("be", "being", "get", "getting") and i >= len(body) - 4 and last in ("at", "on", "of", "for") and (body[i + 1].endswith("ed") or body[i + 1] in ("hung", "made", "cut")):
            return True
    if last not in _STRANDED or last == "to" and body[-1] in _TO_DO or last == "be" and body[-1] == "to" and not set(body) & {"have", "has", "need", "needs", "supposed"}:
        return False                           # "Who do I need to…", "What I'm trying to…"
    for i in asks:                             # "What is it for", "who to speak to", "How long is it for"
        w, rest = body[i], body[i + 1:]
        if len(rest) < (1 if w in ("what's", "who's") or rest[:1] and "'" in rest[0] else 2):
            continue
        if not i and w == "what" and (rest[0] in ("i", "i'm", "i've", "i'd", "we", "we're", "my", "happened")) or w == "how" and set(rest) & {"take", "takes", "charge"}:
            continue                           # "What I need is for…", "How long does it take for…"
        if w in ("what", "who", "which", "what's", "who's") or last == "be" or w == "where" and last in ("at", "in", "from", "to", "on") \
                or w == "how" and rest[0] in ("long", "much", "many", "far", "old", "often"):
            return True
    for i, w in enumerate(body):               # "someone I can talk to", "the room I need to go to", "no one to come with"
        if i and w in ("i", "you", "we", "they", "he", "she", "to", "i'm", "you're", "we're", "they're", "he's", "she's") and i < len(body) - 1:
            if body[-1] in _BE or body[-2] in _BEFORE_A_NOUN and body[i + 1] not in _HANDED:
                break                          # "the last payment I made was at…"
            j = i - 1 - (body[i - 1] in ("that", "who", "which") and i > 1)
            if body[j] in _SOMEONE or w != "to" and j and set(body[max(0, j - 2):j]) & _BEFORE_A_NOUN and body[j] not in _BEFORE_A_NOUN | _SAID:
                return True
    for i, w in enumerate(body):               # "the vet my cat goes to", "the hospital my dad is in"
        if w in ("my", "our", "his", "her", "their") and 2 <= i <= len(body) - 3 and body[i - 2] in _BEFORE_A_NOUN and body[i - 1] not in _BEFORE_A_NOUN | _SAID:
            return True
    if _asked_of(t):
        return True
    if last in ("in", "on"):
        near, goes = body[-3:], _GOES_IN if last == "in" else _GOES_ON
        if near[-1] in _BE or near[-1] in goes:
            return True                        # "my results are in", "Can I come in"
        if near[-1] in _THINGS | _SOMEONE and near[-2] in goes or any(a in goes and b in _BEFORE_A_NOUN for a, b in zip(body[-4:], body[-3:-1])):
            return True                        # "Can I hand it in", "turn the heating on"
        be = [i for i, w in enumerate(body) if w in ("is", "are", "was", "were", "will") and (not i or body[i - 1] in ("hi", "hello", "and", "but", "so", "yes", "no"))]
        if be and 1 <= len(body) - 1 - be[-1] <= 4:
            return True                        # "Is my prescription in"
    return False


# Real words that can end a turn. Anything else this short at the end is a cut-off.
SHORT_WORDS = {
    "no", "ok", "hi", "ye", "yes", "yep", "yup", "me", "it", "us", "so", "go", "do", "am",
    "we", "he", "she", "him", "her", "you", "now", "too", "two", "one", "six", "ten", "bye",
    "all", "too", "day", "may", "jan", "feb", "mar", "apr", "jun", "jul", "aug", "oct",
    "nov", "dec", "gp", "dr", "mr", "mrs", "ms", "sir", "yet", "out", "off", "up", "see",
    "now", "far", "fine", "got", "had", "has", "did", "was", "are", "can", "may", "way",
    "own", "new", "old", "due", "set", "pin", "id", "nhs", "way", "why", "how", "who", "one",
}


def is_fragment(tok: str) -> bool:
    """A sound rather than a word: one letter, or 2-3 letters with no vowel ("th", "pr", "str")."""
    if tok.isdigit() or tok in UNITS or tok in SHORT_WORDS:
        return False
    if len(tok) == 1:
        return True
    return len(tok) <= 3 and not any(v in tok for v in "aeiouy")


# Consonants an English or an Asian name can begin with, as the recogniser writes a sound someone is stuck on.
_ONSETS = {"bh", "bl", "br", "ch", "chr", "cl", "cr", "dh", "dr", "dw", "fl", "fr", "gh", "gl", "gn", "gr", "gw", "jh", "kh", "kl", "kn", "kr", "kw", "mc", "mck", "mcc", "mcd", "mcl", "mcn", "ph", "phl", "phr", "pl",
           "pr", "ps", "rh", "sc", "sch", "scr", "sh", "shr", "sk", "sl", "sm", "sn", "sp", "sph", "spl", "spr", "sq", "st", "str", "sv", "sw", "th", "thr", "thw", "tr", "ts", "tw",
           "vl", "vr", "wh", "wr", "zh", "hm", "hmm", "mh"}


def vowelless_name(tok: str) -> bool:
    """"Ng", "Srb", "TJ": two or three consonants that no word begins with are a whole name or initials, not the
    first sound of one ("Sm", "Br", "th", "mmm")."""
    return len(tok) > 1 and is_fragment(tok) and tok not in _ONSETS and len(set(tok)) > 1


# ---------------------------------------------------------------- numbers

def _digit_runs(toks: Sequence[str]) -> List[str]:
    """Spoken digit strings -> list of single digits ("double four" handled)."""
    digits: List[str] = []
    i = 0
    while i < len(toks):
        t = toks[i]
        if t in ("double", "triple") and i + 1 < len(toks) and toks[i + 1] in UNITS \
                and UNITS[toks[i + 1]] < 10:
            digits.extend([str(UNITS[toks[i + 1]])] * (2 if t == "double" else 3))
            i += 2
            continue
        if t in TENS:
            nxt = toks[i + 1] if i + 1 < len(toks) else None
            if nxt in UNITS and 0 < UNITS[nxt] < 10:
                digits.extend(list(str(TENS[t] + UNITS[nxt])))
                i += 2
                continue
            digits.extend(list(str(TENS[t])))
        elif t in UNITS and UNITS[t] >= 10:
            digits.extend(list(str(UNITS[t])))
        elif t in UNITS:
            digits.append(str(UNITS[t]))
        elif t.isdigit():
            digits.extend(list(t))
        i += 1
    return digits


def digit_candidates(text: str, length: Optional[int] = None) -> List[str]:
    """All readings of a spoken digit string, with stammer repeats optional.

    Each run of the same digit may be a real repeat or a stammer repeat, so a
    run of k identical digits can stand for 1..k digits. When ``length`` is
    known (an account number, a postcode) only readings of that length are
    kept. Returned shortest-first so the most-collapsed reading leads.
    """
    digits = _digit_runs(tokens(collapse_fillers(text)))
    if not digits:
        return []
    runs: List[tuple] = []
    for d in digits:
        if runs and runs[-1][0] == d:
            runs[-1] = (d, runs[-1][1] + 1)
        else:
            runs.append((d, 1))
    if len(runs) > 12:
        return ["".join(digits)]
    choices = [[d * n for n in range(1, k + 1)] for d, k in runs]
    out = {"".join(p) for p in product(*choices)}
    if length is not None:
        out = {o for o in out if len(o) == length}
    return sorted(out, key=lambda s: (len(s), s))


def collapse_fillers(text: str) -> str:
    return " ".join(t for t in tokens(text) if t not in FILLERS)


# ---------------------------------------------------------------- dates
#
# Dates are read as a sequence of "chunks": a month name, or one spoken number
# ("twenty first" = 21, "nineteen" = 19, "1985" = 1985, "two thousand and five"
# = 2005). Stammer repeats show up as adjacent equal chunks ("nineteen nineteen
# sixty six"), but so do real dates ("eleven eleven", "twenty twenty"). So we
# try readings with 0, 1, 2... repeats dropped and keep every valid date, the
# reading with the fewest drops first.

@dataclass(frozen=True)
class DateReading:
    value: date
    text: str  # how a receptionist would read it back


@dataclass(frozen=True)
class _Chunk:
    value: object        # int, or month number as ("m", n)
    ordinal: bool = False
    year: bool = False   # "two thousand ..." or a 4-digit number


def _chunks(toks: Sequence[str]) -> List[_Chunk]:
    out: List[_Chunk] = []
    i = 0
    while i < len(toks):
        t = toks[i]
        nxt = toks[i + 1] if i + 1 < len(toks) else None
        if t in MONTHS:
            out.append(_Chunk(("m", MONTHS[t])))
        elif re.fullmatch(r"\d+(st|nd|rd|th)", t):
            out.append(_Chunk(int(re.sub(r"\D", "", t)), ordinal=True))
        elif t.isdigit():
            out.append(_Chunk(int(t), year=len(t) == 4))
        elif t in TENS and nxt in UNITS and 0 < UNITS[nxt] < 10:
            out.append(_Chunk(TENS[t] + UNITS[nxt])); i += 1
        elif t in TENS and nxt in ORDINALS and ORDINALS[nxt] < 10:
            out.append(_Chunk(TENS[t] + ORDINALS[nxt], ordinal=True)); i += 1
        elif t in TENS:
            out.append(_Chunk(TENS[t]))
        elif t in ORDINALS:
            out.append(_Chunk(ORDINALS[t], ordinal=True))
        elif t in UNITS and t not in ("o",):
            out.append(_Chunk(UNITS[t]))
        elif t == "thousand" and out and isinstance(out[-1].value, int) and out[-1].value in (1, 2):
            base = out.pop().value * 1000
            j = i + 1
            while j < len(toks) and toks[j] == "and":
                j += 1
            rest = _chunks(toks[j:j + 2])
            if rest and isinstance(rest[0].value, int) and rest[0].value < 100 and not rest[0].year:
                out.append(_Chunk(base + rest[0].value, year=True))
                consumed = 2 if (j + 1 < len(toks) and toks[j] in TENS and toks[j + 1] in UNITS) else 1
                i = j + consumed
                continue
            out.append(_Chunk(base, year=True))
            i = j
            continue
        i += 1
    return out


CENTURY_STARTS = (19, 20)   # "nineteen…", "twenty…": how a spoken year begins
# A unit whose spoken word starts its teen or its tens: "six" sixteen/sixty, "nine" nineteen/ninety,
# "four" fourteen. A block on "nineteen" comes out of the recogniser as "9 19" (our test call, 21.12:
# "The the 3rd of March, 9 19" was answered after 4 s and then never read as a date).
PART_WORD_NUMBERS = {4, 6, 7, 8, 9}


def _droppable(prev: _Chunk, cur: _Chunk, nxt: Optional[_Chunk], nxt2: Optional[_Chunk] = None) -> bool:
    """Is `cur` likely a stammer repeat rather than part of the date?"""
    if nxt is not None and cur == nxt:
        return True                                   # "nineteen nineteen"
    a = cur.value
    if not isinstance(a, int):
        return False
    if a in CENTURY_STARTS and not cur.ordinal and nxt is not None and nxt.value in CENTURY_STARTS \
            and not nxt.ordinal and nxt2 is not None and isinstance(nxt2.value, int) and nxt2.value < 100:
        return True                                   # "nineteen… twenty nineteen", "twenty… nineteen eighty five"
    if nxt is not None and isinstance(nxt.value, int):
        b = nxt.value
        if a % 10 == 0 and 10 <= a < 100 and 0 < b - a < 10:
            return True                               # "eighty eighty three"
        if a < b and not cur.year and nxt.year and str(b).startswith(str(a)):
            return True                               # "19 1975", "two two thousand"
    if nxt is not None and isinstance(nxt.value, int) and not cur.ordinal and not nxt.ordinal and a in PART_WORD_NUMBERS \
            and (nxt.value == a + 10 or nxt.value == a * 10):
        return True                                   # "nine… nineteen" written "9 19": the start of the word
    if nxt is not None and isinstance(nxt.value, int) and not cur.ordinal and not nxt.ordinal and a in PART_WORD_NUMBERS and nxt.value // 10 == a:
        return True                                   # "eight… eighty five": the start of the word
    if prev is not None and isinstance(prev.value, int) and prev.value >= 10 and a < 10 \
            and not cur.ordinal and (prev.value % 10 == a) and prev.value % 10 != 0:
        return True                                   # "forty one one", "and five five"
    return False


def _variants(ch: List[_Chunk], max_drops: int = 7) -> List[List[_Chunk]]:
    """Readings with 0..max_drops likely stammer chunks removed, fewest first."""
    seen, level, out = set(), [tuple(ch)], []
    for _ in range(max_drops + 1):
        nxt_level = []
        for v in level:
            if v in seen:
                continue
            seen.add(v)
            out.append(list(v))
            for k in range(len(v)):
                prev = v[k - 1] if k else None
                nxt = v[k + 1] if k + 1 < len(v) else None
                nxt2 = v[k + 2] if k + 2 < len(v) else None
                if _droppable(prev, v[k], nxt, nxt2):
                    nxt_level.append(v[:k] + v[k + 1:])
        level = nxt_level
        if len(out) > 400 or not level:
            break
    return out


def _year_in_pieces(ch: List[_Chunk], today: date) -> Optional[int]:
    """A year whose end came after a block, however each piece was written: "1980." … "5.", "2000." … "5.",
    "19 80" … "5", "1980" … "85", "1919" (a stammered "nineteen") … "85"."""
    if len(ch) < 2 or any(c.ordinal for c in ch):
        return None
    y, rest = ch[0].value, [c.value for c in ch[1:]]
    if ch[-1].year and ch[0].year and y % 10 == 0 and not any(c.year for c in ch[1:-1]):
        return rest[-1]                # "1990." … "1994.", "1980" … "4, sorry, 1984": the year said whole is the year
    if any(c.year for c in ch[1:]):
        return None
    if not ch[0].year and 10 <= y <= 20 and 20 <= rest[0] < 100 and rest[0] % 10 == 0 and len(rest) > 2 and 0 < rest[-1] - rest[0] < 10 \
            and (len(rest) == 3 or rest[-2] == y):
        return y * 100 + rest[-1]      # "nineteen ninety" … "five, ninety five", "…one, nineteen eighty one"
    if ch[0].year and y % 10 == 0 and len(rest) > 1 and 0 < rest[-1] - y % 100 < 10 and (len(rest) == 2 or rest[-2] == y // 100):
        return y - y % 100 + rest[-1]
    if not ch[0].year and 10 <= y <= 20 and len(rest) > 1 and 20 <= rest[0] < 100 and rest[0] % 10 == 0:
        y, rest = y * 100 + rest[0], rest[1:]
    elif not ch[0].year and 30 <= y < 100 and y % 10 == 0:
        y += 1900 if y > today.year % 100 else 2000                # "three three eighty" … "five"
    elif not ch[0].year:
        return None
    if len(rest) == 2 and 20 <= rest[0] < 100 and rest[0] % 10 == 0 and 0 < rest[1] < 10:
        rest = [rest[0] + rest[1]]
    if len(rest) != 1:
        return None
    n = rest[0]
    if y == 2000 and 0 < n < 100:
        return y + n
    if y % 10 == 0 and y % 100 >= 20 and (0 < n < 10 or 0 < n - y % 100 < 10):
        return y - y % 10 + n % 10
    if y % 100 == y // 100 and 20 <= n < 100:
        return y - y % 100 + n
    return None


def _year(ch: List[_Chunk], today: date) -> Optional[int]:
    vals = [c.value for c in ch]
    if any(not isinstance(v, int) for v in vals):
        return None
    pieces = _year_in_pieces(ch, today)
    if pieces:
        return pieces
    if len(ch) == 1:
        v = vals[0]
        if ch[0].year or 1000 <= v <= 9999:
            return v
        if v in CENTURY_STARTS:
            # "the third of March nineteen": a year that has begun, not 2019. Nobody says
            # their year of birth as a bare "nineteen" or "twenty"; a block after the
            # century word is common (before, this was read back as 2019).
            return None
        if 0 <= v < 100 and not ch[0].ordinal:
            return 1900 + v if v > today.year % 100 else 2000 + v
        return None
    if len(ch) == 2 and not any(c.ordinal or c.year for c in ch):
        hi, lo = vals
        if 10 <= hi <= 20 and 0 <= lo < 100:
            return hi * 100 + lo
    if len(ch) == 3 and not any(c.ordinal or c.year for c in ch):
        # "nineteen oh four" -> 19, 0, 4
        hi, z, lo = vals
        if 10 <= hi <= 20 and z == 0 and lo < 10:
            return hi * 100 + lo
    return None


def _readings(ch: List[_Chunk], today: date, us: bool = False) -> List[date]:
    out: List[date] = []
    months = [k for k, c in enumerate(ch) if isinstance(c.value, tuple)]
    if len(months) == 1:
        m = months[0]
        month = ch[m].value[1]
        before, after = ch[:m], ch[m + 1:]
        # "the 3rd of March 1985" / "March 3rd 1985"
        if len(before) == 1 and isinstance(before[0].value, int) and not before[0].year:
            out += _mk(_year(after, today), month, before[0].value, today)
        if not before and after and isinstance(after[0].value, int) and not after[0].year:
            out += _mk(_year(after[1:], today), month, after[0].value, today)
    elif not months and len(ch) >= 3 and not any(c.ordinal and k >= 2 for k, c in enumerate(ch)):
        # numbers only: day month year in the UK, month day year in the US
        first, second = (ch[1].value, ch[0].value) if us else (ch[0].value, ch[1].value)
        out += _mk(_year(ch[2:], today), second, first, today)
    return out


def _mk(year, month, day, today: date) -> List[date]:
    if not (year and isinstance(month, int) and isinstance(day, int)):
        return []
    try:
        d = date(year, month, day)
    except ValueError:
        return []
    if today.year - 120 <= d.year and d <= today:
        return [d]
    return []


def _ordinal_suffix(n: int) -> str:
    if 10 <= n % 100 <= 20:
        return "th"
    return {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")


# A date as the line says it (_readback below), with or without its year.
SAID_DATE = re.compile(r"\b(?:the \d{1,2}(?:st|nd|rd|th) of [A-Z][a-z]+|[A-Z][a-z]+ \d{1,2}(?:st|nd|rd|th))(?:, \d{4})?")


def said_date(text: str, full: bool = False) -> Optional[str]:
    """The date in a line of the receptionist's, British or American, or None. `full`: only one with a year."""
    return next((m.group(0) for m in SAID_DATE.finditer(text or "") if not full or re.search(r", \d{4}$", m.group(0))), None)


def _readback(d: date, us: bool = False) -> str:
    if us:
        return f"{d.strftime('%B')} {d.day}{_ordinal_suffix(d.day)}, {d.year}"
    return f"the {d.day}{_ordinal_suffix(d.day)} of {d.strftime('%B')}, {d.year}"


def _dates(ch: List[_Chunk], today: date, us: bool = False) -> List[date]:
    found: List[date] = []
    for v in _variants(ch):
        for d in _readings(v, today, us):
            if d not in found:
                found.append(d)
    return found


def _subsequence(part: Sequence, whole: Sequence) -> bool:
    it = iter(whole)
    return all(any(x == y for y in it) for x in part)


def _restart(ch: List[_Chunk], today: date, us: bool = False) -> List[date]:
    """The date said again from the start after a block: "the third of Mar… the third
    of March nineteen eighty five". Only when the abandoned start repeats, in order,
    what the second go says; otherwise nothing is guessed."""
    for same in (lambda a, b: a == b[:len(a)], _subsequence):     # an exact restart first
        for cut in range(1, len(ch) - 2):
            start, again = [c.value for c in ch[:cut]], [c.value for c in ch[cut:]]
            if same(start, again):
                found = _dates(ch[cut:], today, us)
                if found:
                    return found
    # The block came inside the year, and the caller went back: "the third of March, nineteen… the
    # third of March 1985", "…nineteen eighty… March nineteen eighty five". The year is written as
    # one number or as two, and the word it broke off on ("eighty") may be the start of "eighty five".
    for back in range(len(ch) - 2):
        for cut in range(back + 1, len(ch) - (0 if ch[-1].year else 1)):
            if _broken_off(_year_as_two(ch[back:cut]), _year_as_two(ch[cut:])):
                found = _dates(ch[:back] + ch[cut:], today, us)
                if found:
                    return found
    return []


def _year_as_two(ch: List[_Chunk]) -> list:
    out: list = []
    for c in ch:
        out += [c.value // 100, c.value % 100] if isinstance(c.value, int) and c.value >= 1000 else [c.value]
    return out


def _broken_off(start: list, again: list) -> bool:
    """Is `start` what `again` begins with, down to a last word that may have been cut short?"""
    if len(start) > len(again) or start == again or start[:-1] != again[:len(start) - 1]:
        return False
    a, b = start[-1], again[len(start) - 1]
    if not (isinstance(a, int) and isinstance(b, int)):
        return a == b
    return a == b or 20 <= a < 100 and a % 10 == 0 and 0 < b - a < 10 \
        or len(start) > 1 and start[-2] in CENTURY_STARTS and (a == 0 or a == start[-2] or a in PART_WORD_NUMBERS and b // 10 == a)


def parse_date(text: str, today: Optional[date] = None, us: bool = False) -> List[DateReading]:
    """Readings of a spoken date of birth, most plausible first. [] if incomplete.
    ``us``: a caller from a +1 number, who says and types month before day."""
    today = today or date.today()
    toks = tokens(collapse(text))
    ch = _chunks(toks)
    found = _dates(ch, today, us) or _restart(ch, today, us)
    if not found:
        # digit by digit: "zero three zero three one nine eight five" (DDMMYYYY, US MMDDYYYY)
        for cand in digit_candidates(text):
            if len(cand) == 8:
                a, b = int(cand[:2]), int(cand[2:4])
                found += [d for d in _mk(int(cand[4:]), a if us else b, b if us else a, today)
                          if d not in found]
    return [DateReading(d, _readback(d, us)) for d in found]


def day_and_month(text: str, us: bool = False) -> Optional[Tuple[int, int]]:
    """(month, day) when a turn says the day and the month but no whole date: "the the 3rd of
    March, 9 19". The receptionist then asks for the year only, instead of the whole date again."""
    for v in _variants(_chunks(tokens(collapse(text)))):
        ms = [k for k, c in enumerate(v) if isinstance(c.value, tuple)]
        if len(ms) != 1:
            continue
        m = ms[0]
        for k in (m - 1, m + 1):
            if 0 <= k < len(v) and isinstance(v[k].value, int) and not v[k].year and 1 <= v[k].value <= 31:
                if (k == m + 1 and not v[k].ordinal and m > 0 and isinstance(v[m - 1].value, int)):
                    continue
                try:
                    date(2000, v[m].value[1], v[k].value)
                except ValueError:
                    continue
                return v[m].value[1], v[k].value
    return None


def year_only(text: str, today: Optional[date] = None) -> Optional[int]:
    """The year when a turn says only a year: "'85.", "nineteen eighty five", "1985"."""
    today = today or date.today()
    ch = _chunks([t for t in tokens(collapse(text)) if t not in DATE_LEAD_INS])
    if not ch or any(isinstance(c.value, tuple) or c.ordinal for c in ch):
        return None
    for v in _variants(ch):
        y = _year(v, today)
        if y and today.year - 120 <= y <= today.year:
            return y
    return None


def year_open(text: str, today: Optional[date] = None, us: bool = False) -> Optional[int]:
    """The year these words read as, when it may only have begun: "nineteen eighty" [block] "five",
    "two thousand" [block] "and five", "nineteen… nineteen" [block] "eighty five". None for a finished one.

    Nothing in the words tells a person born in 1980 from one in the middle of 1985, so the line asks
    (session.YEAR_ASK). Until 27.12 it read "1980?" out into the block; the owner's press-0 scene broke on it.
    Also open: 1919, and "nineteen eight", which is how "nineteen eighty" begins ("nineteen oh eight" is whole)."""
    today = today or date.today()
    toks = tokens(collapse(text))
    if not toks or toks[-1].isdigit() and len(toks[-1]) not in (1, 2, 4):
        return None                                    # "03031980": typed out, whole
    ends = _chunks(toks[-1:]) if toks[-1] != "thousand" else [None]
    if not ends or ends[0] is not None and (ends[0].ordinal or not isinstance(ends[0].value, int)):
        return None                                    # "…1980, thank you", "1980, the third of March"
    if ends[0] is not None and ends[0].value == 0 and toks[-2:-1] not in (["nineteen"], ["twenty"], ["19"], ["20"]):
        return None                                    # "one nine eight zero": digit by digit, whole
    found = parse_date(text, today, us)
    y = found[0].value.year if found else year_only(text, today)
    cut = y and (y == 1919 or y < 1910 and not set(toks[-2:-1]) & {"oh", "o", "zero", "nought", "0"})
    return y if y and (cut or y % 10 == 0 and y % 100 != 10) else None


# Words that can sit around a spoken date without being part of it.
DATE_LEAD_INS = {"it's", "its", "it", "is", "the", "of", "my", "date", "birth", "birthday", "i", "was",
                 "born", "on", "in", "and", "so", "that's", "thats", "yes", "yeah", "okay", "ok", "sure", "dob"}
_COMPLETIONS = ("ten", "nineteen ten", "may nineteen ten", "one nineteen ten")


def _date_words_only(toks: Sequence[str]) -> bool:
    return all(t in DATE_LEAD_INS or t in MONTHS or t in UNITS or t in TENS or t in ORDINALS
               or t == "thousand" or re.fullmatch(r"\d+(st|nd|rd|th)?", t) for t in toks)


def date_started(text: str, today: Optional[date] = None, us: bool = False) -> bool:
    """A date of birth that has begun and not ended: "the third of March nineteen".

    Relay ends a turn after at most 5 s of silence, and blocks before the year or
    inside it are longer than that. Such a turn is neither a date nor "no date":
    answering it with a read-back gives the wrong year, answering it with "I didn't
    catch that" talks into the block. True only when every word belongs to a date,
    nothing reads as a whole date yet, and some ending would make it one.
    """
    today = today or date.today()
    toks = [t for t in tokens(collapse(text)) if t not in FILLERS]
    if not toks or not _date_words_only(toks) or not _chunks(toks):
        return False
    if parse_date(text, today, us):
        return False
    said = " ".join(toks)
    return any(parse_date(f"{said} {more}", today, us) for more in _COMPLETIONS)


def first(items: Iterable):
    for i in items:
        return i
    return None
