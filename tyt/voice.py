"""Claude as the receptionist's voice, inside hard rails.

The call structure (what to ask, which date to read back) stays in code. Claude
only re-words that line in the chosen manner and, if the caller said something
off-script, answers it in one short sentence first. Anything that breaks a rail
falls back to the scripted line:
  * banned wording (receptionist.BANNED) -> scripted line
  * after the caller's answer to the one open question (own call, `no_echo`), three or more
    of the caller's words in a row that the line itself does not contain -> scripted line.
    That answer is never said back (own.py); on 21.12 a rewording did ("I'm glad any morning
    next week suits you", call ...5f60ae).
  * a read-back date that isn't repeated word for word -> scripted line
  * a result, a price, opening hours, advice about medicine, or "I'm a real person" -> scripted line
  * a question the line asks and the rewording drops (name, date of birth) -> scripted line
  * longer than 35 words, empty, refusal, timeout, API error -> scripted line
Silence nudges never go through the model: their wording is fixed.

The caller must not sit in silence for this step. `Ahead` asks for the wording while Relay
is still deciding that the turn has ended, and gives one request BUDGET_S from its start:
past that the scripted line is spoken at once. The connection is opened when the call
starts (`warm`) and kept between turns.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from dataclasses import dataclass
from typing import Optional

from .receptionist import check_wording

log = logging.getLogger("tyt.voice")

MANNERS = {
    "warm": "Warm and unhurried, like a kind receptionist who has all day.",
    "neutral": "Plain and businesslike, polite, no small talk.",
    "busy": ("Brisk and a little distracted, like a busy receptionist at 8am. "
             "Still polite, never rude, never rushing the caller's words."),
}

SYSTEM = """You voice a receptionist in a phone-call PRACTICE line for adults who stammer (stutter).
Rewrite the LINE you are given so it sounds natural in the requested manner. Rules:
- Keep its meaning and keep any quoted date or name exactly as written.
- One or two short sentences, at most 30 words. Plain spoken English, no lists, no emoji.
- Never finish or guess the caller's words. Never comment on how they speak.
- Never say: relax, calm down, take a breath, slow down, well done, great job, fluent, smooth.
- If CALLER asked something off-script, answer it in a few words first, then say the LINE.
  You have no calendar, prices or opening hours: never say yes or no to them. Name what they asked and say it will be checked,
  e.g. "Friday, I'll check that for you." Never answer with only "of course" or "sure".
- If CALLER asks whether you are a robot, a machine or a person: you are an AI. Say so plainly, then say the LINE.
Return only the words to speak."""

# Added to the request when the LINE acknowledges the caller's answer to the call's open question.
NO_ECHO = ("Do not repeat or name any of the CALLER's words. The LINE already takes their answer in; "
           "say it back in no form, not even as \"glad that suits you\".")


# One question about the caller's last words, asked while they are quiet (Session.ask_halfway).
HALFWAY = """A person who stammers is on the phone and has gone silent. You see the question they were asked and the words so far, from a speech recogniser that puts a full stop after any silence, so punctuation means nothing.
Answer with one word.
open: the words stop inside a sentence; grammar says something must follow ("I'm calling about", "and then I have", "I'd like to know if").
whole: someone could have stopped there on purpose, even if it is short or more could be added ("I need to cancel my appointment", "a repeat prescription", "yes it is")."""


@dataclass
class Ctx:
    line: str                     # the scripted line (also the fallback)
    must_keep: Optional[str] = None   # e.g. "the 3rd of March, 1985"
    caller: str = ""
    place: str = ""
    manner: str = "warm"
    no_echo: bool = False         # the caller's words must not be said back (answer to the open question)


# The SDK's HTTP client drops a connection that has been idle for 5 s. The receptionist speaks
# every 5-40 s, so every request opened a new TCP and TLS connection first (on the Mac's
# network of 20.12 the TCP connect alone took 0.02-0.64 s). Kept for this long instead.
KEEPALIVE_S = 90.0


class ClaudeVoice:
    def __init__(self, timeout_s: float = 2.5):
        import anthropic
        self.anthropic = anthropic
        self.client = anthropic.AsyncAnthropic(timeout=timeout_s, max_retries=0, **_kept_open(anthropic))
        self.model = os.environ.get("TYT_MODEL", "claude-haiku-5-5")   # the live line runs on it; answer waits in bench/ANSWER_WAIT were measured on it
        self.timeout_s = timeout_s

    async def warm(self) -> bool:
        """Open the connection before the first line needs it. A model-list GET: no tokens, no caller data."""
        try:
            await asyncio.wait_for(self.client.models.list(limit=1), self.timeout_s)
            return True
        except Exception as e:      # a warm-up must never matter to the call
            log.info("voice warm-up failed: %s", type(e).__name__)
            return False

    async def say(self, ctx: Ctx) -> str:
        try:
            text = await asyncio.wait_for(self._ask(ctx), self.timeout_s)
        except asyncio.TimeoutError:
            log.warning("voice timeout; scripted line used")
            return ctx.line
        except self.anthropic.APIError as e:
            log.warning("voice API error %s; scripted line used", type(e).__name__)
            return ctx.line
        return vet(text, ctx)

    async def stops_halfway(self, question: str, words: str) -> bool:
        """Does the sentence stop inside itself? Any failure is "no": the line answers as it would have."""
        try:
            r = await asyncio.wait_for(self.client.messages.create(
                model=self.model, max_tokens=200, system=HALFWAY, output_config={"effort": "low"},
                messages=[{"role": "user", "content": f"Question: {question}\nWords: {words.rstrip('.?! ')}."}]), self.timeout_s)
        except (asyncio.TimeoutError, self.anthropic.APIError) as e:
            log.info("halfway check: %s", type(e).__name__)
            return False
        return "".join(b.text for b in r.content if b.type == "text").strip().lower().rstrip(".") == "open"

    async def _ask(self, ctx: Ctx) -> str:
        user = (f"PLACE: {ctx.place}\nMANNER: {MANNERS.get(ctx.manner, MANNERS['warm'])}\n"
                f"CALLER just said: {ctx.caller or '(nothing)'}\nLINE: {ctx.line}")
        if ctx.no_echo:
            user += f"\n{NO_ECHO}"
        r = await self.client.beta.messages.create(
            model=self.model,
            max_tokens=300,
            system=SYSTEM,
            output_config={"effort": "low"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            messages=[{"role": "user", "content": user}],
        )
        if r.stop_reason == "refusal":
            return ""
        return " ".join(b.text for b in r.content if b.type == "text").strip()


def _kept_open(anthropic) -> dict:
    """Client arguments for a connection that outlives the pause between two turns."""
    try:
        limits = type(anthropic.DEFAULT_CONNECTION_LIMITS)(
            max_connections=20, max_keepalive_connections=4, keepalive_expiry=KEEPALIVE_S)
        return {"http_client": anthropic.DefaultAsyncHttpxClient(limits=limits)}
    except Exception as e:          # another SDK version: the default client still works
        log.warning("voice: default HTTP client used (%s)", type(e).__name__)
        return {}


# How long one wording request may take, from its start, before the scripted line is spoken
# instead. Measured 20.12 on the hosted line (selfcall5): twelve requests, 478-773 ms. 1.2 s
# is half as much again as the slowest; the old 2.5 s was reached by ten of eleven requests
# on the Mac's network (selfcall4), each time as 2.5 s of dead air before the same scripted line.
BUDGET_S = 1.2
EARLY_CAP = 60      # early requests per call: a call has about a dozen receptionist turns


def _same_turn(ctx: Ctx) -> tuple:
    """Two contexts with this key get the same wording: Relay's final transcript may differ
    from its last partial in case and punctuation only."""
    return (ctx.line, ctx.must_keep, ctx.place, ctx.manner, ctx.no_echo,
            " ".join(_words(ctx.caller)))


class Ahead:
    """One call's wording requests: asked early, never waited for past the budget.

    start(ctx)  the caller's words have stopped moving and this is what the receptionist
                would answer: ask now. Other words than last time replace that request.
    say(ctx)    the turn has ended. The early request for the same line and words is used:
                ready -> at once; still running -> waited for until BUDGET_S after its start;
                over that, failed, or none and the new one is slow -> the scripted line.
    `voice` is anything with `async say(ctx) -> str` that returns vetted words.

    A request that is no longer wanted is left to finish (the voice has its own timeout) and
    its answer is thrown away: cancelling it mid-response would close the HTTP/1.1 connection,
    and the next request would have to open a new one.
    """

    def __init__(self, voice, budget_s: float = BUDGET_S, cap: int = EARLY_CAP, clock=time.monotonic):
        self.voice, self.budget_s, self.cap, self.clock = voice, budget_s, cap, clock
        self._key: Optional[tuple] = None
        self._task: Optional[asyncio.Task] = None
        self._unwanted: set = set()
        self._at = 0.0
        self.asked_early = self.used = self.late = self.failed = 0
        self.last = {"ahead": False, "late": False}

    def _begin(self, ctx: Ctx, key: tuple) -> None:
        self._drop()
        self._key, self._at = key, self.clock()
        self._task = asyncio.ensure_future(self.voice.say(ctx))
        self._task.add_done_callback(lambda t: t.cancelled() or t.exception())   # never "exception was never retrieved"

    def _drop(self) -> None:
        self._leave(self._task)
        self._key = self._task = None

    def _leave(self, task: Optional[asyncio.Task]) -> None:
        if task is not None and not task.done():
            self._unwanted.add(task)
            task.add_done_callback(self._unwanted.discard)

    def start(self, ctx: Ctx) -> bool:
        key = _same_turn(ctx)
        if (key == self._key and self._task is not None) or self.asked_early >= self.cap:
            return False
        self._begin(ctx, key)
        self.asked_early += 1
        return True

    async def say(self, ctx: Ctx) -> str:
        key = _same_turn(ctx)
        early = key == self._key and self._task is not None
        if not early:
            self._begin(ctx, key)
        task, left = self._task, self._at + self.budget_s - self.clock()
        self._key = self._task = None
        self.last = {"ahead": early, "late": False}
        if not task.done() and left > 0:
            await asyncio.wait({task}, timeout=left)
        if not task.done():
            self._leave(task)
            self.late += 1
            self.last["late"] = True
            log.warning("voice over its %.1f s budget; scripted line used", self.budget_s)
            return ctx.line
        if task.cancelled() or task.exception() is not None:
            self.failed += 1
            log.warning("voice failed (%s); scripted line used",
                        "cancelled" if task.cancelled() else type(task.exception()).__name__)
            return ctx.line
        self.used += early
        return task.result()

    def counts(self) -> dict:
        """For the call log. No words."""
        return {"asked_early": self.asked_early, "used": self.used, "late": self.late, "failed": self.failed}

    def close(self) -> None:
        """The call is over: nothing is waited for any more."""
        self._drop()
        for t in list(self._unwanted):
            t.cancel()


# The line has no records, prices, opening hours or medical knowledge, so nothing it says may sound as if it had.
# The prompt asks for this too; here it holds when the model does not.
CLAIMS = re.compile(
    r"\b(?:guarantee\w*|promise\w*|definitely|for sure|free of charge|(?<!whether )it'?s free|diagnos\w*|"
    r"results? (?:are|is|were|was|came back|have come back|look|looks) (?:all )?(?:in|back|ready|clear|normal|fine|negative|positive|good|ok|okay)|"
    r"came back (?:clear|normal|negative|positive|fine)|nothing (?:to worry|serious)|no need to worry|all (?:fine|clear)|"
    r"(?:has|have|is|was|are|were)(?: been)? (?:approved|declined|refused|blocked|refunded|ready|signed|in stock)|"
    r"(?:we're|we are|we'll be) (?:open|closed)|open (?:until|till|from)|"
    r"you (?:can|could|should|must|need to|don't need to) (?:stop|take|skip|keep|carry on|drink|drive|eat|fast|double)|"
    r"(?<!whether )(?<!if )it'?s (?:perfectly |quite |completely )?(?:safe|normal|fine|okay|ok|serious|not serious)|"
    r"(?:i'm|i am|you're (?:speaking|talking) (?:to|with)) (?:a |an )?(?:real|actual|live|human|person)\b)"
    r"|[£$€]\s?\d|\b\d+ (?:pounds?|dollars?|percent)\b", re.I)
# "Can I stop taking them if I feel better?" - "Of course, I can help with that." is heard as a yes.
_ADVICE = re.compile(r"\b(?:tak(?:e|ing)|stop|skip|dos(?:e|age)|tablets?|pills?|medicine|medication|alcohol|drink\w*|driv(?:e|ing)|eat|fast|safe|"
                     r"serious|normal|dangerous|worr(?:y|ied)|pregnan\w*|side effects?)\b", re.I)
_AGREES = re.compile(r"^\W*(?:yes|yeah|yep|no|nope|sure|of course|certainly|absolutely|definitely|okay|ok|right|fine|that's (?:fine|okay|ok|right))\b", re.I)


def _oversteps(t: str, ctx: Ctx) -> bool:
    """Does the rewording say something the line cannot know, or leave out what it had to ask?"""
    if any(m.group(0).lower() not in ctx.line.lower() for m in CLAIMS.finditer(t.replace("’", "'"))):
        return True
    if _ADVICE.search(ctx.caller) and _AGREES.match(t) and not _AGREES.match(ctx.line):
        return True
    if "?" in ctx.line and "?" not in t:
        return True
    return any(w in ctx.line.lower() and w not in t.lower() for w in ("name", "birth"))


def vet(text: str, ctx: Ctx) -> str:
    """Return `text` only if it passes every rail; otherwise the scripted line."""
    t = (text or "").strip().strip('"')
    if not t or len(t.split()) > 35 or check_wording(t):
        return ctx.line
    if re.search(r"\d\s?/\s?\d", t):      # the recogniser's "03/03/1985", read out beside the date itself
        return ctx.line
    if ctx.must_keep and ctx.must_keep not in t:
        return ctx.line
    if _oversteps(t, ctx):
        return ctx.line
    if ctx.no_echo and echoes(t, ctx.caller, ctx.line):
        return ctx.line
    return t


ECHO_RUN = 3     # this many of the caller's words in a row, said back, is an echo


def _words(text: str) -> list:
    """Lower-case words, punctuation dropped; "I've" and "I have" stay different words."""
    return re.findall(r"[a-z0-9']+", (text or "").lower().replace("’", "'"))


def _runs(words: list, n: int = ECHO_RUN) -> set:
    return {tuple(words[i:i + n]) for i in range(len(words) - n + 1)}


def echoes(text: str, caller: str, line: str) -> bool:
    """True if `text` says back ECHO_RUN or more consecutive words of `caller` that `line`
    does not already contain. Case and punctuation do not count."""
    said_back = _runs(_words(text)) & _runs(_words(caller))
    return bool(said_back - _runs(_words(line)))
