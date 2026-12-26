"""Remembering a caller, only when they ask for it.

At the end of a practice call the line offers to remember how it went. Press 1 and it keeps
one small record: which call; the worry named before it (one of three, or "other"), how sure
the caller was of it, 0-10, and whether it happened (yes, no, partly); or, when the worry was
skipped, the 0-10 rating after it; the kind of answer; the day; how many practices so far;
and, once they have said yes to "Did you make the real call?" on a later call, how many times,
with a mark that they have told us since this practice, so one real call is never asked about
again and counted twice.
Never the caller's words, never their number. A record written before the worry question
(six fields, no worry) is still read, and recalled as it was then.

The record's key is an HMAC-SHA256 of the number with a server secret (TYT_MEMORY_KEY). With
no secret the line remembers nobody and offers nothing. A record not saved again for DAYS days
is gone: it is dropped when read, and swept whenever anything is saved.

Storage is behind get / put / forget (and keys, for the sweep):
  - Dict: this process only, for tests and a local server;
  - Files: one small JSON file per key in a directory (TYT_MEMORY_DIR). On Modal the directory
    is a Volume (deploy/modal_app.py), which survives restarts and redeploys.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Callable, Dict, Iterable, Optional

log = logging.getLogger("tyt.memory")
DAYS = 90
FELTS = {"better", "same", "worse", "okay", "hard"}
WORRIES = {"impatient", "name", "hang_up", "other"}   # "other": the caller's own words, never kept
HAPPENED = {"yes", "no", "partly"}
_OLD_FIELDS = {"scenario", "before", "after", "felt", "day", "practices"}
_FIELDS = _OLD_FIELDS | {"worry", "sure", "happened"}
_REAL_FIELDS = _FIELDS | {"reals"}   # how many times "yes" to "Did you make the real call?"; only a count
_TOLD_FIELDS = _REAL_FIELDS | {"told"}   # and the last yes came after the practice in this record: not asked again
SCENARIOS = {"pharmacy", "doctor", "bank", "own"}   # "own": only that it was their own call, never what it was
_KEY = re.compile(r"[0-9a-f]{64}")
# Twilio's From for a withheld number ("anonymous" and the digits it maps it to), browser
# clients ("client:tester"): none of these is one person's phone.
_PHONE = re.compile(r"\+\d{8,15}")
_ANONYMOUS = {"+266696687", "+7378742833", "+2562533", "+8656696", "+86282452253"}


class DictStore:
    """In memory, for tests and a local server. Lost when the process ends."""

    def __init__(self) -> None:
        self.data: Dict[str, dict] = {}

    def get(self, key: str) -> Optional[dict]:
        rec = self.data.get(key)
        return dict(rec) if rec is not None else None

    def put(self, key: str, rec: dict) -> None:
        self.data[key] = dict(rec)

    def forget(self, key: str) -> None:
        self.data.pop(key, None)

    def keys(self) -> Iterable[str]:
        return list(self.data)


class FileStore:
    """One JSON file per key. `after_write` runs after every change (Modal: commit the Volume)."""

    def __init__(self, root: str, after_write: Optional[Callable[[], None]] = None) -> None:
        self.root = Path(root)
        self.after_write = after_write

    def _path(self, key: str) -> Path:
        if not _KEY.fullmatch(key):
            raise ValueError("not a memory key")
        return self.root / f"{key}.json"

    def get(self, key: str) -> Optional[dict]:
        try:
            return json.loads(self._path(key).read_text())
        except (OSError, ValueError):
            return None

    def put(self, key: str, rec: dict) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        p = self._path(key)
        tmp = p.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(rec))
            os.replace(tmp, p)
        except OSError:
            tmp.unlink(missing_ok=True)       # said not to be kept, so nothing of it may stay
            raise
        self._wrote()

    def forget(self, key: str) -> None:
        try:
            os.remove(self._path(key))
        except FileNotFoundError:
            return
        self._wrote()

    def keys(self) -> Iterable[str]:
        if not self.root.is_dir():
            return []
        return [p.stem for p in self.root.glob("*.json") if _KEY.fullmatch(p.stem)]

    def _wrote(self) -> None:
        if self.after_write is not None:
            try:
                self.after_write()
            except Exception:       # the file is written; a failed commit must not end the call
                pass


def valid(rec: object) -> bool:
    """Exactly the fields the line keeps, and nothing else: today's nine, or the six of a
    record kept before the worry question."""
    if not isinstance(rec, dict) or set(rec) not in (_FIELDS, _OLD_FIELDS, _REAL_FIELDS, _TOLD_FIELDS):
        return False
    if "reals" in rec and not (isinstance(rec["reals"], int) and not isinstance(rec["reals"], bool)
                               and rec["reals"] >= 1):
        return False
    if "told" in rec and rec["told"] is not True:
        return False
    try:
        date.fromisoformat(rec["day"])
    except (TypeError, ValueError):
        return False
    num = lambda v: v is None or (isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 10)
    one_of = lambda v, allowed: v is None or (isinstance(v, str) and v in allowed)
    if set(rec) != _OLD_FIELDS and not (one_of(rec["worry"], WORRIES) and num(rec["sure"])
                                    and one_of(rec["happened"], HAPPENED)):
        return False
    return (rec["scenario"] in SCENARIOS and num(rec["before"]) and num(rec["after"])
            and (rec["felt"] is None or rec["felt"] in FELTS)
            and isinstance(rec["practices"], int) and rec["practices"] >= 1)


@dataclass
class Memory:
    store: object
    secret: str
    days: int = DAYS

    def key(self, number: str) -> Optional[str]:
        """The record's key for a phone number, or None when the From is nobody's own phone."""
        number = (number or "").strip()
        if not _PHONE.fullmatch(number) or number in _ANONYMOUS:
            return None
        return hmac.new(self.secret.encode(), number.encode(), hashlib.sha256).hexdigest()

    def recall(self, number: str, today: date) -> Optional[dict]:
        k = self.key(number)
        if k is None:
            return None
        rec = self.store.get(k)
        if rec is None:
            return None
        if not valid(rec) or self._expired(rec, today):
            self._drop(k)
            return None
        return rec

    # A full or read-only disk must not end somebody's call, and must not be called a success.
    def _put(self, k: str, rec: dict) -> bool:
        try:
            self.store.put(k, rec)
            return True
        except OSError as e:
            log.warning("memory not written: %s", type(e).__name__)
            return False

    def _drop(self, k: str) -> bool:
        try:
            self.store.forget(k)
            return True
        except OSError as e:
            log.warning("memory not removed: %s", type(e).__name__)
            return False

    def keep(self, number: str, today: date, scenario: str, before: Optional[int], after: Optional[int],
             felt: Optional[str], practices: int, worry: Optional[str] = None, sure: Optional[int] = None,
             happened: Optional[str] = None, reals: int = 0) -> Optional[dict]:
        k = self.key(number)
        if k is None:
            return None
        rec = {"scenario": scenario, "before": before, "after": after, "felt": felt,
               "day": today.isoformat(), "practices": max(1, practices),
               "worry": worry, "sure": sure, "happened": happened}
        if reals:
            rec["reals"] = reals
        if not valid(rec):
            return None
        if not self._put(k, rec):
            return None
        self.sweep(today)
        return rec

    def made_real_call(self, number: str, today: date) -> Optional[int]:
        """A "yes" to "Did you make the real call?" from a caller who asked to be remembered: one
        more on the count in their record, and the mark that this practice has had its answer; nothing
        else (no date, no which call). A new practice, kept, starts without the mark. The record's
        day is not moved: it is the day of the practice. -> the new count, or None (no record)."""
        rec = self.recall(number, today)
        if rec is None:
            return None
        if rec.get("told"):            # another call from this phone, at the same time, has already said it
            return rec["reals"]
        rec = dict(rec, reals=rec.get("reals", 0) + 1, told=True)
        if not valid(rec) or not self._put(self.key(number), rec):
            return None
        return rec["reals"]

    def forget(self, number: str) -> bool:
        """True when nothing is kept about this number any more."""
        k = self.key(number)
        return k is None or self._drop(k)

    def sweep(self, today: date) -> int:
        """Drop every record older than `days`, whoever it belongs to."""
        gone = 0
        for k in list(self.store.keys()):
            rec = self.store.get(k)
            if rec is None or not valid(rec) or self._expired(rec, today):
                gone += self._drop(k)
        return gone

    def _expired(self, rec: dict, today: date) -> bool:
        return (today - date.fromisoformat(rec["day"])).days > self.days


# What the caller hears. Coach voice, fixed text, held to the same banned-wording check as every line.
# "And say it": whoever rings from this phone next will hear it, so that is part of the question.
OFFER = "Want me to remember how this went, and say it when this phone calls again? Press 1. Or hang up."
OFFER_KEYS = "Press 1 to keep it, or just hang up."
KEPT = "Done. When you ring from this number again, I'll tell you how this one went. Bye for now."
NOT_KEPT = "Okay. Bye for now."
NOT_SAVED = "I couldn't save that just now, so I won't remember this one. Bye for now."
FORGOTTEN = "Done, I've forgotten it."
NOT_FORGOTTEN = "I couldn't forget it just now. Press 9 to try that again."
FORGET_HINT = "Press 9 and I'll forget it."
PLACES = {"pharmacy": "the pharmacy call", "doctor": "the doctor's call", "bank": "the bank call",
          "own": "your own call"}
_WENT_BACK = {"better": "it went better than you expected", "same": "it went about as you expected",
              "okay": "you said it went okay"}
# The worry in the line's own words (session.py says the same ones in the debrief).
WORRIED = {"impatient": "they'd get impatient", "name": "you wouldn't get your name out",
           "hang_up": "they'd hang up"}
_HAPPENED_BACK = {"no": "it didn't happen", "partly": "it partly happened", "yes": "it happened"}
# Asked of a caller whose record has the worry fields: the one
# outcome that matters is the real call. Keys answer it; the menu follows the answer.
REAL_ASK = "Did you make the real call? One yes, two not yet."
REAL_YES = "Good to hear."
_NTH = {2: "second", 3: "third", 4: "fourth", 5: "fifth", 6: "sixth", 7: "seventh", 8: "eighth", 9: "ninth", 10: "tenth"}


def real_yes(count: Optional[int]) -> str:
    """"Good to hear.", and from the second "yes" on, which one this is. What the line knows is
    only how often the caller said yes here, so that is what it says: not "your second real call"."""
    if count is None or count < 2:
        return REAL_YES
    nth = _NTH.get(count)
    return f"{REAL_YES} That's the {nth} real call you've told me about." if nth else \
        f"{REAL_YES} That's {count} real calls you've told me about."
REAL_NOT_YET = "That's fine."


def asks(rec: Optional[dict]) -> bool:
    """A record kept since the worry question: the welcome-back asks about the real call, until
    the caller says they have made it. Asked again after that, one real call became two."""
    return bool(rec) and "happened" in rec and not rec.get("told")


def _worry_back(rec: dict) -> str:
    w, n, h = rec["worry"], rec["sure"], _HAPPENED_BACK.get(rec["happened"])
    if n is not None:
        fear = f"you were {n} sure {WORRIED[w]}" if w in WORRIED else f"you were {n} sure of what you feared"
    else:
        fear = f"you were worried {WORRIED[w]}" if w in WORRIED else "you named a worry"
    return f"Last time {fear}, and {h}." if h else f"Last time {fear}."


def welcome_back(rec: dict) -> str:
    """One line for a caller the line remembers. Numbers side by side, no verdict; a call that went
    worse than the guess, or was hard, is not re-told: it gets the line the debrief already uses.
    A record with the worry says the worry, how sure, and whether it happened; never words of the
    caller's own (an "other" worry is "what you feared"). Then it asks about the real call."""
    place, before, after, felt = PLACES[rec["scenario"]], rec["before"], rec["after"], rec["felt"]
    if felt in ("worse", "hard"):
        last = f"Last time you practised {place}. One hard practice is not a forecast."
    elif rec.get("worry"):
        last = _worry_back(rec)
    elif before is not None and after is not None:
        last = f"Last time, on {place}, you said {before} before and {after} after."
    elif after is not None:
        last = f"Last time, on {place}, you said {after} out of ten after."
    elif felt in _WENT_BACK:
        last = f"Last time, on {place}, {_WENT_BACK[felt]}."
    else:
        last = f"Last time you practised {place}."
    if asks(rec):
        return f"Welcome back. {last} {FORGET_HINT} {REAL_ASK}"
    return f"Welcome back. {last} {FORGET_HINT}"


def greeting(intro: str, rec: Optional[dict]) -> str:
    """The welcome line, with the welcome-back after its first sentence (what the line is).
    When the welcome-back asks about the real call, the greeting ends on that question and
    the rest of the intro (`after_answer`) is said once it is answered (session, real_call)."""
    if not rec:
        return intro
    first, _, rest = intro.partition(". ")
    if asks(rec):
        return f"{first}. {welcome_back(rec)}" if rest else f"{intro} {welcome_back(rec)}"
    return f"{first}. {welcome_back(rec)} {rest}".strip() if rest else f"{intro} {welcome_back(rec)}"


def after_answer(intro: str) -> str:
    """The intro after its first sentence: what follows the answer to REAL_ASK."""
    first, _, rest = intro.partition(". ")
    return rest or intro


_STORE: Optional[object] = None
on_write: Optional[Callable[[], None]] = None     # deploy/modal_app.py sets this to commit the Volume


def line_memory() -> Optional[Memory]:
    """The live line's memory, or None (off) when TYT_MEMORY_KEY is not set."""
    global _STORE
    secret = os.environ.get("TYT_MEMORY_KEY", "")
    if not secret:
        return None
    if _STORE is None:
        root = os.environ.get("TYT_MEMORY_DIR", "")
        _STORE = FileStore(root, after_write=lambda: on_write and on_write()) if root else DictStore()
    return Memory(_STORE, secret)


def line_greeting(intro: str, number: str, today: Optional[date] = None) -> str:
    """The TwiML welcome for this caller (server /voice): the intro, plus the welcome-back if remembered."""
    mem = line_memory()
    return greeting(intro, mem.recall(number, today or date.today()) if mem else None)
