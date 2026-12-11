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
from typing import Iterable, List, Optional, Sequence

FILLERS = {"um", "uh", "er", "erm", "uhm", "hmm", "mm", "ah", "eh"}

# A turn that ends on one of these is very likely cut off by a block.
TRAILING_INCOMPLETE = {
    "a", "an", "the", "my", "is", "it's", "its", "to", "for", "of", "and", "or",
    "but", "i", "i'm", "im", "it", "on", "in", "at", "with", "from", "was",
    "be", "like", "need", "want", "would", "could", "can", "name", "birth",
    "date", "number", "account", "because", "so", "that", "this", "your",
}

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


def tokens(text: str) -> List[str]:
    text = text.lower().replace("-", " ")
    return _TOKEN.findall(text)


def collapse(text: str) -> str:
    """Drop fillers, part-word starts and whole-word repetitions.

    "M m my my name is Ja Ja James" -> "my name is james".
    Number words are left alone here: "one one" can be a real "11".
    """
    toks = [t for t in tokens(text) if t not in FILLERS]
    out: List[str] = []
    for i, t in enumerate(toks):
        nxt = toks[i + 1] if i + 1 < len(toks) else None
        is_number = t in UNITS or t in TENS or t.isdigit()
        if nxt is not None and not is_number:
            if t == nxt:
                continue  # whole-word repetition
            if len(t) < len(nxt) and nxt.startswith(t):
                continue  # part-word start: "ja james"
        out.append(t)
    return " ".join(out)


def looks_unfinished(text: str) -> bool:
    """True when a turn probably stopped inside a block, not at its end."""
    toks = [t for t in tokens(text) if t not in FILLERS]
    if not toks:
        return True
    last = toks[-1]
    if last in TRAILING_INCOMPLETE:
        return True
    # A lone short fragment like "j" or "ph" is a sound, not a word.
    if len(toks) == 1 and len(last) <= 2 and last not in UNITS and not last.isdigit() \
            and last not in {"no", "ok", "hi", "ye"}:
        return True
    return False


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


def _number_value(toks: Sequence[str]) -> Optional[int]:
    """'twenty first' -> 21, 'nineteen eighty five' -> 1985, '1985' -> 1985."""
    if not toks:
        return None
    if len(toks) == 1 and toks[0].isdigit():
        return int(toks[0])
    total = 0
    for t in toks:
        if t in TENS:
            total += TENS[t]
        elif t in UNITS:
            total += UNITS[t]
        elif t in ORDINALS:
            total += ORDINALS[t]
        else:
            return None
    return total


# ---------------------------------------------------------------- dates

@dataclass(frozen=True)
class DateReading:
    value: date
    text: str  # how a receptionist would read it back


def _spoken_year(toks: Sequence[str]) -> Optional[int]:
    if len(toks) == 1 and toks[0].isdigit() and len(toks[0]) == 4:
        return int(toks[0])
    # "nineteen eighty five", "two thousand and three", "twenty oh four"
    if "thousand" in toks:
        head = _number_value(toks[: toks.index("thousand")])
        tail = [t for t in toks[toks.index("thousand") + 1:] if t != "and"]
        rest = _number_value(tail) if tail else 0
        if head is None or rest is None:
            return None
        return head * 1000 + rest
    if len(toks) >= 2:
        hi = _number_value(toks[:1])
        lo = _number_value(toks[1:])
        if hi is not None and lo is not None and 10 <= hi <= 20 and lo < 100:
            return hi * 100 + lo
    return None


def _ordinal_suffix(n: int) -> str:
    if 10 <= n % 100 <= 20:
        return "th"
    return {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")


def _readback(d: date) -> str:
    month = d.strftime("%B")
    return f"the {d.day}{_ordinal_suffix(d.day)} of {month}, {d.year}"


def parse_date(text: str, today: Optional[date] = None) -> List[DateReading]:
    """Readings of a spoken date of birth, most plausible first.

    Handles "the third of March nineteen eighty five", "March 3rd 1985",
    "3 3 85", with stammer repeats. Returns [] when no full date is present.
    """
    today = today or date.today()
    toks = [t for t in tokens(collapse(text)) if t not in {"the", "of", "on", "my",
                                                           "date", "birth", "is",
                                                           "its", "it's", "born"}]
    toks = [re.sub(r"(st|nd|rd|th)$", "", t) if re.fullmatch(r"\d+(st|nd|rd|th)", t) else t
            for t in toks]
    found: List[DateReading] = []

    month_idx = [i for i, t in enumerate(toks) if t in MONTHS]
    for mi in month_idx:
        month = MONTHS[toks[mi]]
        before, after = toks[:mi], toks[mi + 1:]
        # day before month ("third of march 1985") or after ("march third 1985")
        for day_toks, year_toks in ((before, after), (after[:2], after[2:]),
                                    (after[:1], after[1:])):
            day = _number_value(day_toks[-2:]) if day_toks else None
            if day is None and day_toks:
                day = _number_value(day_toks[-1:])
            year = _spoken_year(year_toks) if year_toks else None
            if year is None and year_toks and len(year_toks) == 1 and year_toks[0].isdigit() \
                    and len(year_toks[0]) == 2:
                yy = int(year_toks[0])
                year = 1900 + yy if 1900 + yy <= today.year - 1 and yy > today.year % 100 else 2000 + yy
            _add(found, year, month, day, today)

    if not month_idx:
        # Numeric: "3 3 85", "03 03 1985" (UK day-month-year first)
        for cand in digit_candidates(text):
            for dl, ml in ((1, 1), (1, 2), (2, 1), (2, 2)):
                rest = cand[dl + ml:]
                if len(rest) not in (2, 4):
                    continue
                day, month = int(cand[:dl]), int(cand[dl:dl + ml])
                year = int(rest)
                if len(rest) == 2:
                    year = 1900 + year if year > today.year % 100 else 2000 + year
                _add(found, year, month, day, today)

    seen, uniq = set(), []
    for r in found:
        if r.value not in seen:
            seen.add(r.value)
            uniq.append(r)
    return uniq


def _add(found: List[DateReading], year, month, day, today: date) -> None:
    if not (year and month and day):
        return
    try:
        d = date(year, month, day)
    except ValueError:
        return
    if not (today.year - 120 <= d.year and d <= today):
        return
    found.append(DateReading(d, _readback(d)))


def first(items: Iterable):
    for i in items:
        return i
    return None
