"""The bridge: after a practice call, the line can connect the caller to the real number and step out.

The number comes from the caller's keypad, so this is the one place where the line dials
something a stranger chose. Everything here is deny-by-default:

- the caller must ring from a real US/Canada (+1) or UK (+44) number; anonymous callers get no bridge;
- the number typed must be in the caller's own country, and an ordinary one: no premium, no
  shared-cost, no personal-numbering, no directory enquiries, no Caribbean or Pacific +1 codes;
- emergency numbers are never dialled by the line: the caller is told to hang up and call them;
  so are the helplines and short numbers of either country (988, 116 123, 111, 101…), which work from
  any phone and should see the caller, not this line's hop;
- one bridge per caller a day, and a small cap for the whole line a day;
- the line's own number is refused, so it cannot ring itself.

Nothing on the bridged leg is recorded or transcribed; the log keeps a short hash of the number.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from dataclasses import dataclass
from typing import Optional

EMERGENCY = {"911", "999", "112", "000", "1911", "1999", "1112"}
DIAL_YOURSELF = {"988", "1988", "111", "101", "105", "119", "116123", "116111", "08001111", "211", "311", "411", "511", "711", "811"}

# +1 area codes that are not US or Canada (Caribbean, Atlantic and Pacific NANP members) and the
# non-geographic codes where the caller cannot know the price: toll-fraud's usual targets.
NANP_DENY = {
    "242", "246", "264", "268", "284", "340", "345", "441", "473", "649", "658", "664", "670",
    "671", "684", "721", "758", "767", "784", "809", "829", "849", "868", "869", "876",
    "500", "521", "522", "523", "524", "525", "526", "527", "528", "529", "533", "544", "566",
    "577", "588", "600", "700", "710", "900",
}
NANP_DENY_EXCHANGE = {"976", "555"}

# UK national numbers (after the 0) allowed: geographic 01/02, standard-rate 03, mobiles 07
# except 070 (personal numbering) and 076 (pagers), and freephone 0800/0808.
UK_ALLOW = ("1", "2", "3", "7", "800", "808")
UK_DENY = ("70", "76")

PER_CALLER_DAY = int(os.environ.get("TYT_BRIDGES_PER_CALLER", "1"))
PER_LINE_DAY = int(os.environ.get("TYT_BRIDGES_PER_DAY", "20"))


@dataclass(frozen=True)
class Verdict:
    ok: bool
    reason: str                  # ok | emergency | yourself | anonymous | format | foreign | premium | self | cap
    e164: Optional[str] = None


def _country(caller: str) -> Optional[str]:
    if not caller or not caller.startswith("+"):
        return None
    d = caller[1:]
    if not d.isdigit():
        return None
    if d.startswith("1") and len(d) == 11:
        return "1"
    if d.startswith("44") and 11 <= len(d) <= 12:
        return "44"
    return None


def check(caller: str, typed: str, own_number: str = "") -> Verdict:
    """May the line connect this caller to the number they typed? Pure: no counters touched."""
    digits = "".join(c for c in (typed or "") if c.isdigit())
    if digits in EMERGENCY:
        return Verdict(False, "emergency")
    if digits in DIAL_YOURSELF:
        return Verdict(False, "yourself")
    cc = _country(caller)
    if cc is None:
        return Verdict(False, "anonymous")
    if not digits:
        return Verdict(False, "format")

    if cc == "1":
        if len(digits) == 11 and digits.startswith("1"):
            digits = digits[1:]
        if digits.startswith("011") or digits.startswith("00"):
            return Verdict(False, "foreign")
        if len(digits) != 10:
            return Verdict(False, "format")
        area, exch = digits[:3], digits[3:6]
        if area[0] in "01" or exch[0] in "01" or area[1:] == "11":
            return Verdict(False, "format")
        if area in NANP_DENY or exch in NANP_DENY_EXCHANGE:
            return Verdict(False, "premium")
        e164 = "+1" + digits
    else:
        if digits.startswith("00"):
            return Verdict(False, "foreign")
        if digits.startswith("44"):
            digits = "0" + digits[2:]
        if not digits.startswith("0"):
            return Verdict(False, "format")
        nat = digits[1:]
        if not 9 <= len(nat) <= 10:
            return Verdict(False, "format")
        if nat.startswith(UK_DENY) or not nat.startswith(UK_ALLOW):
            return Verdict(False, "premium")
        e164 = "+44" + nat

    if own_number and e164 == own_number:
        return Verdict(False, "self")
    return Verdict(True, "ok", e164)


_USED: dict = {}     # (day, the caller's tag) -> count; (day, "") -> line total. Never the number itself


def _day(now: Optional[float]) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(now if now is not None else time.time()))


def allow(caller: str, typed: str, own_number: str = "", now: Optional[float] = None) -> Verdict:
    """check(), then the daily caps; counts the bridge only when it is allowed."""
    v = check(caller, typed, own_number)
    if not v.ok:
        return v
    day = _day(now)
    for k in [k for k in _USED if k[0] != day]:
        del _USED[k]
    who = tag(caller)
    if _USED.get((day, who), 0) >= PER_CALLER_DAY or _USED.get((day, ""), 0) >= PER_LINE_DAY:
        return Verdict(False, "cap")
    _USED[(day, who)] = _USED.get((day, who), 0) + 1
    _USED[(day, "")] = _USED.get((day, ""), 0) + 1
    return v


def give_back(caller: str, now: Optional[float] = None) -> None:
    """Nobody answered: that was not the caller's one connected call of the day."""
    day = _day(now)
    for k in ((day, tag(caller)), (day, "")):
        if _USED.get(k, 0) > 0:
            _USED[k] -= 1


def on() -> bool:
    """The bridge to the real number is off unless TYT_BRIDGE=1."""
    return os.environ.get("TYT_BRIDGE") == "1"


def own_number() -> str:
    return os.environ.get("TYT_NUMBER", "")


def offerable(caller: str, now: Optional[float] = None) -> bool:
    """Worth offering at all: the bridge is on, the caller's number is one the line can match a
    country to, and neither daily cap is spent. The number they type is checked when they type it."""
    if not on() or _country(caller) is None:
        return False
    day = _day(now)
    return _USED.get((day, tag(caller)), 0) < PER_CALLER_DAY and _USED.get((day, ""), 0) < PER_LINE_DAY


_TAG_KEY = secrets.token_bytes(32)


def tag(e164: str) -> str:
    """What the log keeps instead of the number: an HMAC under the memory's secret (TYT_MEMORY_KEY),
    so the same number tags the same across restarts, but trying every number gets nowhere without
    the secret. Without it, a key that lives only as long as the process."""
    key = os.environ.get("TYT_MEMORY_KEY", "").encode() or _TAG_KEY
    return hmac.new(key, ("tyt-bridge:" + e164).encode(), hashlib.sha256).hexdigest()[:10]


def aloud(e164: str) -> str:
    """The number as people say it, in groups, so a wrong key is heard before a stranger's phone rings."""
    if e164.startswith("+1"):
        n = e164[2:]
        groups = [n[:3], n[3:6], n[6:]]
    else:
        n = "0" + e164[3:]
        groups = [n[:5], n[5:8], n[8:]]
    return ", ".join(" ".join(g) for g in groups if g)


# What the caller hears when the real call did not go through. Before, there was nothing after <Dial>:
# a busy surgery sounded like being hung up on, by the line that was built against exactly that.
NO_ANSWER = {
    "busy": "That number is busy right now. It happens. You can ring this line again when you want another go.",
    "no-answer": "Nobody picked up. It happens. You can ring this line again when you want another go.",
    "failed": "That call didn't go through. Check the number, and ring this line again when you want another go.",
}


def rang_twiml(status: str) -> str:
    line = NO_ANSWER.get(status)
    said = f'<Say voice="Polly.Joanna-Neural">{line}</Say>' if line else ""
    return f'<?xml version="1.0" encoding="UTF-8"?><Response>{said}<Hangup/></Response>'


def dial_twiml(e164: str, caller_id: str, timeout_s: int = 45, limit_s: int = 7200, action: str = "") -> str:
    """Connect and step out: no record, no transcription, no stream on this leg. Two hours, because a
    bank's queue can take one; the limit is there so a forgotten call does not run all day."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?><Response>'
        f'<Dial callerId="{caller_id}" timeout="{int(timeout_s)}" timeLimit="{int(limit_s)}" answerOnBridge="true"'
        + (f' action="{action}"' if action else "") + ">"
        f"<Number>{e164}</Number></Dial></Response>"
    )
