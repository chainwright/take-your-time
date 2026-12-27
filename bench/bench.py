"""Break-it bench: generated hostile calls, fresh Session per case.

Classes
  A  date of birth with stammer repeats, part-words, fillers (must read back the right date)
  B  name turn split by a block (fragment held, whole name used)
  C  blocks of 5-60 s between fragments (no reply mid-block, never ends the call)
  D  wrong first readback (caller says no; next reading offered, no "repeat that")
  E  digit-only dates with real repeated digits (11/11/1999 must survive)
  F  caller interrupts our nudges (no double talk, silence restarts)
  G  keypad: said by the coach before the ring (or, TYT_KEYPAD_PLAN=0, in the question); typed -> works; said -> silence never suggests keys
  H  every line the agent says passes the banned-wording check

Run: .venv/bin/python bench/bench.py  -> table + bench/RESULTS.md
"""
from __future__ import annotations

import random
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tyt.receptionist import check_wording  # noqa: E402
from tyt.session import YEAR_ASK, Session  # noqa: E402

TODAY = date(2026, 12, 11)
import os
R = random.Random(int(os.environ.get("BENCH_SEED", "20261211")))
UNIT = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]
TEEN = ["ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
        "seventeen", "eighteen", "nineteen"]
TENS = {2: "twenty", 3: "thirty", 4: "forty", 5: "fifty", 6: "sixty", 7: "seventy",
        8: "eighty", 9: "ninety"}
ORD = {1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth", 6: "sixth",
       7: "seventh", 8: "eighth", 9: "ninth", 10: "tenth", 11: "eleventh", 12: "twelfth",
       13: "thirteenth", 14: "fourteenth", 15: "fifteenth", 16: "sixteenth",
       17: "seventeenth", 18: "eighteenth", 19: "nineteenth", 20: "twentieth",
       30: "thirtieth"}


def words(n: int) -> str:
    if n < 10:
        return UNIT[n]
    if n < 20:
        return TEEN[n - 10]
    t, u = divmod(n, 10)
    return TENS[t] + ("" if u == 0 else " " + UNIT[u])


def ordinal(n: int) -> str:
    if n in ORD:
        return ORD[n]
    t, u = divmod(n, 10)
    return TENS[t] + " " + ORD[u]


def spoken_year(y: int) -> str:
    if y >= 2000:
        return "two thousand" + ("" if y == 2000 else " and " + words(y - 2000))
    return words(y // 100) + " " + words(y % 100)


def stammer(phrase: str, rate: float = 0.5) -> str:
    out = []
    for w in phrase.split():
        r = R.random()
        if r < rate / 3 and len(w) > 2:
            out += [w[:2]] * R.randint(1, 3) + [w]          # part-word
        elif r < 2 * rate / 3:
            out += [w] * R.randint(2, 3)                     # whole-word
        elif r < rate:
            out += [R.choice(["um", "uh", "er"]), w]         # filler
        else:
            out.append(w)
    return " ".join(out)


def rand_dob() -> date:
    return date(1940, 1, 1) + timedelta(days=R.randint(0, 365 * 66))


def p(t):
    return {"type": "prompt", "voicePrompt": t, "last": True}


def start(s: Session, scen="1", t=0.0):
    s.handle({"type": "setup", "callSid": "CAbench"}, t)
    s.handle({"type": "dtmf", "digit": scen}, t + 1)
    out = s.handle({"type": "dtmf", "digit": "#"}, t + 2)   # the worry question: hash skips it
    if s.stage == "disclose_offer":                          # say it first? Any other key is a no
        out = s.handle({"type": "dtmf", "digit": "#"}, t + 2)
    return out


def texts(out):
    return [m["token"] for m in out if m["type"] == "text"]


def say_date(s: Session, spoken: str, d: date, t: float):
    """The date said once. A year that ends on a round ten may only have begun ("nineteen eighty" [block] "five"):
    then nothing may be read back until the line has asked, once, and has been told that it was all of it."""
    out = texts(s.handle(p(spoken), t))
    if out or d.year % 10 or d.year % 100 == 10:
        return out
    asked = [x for k in range(1, 33) for x in texts(s.tick(t + k / 4))]
    return texts(s.handle(p("Yes."), t + 9)) if asked == [YEAR_ASK] else asked


class Case:
    def __init__(self, cls, name, fn):
        self.cls, self.name, self.fn = cls, name, fn


CASES = []


def case(cls, name):
    def deco(fn):
        CASES.append(Case(cls, name, fn))
        return fn
    return deco


def dob_cases():
    for i in range(25):
        d = rand_dob()
        style = i % 3
        if style == 0:
            phrase = f"the {ordinal(d.day)} of {d.strftime('%B')} {spoken_year(d.year)}"
        elif style == 1:
            phrase = f"{d.strftime('%B')} {ordinal(d.day)} {spoken_year(d.year)}"
        else:
            phrase = f"it's the {d.day} of {d.strftime('%B')} {d.year}"
        spoken = stammer(phrase, 0.6)

        def fn(d=d, spoken=spoken):
            s = Session(today=TODAY)
            start(s)
            s.handle(p("repeat prescription"), 10)
            s.handle(p("Kim Park"), 20)
            out = say_date(s, spoken, d, 30)
            ok = bool(out) and d.strftime("%B") in out[0] and str(d.year) in out[0]
            return ok, f"{spoken!r} -> {out}"
        CASES.append(Case("A", f"dob {d} style {style}", fn))


def name_cases():
    names = ["James Okafor", "Priya Natarajan", "Tom Bell", "Sofia Rossi", "Ali Khan",
             "Grace O'Neill", "Ben Carter", "Mia Wong", "Luca Bianchi", "Nora Fox",
             "Sam Lee", "Owen Price", "Ruth Adler", "Dev Patel", "Ivy Chen"]
    for n in names:
        first_frag = R.choice(["my name is", "it's", "um my name's", "I'm"])

        def fn(n=n, ff=first_frag):
            s = Session(today=TODAY)
            start(s)
            s.handle(p("I need my prescription"), 10)
            held = s.handle(p(ff), 20)
            out = texts(s.handle(p(stammer(n, 0.7)), 35))
            name_ok = (s.call.name or "").lower().endswith(n.split()[-1].lower())
            ok = held == [] and bool(out) and "birth" in out[0] and name_ok
            return ok, f"held={held} name={s.call.name!r} out={out}"
        CASES.append(Case("B", f"name split {n}", fn))


def block_cases():
    for gap in [5, 8, 10, 14, 15, 20, 29, 30, 40, 45, 60, 90, 180, 300, 600]:
        def fn(gap=gap):
            s = Session(today=TODAY)
            start(s)
            s.handle(p("I I I need a"), 10)
            said, ended = [], False
            for t in range(11, 11 + gap):
                for m in s.tick(float(t)):
                    if m["type"] == "end":
                        ended = True
                    said += texts([m])
            out = texts(s.handle(p("repeat prescription"), 11 + gap))
            early = gap < 15 and said != []
            ok = not ended and not early and out == ["Sure. Can I take your name, please?"]
            return ok, f"nudges={said} reply={out}"
        CASES.append(Case("C", f"block {gap}s mid-sentence", fn))


def readback_cases():
    for i in range(10):
        d = rand_dob()
        spoken = f"{d.day} {d.month} {str(d.year)[2:]}"

        def fn(spoken=spoken, d=d):
            s = Session(today=TODAY)
            start(s)
            s.handle(p("prescription"), 10)
            s.handle(p("Ana Silva"), 20)
            first = say_date(s, spoken, d, 30)
            second = texts(s.handle(p("no"), 40))
            bad = any("repeat" in x.lower() for x in first + second)
            ok = bool(first) and bool(second) and first != second and not bad
            return ok, f"{spoken!r}: {first} / {second}"
        CASES.append(Case("D", f"wrong readback {spoken}", fn))


def repeat_digit_cases():
    dates = [date(1999, 11, 11), date(1988, 8, 8), date(1977, 7, 7), date(2000, 1, 1),
             date(1955, 5, 5), date(1966, 6, 6), date(1911, 11, 11), date(1922, 2, 22),
             date(1933, 3, 3), date(1944, 4, 4)]
    for d in dates:
        spoken = f"{words(d.day)} {words(d.month)} {spoken_year(d.year)}"

        def fn(d=d, spoken=spoken):
            s = Session(today=TODAY)
            start(s)
            s.handle(p("prescription"), 10)
            s.handle(p("Ana Silva"), 20)
            out = say_date(s, spoken, d, 30)
            tries = out[:]
            for k in range(4):
                if tries and d.strftime("%B") in tries[-1] and str(d.year) in tries[-1] \
                        and f" {d.day}" in tries[-1]:
                    return True, f"{spoken!r} -> {tries} after {k} no"
                tries = texts(s.handle(p("no"), 40 + k))
                out += tries
            return False, f"{spoken!r} -> {out}"
        CASES.append(Case("E", f"repeat digits {d}", fn))


def interrupt_cases():
    for at in [16, 17, 20, 46, 47, 50, 60, 100, 150, 200]:
        def fn(at=at):
            s = Session(today=TODAY)
            start(s)
            said = []
            for t in range(4, at):
                said += texts(s.tick(float(t)))
            s.handle({"type": "interrupt", "utteranceUntilInterrupt": "I'm", "durationUntilInterruptMs": 400}, at)
            after = []
            for t in range(at + 1, at + 14):
                after += texts(s.tick(float(t)))
            ok = after == []   # caller just made a sound: give them room again
            return ok, f"before={len(said)} after={after}"
        CASES.append(Case("F", f"interrupt nudge at {at}s", fn))


def keypad_cases():
    for i in range(10):
        d = rand_dob()
        typed = d.strftime("%d%m%Y")
        chosen = i % 2 == 0

        def fn(typed=typed, chosen=chosen, d=d):
            s = Session(today=TODAY)
            start(s)
            s.handle(p("appointment please"), 10)
            ask = texts(s.handle(p("Sam Lee"), 20))
            # the caller blocks before answering: silence must never suggest keys
            nudges = []
            for t in range(21, 120):
                nudges += texts(s.tick(float(t)))
            suggests = any(w in x.lower() for x in nudges for w in ("keypad", "type", "press"))
            if chosen:
                for k in typed:
                    s.handle({"type": "dtmf", "digit": k}, 125)
                out = texts(s.handle({"type": "dtmf", "digit": "#"}, 126))
            else:
                out = say_date(s, f"{ordinal(d.day)} of {d.strftime('%B')} {d.year}", d, 125)
            # with the coach's line before the ring the question never names the keys
            told = ("keypad" not in ask[0] and s._keypad_told) if s.keypad_plan else "keypad" in ask[0]
            ok = told and bool(out) and str(d.year) in out[0] and not suggests \
                and s.call.keypad_id == chosen
            return ok, f"chosen={chosen} ask={ask} out={out} nudges={nudges}"
        CASES.append(Case("G", f"keypad chosen={chosen} {typed}", fn))


def wording_cases():
    for scen in "123":
        for kp in "12":
            def fn(scen=scen, kp=kp):
                s = Session(today=TODAY)
                try:
                    out = texts(start(s, scen))
                    out += texts(s.handle(p("hello I I need help"), 10))
                    out += texts(s.handle(p("Jo Jo Jo Brown"), 20))
                    for t in range(21, 200):
                        out += texts(s.tick(float(t)))
                    if kp == "2":
                        for k in "01051990#":
                            out += texts(s.handle({"type": "dtmf", "digit": k}, 210))
                    else:
                        out += texts(s.handle(p("the first of May nineteen ninety"), 210))
                    out += texts(s.handle(p("yes"), 220))
                    out += texts(s.handle(p("no thanks"), 230))
                    out += texts(s.handle(p("fine"), 240))
                except ValueError as e:
                    return False, str(e)
                bad = [x for x in out if check_wording(x)]
                return not bad, f"{len(out)} lines, bad={bad}"
            CASES.append(Case("H", f"wording scen {scen} keypad {kp}", fn))


def main() -> int:
    dob_cases(); name_cases(); block_cases(); readback_cases(); repeat_digit_cases()
    interrupt_cases(); keypad_cases(); wording_cases()
    rows, by = [], {}
    for c in CASES:
        try:
            ok, info = c.fn()
        except Exception as e:  # a crash is a fail, never a skip
            ok, info = False, f"CRASH {type(e).__name__}: {e}"
        by.setdefault(c.cls, [0, 0])
        by[c.cls][0 if ok else 1] += 1
        rows.append((c.cls, c.name, ok, info))
    total_ok = sum(v[0] for v in by.values())
    lines = [f"# Bench results: {total_ok}/{len(rows)} pass", "", "| Class | Pass | Fail |", "|---|---|---|"]
    lines += [f"| {k} | {v[0]} | {v[1]} |" for k, v in sorted(by.items())]
    lines += ["", "## Failures", ""]
    lines += [f"- {c} {n}: {i}" for c, n, ok, i in rows if not ok] or ["none"]
    Path(__file__).with_name("RESULTS.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines[:14]))
    for c, n, ok, i in rows:
        if not ok:
            print("FAIL", c, n, "|", i[:220])
    return 0 if total_ok == len(rows) else 1


if __name__ == "__main__":
    sys.exit(main())
