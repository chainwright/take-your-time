"""Claude as the receptionist's voice, inside hard rails.

The call structure (what to ask, which date to read back) stays in code. Claude
only re-words that line in the chosen manner and, if the caller said something
off-script, answers it in one short sentence first. Anything that breaks a rail
falls back to the scripted line:
  * banned wording (STAMMA editorial guidance) -> scripted line
  * a read-back date that isn't repeated word for word -> scripted line
  * longer than 35 words, empty, refusal, timeout, API error -> scripted line
Silence nudges never go through the model: their wording is fixed.
"""
from __future__ import annotations

import asyncio
import logging
import os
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
Return only the words to speak."""


@dataclass
class Ctx:
    line: str                     # the scripted line (also the fallback)
    must_keep: Optional[str] = None   # e.g. "the 3rd of March, 1985"
    caller: str = ""
    place: str = ""
    manner: str = "warm"


class ClaudeVoice:
    def __init__(self, timeout_s: float = 2.5):
        import anthropic
        self.anthropic = anthropic
        self.client = anthropic.AsyncAnthropic(timeout=timeout_s, max_retries=0)
        self.model = os.environ.get("TYT_MODEL", "claude-opus-5-5")
        self.timeout_s = timeout_s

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

    async def _ask(self, ctx: Ctx) -> str:
        user = (f"PLACE: {ctx.place}\nMANNER: {MANNERS.get(ctx.manner, MANNERS['warm'])}\n"
                f"CALLER just said: {ctx.caller or '(nothing)'}\nLINE: {ctx.line}")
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


def vet(text: str, ctx: Ctx) -> str:
    """Return `text` only if it passes every rail; otherwise the scripted line."""
    t = (text or "").strip().strip('"')
    if not t or len(t.split()) > 35 or check_wording(t):
        return ctx.line
    if ctx.must_keep and ctx.must_keep not in t:
        return ctx.line
    return t
