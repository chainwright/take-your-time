"""Remembering a caller, only when they ask for it.

At the end of a practice call the line offers to remember how it went. Press 1 and it keeps
one small record: which call, the 0-10 guess before it, the rating or the kind of answer after
it, the day, and how many practices so far. Never the caller's words, never their number.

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
import os
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Callable, Dict, Iterable, Optional

DAYS = 90
FELTS = {"better", "same", "worse", "okay", "hard"}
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
        tmp.write_text(json.dumps(rec))
        os.replace(tmp, p)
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
    """Exactly the fields the line keeps, and nothing else."""
    if not isinstance(rec, dict) or set(rec) != {"scenario", "before", "after", "felt", "day", "practices"}:
        return False
    try:
        date.fromisoformat(rec["day"])
    except (TypeError, ValueError):
        return False
    num = lambda v: v is None or (isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 10)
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
            self.store.forget(k)
            return None
        return rec

    def keep(self, number: str, today: date, scenario: str, before: Optional[int], after: Optional[int],
             felt: Optional[str], practices: int) -> Optional[dict]:
        k = self.key(number)
        if k is None:
            return None
        rec = {"scenario": scenario, "before": before, "after": after, "felt": felt,
               "day": today.isoformat(), "practices": max(1, practices)}
        if not valid(rec):
            return None
        self.store.put(k, rec)
        self.sweep(today)
        return rec

    def forget(self, number: str) -> None:
        k = self.key(number)
        if k is not None:
            self.store.forget(k)

    def sweep(self, today: date) -> int:
        """Drop every record older than `days`, whoever it belongs to."""
        gone = 0
        for k in list(self.store.keys()):
            rec = self.store.get(k)
            if rec is None or not valid(rec) or self._expired(rec, today):
                self.store.forget(k)
                gone += 1
        return gone

    def _expired(self, rec: dict, today: date) -> bool:
        return (today - date.fromisoformat(rec["day"])).days > self.days


# What the caller hears. Coach voice, fixed text, held to the same banned-wording check as every line.
OFFER = "Want me to remember how this went, for next time? Press 1. Or just hang up."
OFFER_KEYS = "Press 1 to keep it, or just hang up."
KEPT = "Done. When you ring from this number again, I'll tell you how this one went. Bye for now."
NOT_KEPT = "Okay. Bye for now."
FORGOTTEN = "Done, I've forgotten it."
FORGET_HINT = "Press 9 and I'll forget it."
PLACES = {"pharmacy": "the pharmacy call", "doctor": "the doctor's call", "bank": "the bank call",
          "own": "your own call"}
_WENT_BACK = {"better": "it went better than you expected", "same": "it went about as you expected",
              "okay": "you said it went okay"}


def welcome_back(rec: dict) -> str:
    """One line for a caller the line remembers. Numbers side by side, no verdict; a call that went
    worse than the guess, or was hard, is not re-told: it gets the line the debrief already uses."""
    place, before, after, felt = PLACES[rec["scenario"]], rec["before"], rec["after"], rec["felt"]
    if felt in ("worse", "hard"):
        last = f"Last time you practised {place}. One hard practice is not a forecast."
    elif before is not None and after is not None:
        last = f"Last time, on {place}, you said {before} before and {after} after."
    elif after is not None:
        last = f"Last time, on {place}, you said {after} out of ten after."
    elif felt in _WENT_BACK:
        last = f"Last time, on {place}, {_WENT_BACK[felt]}."
    else:
        last = f"Last time you practised {place}."
    return f"Welcome back. {last} {FORGET_HINT}"


def greeting(intro: str, rec: Optional[dict]) -> str:
    """The welcome line, with the welcome-back after its first sentence (what the line is)."""
    if not rec:
        return intro
    first, _, rest = intro.partition(". ")
    return f"{first}. {welcome_back(rec)} {rest}".strip() if rest else f"{intro} {welcome_back(rec)}"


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
