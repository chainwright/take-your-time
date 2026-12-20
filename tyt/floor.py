"""Floor holder: decides when the caller has finished, and what to do in silence.

ConversationRelay caps `turnMinSilence` at 2 s and `speechTimeout` at 5 s.
People who stammer report blocks of 5-10 s and longer (STAMMA, "Silence on
the line", 2025). So Relay will often hand us a "finished" turn that is really
a caller stuck mid-word. This class sits between Relay and the receptionist:

* a turn that looks unfinished is buffered, not answered;
* silence is met with STAMMA's ladder (wait at least 15 s, then a short
  "I'm still here", then an offer to tap twice), and never with a hang-up;
* the caller can interrupt anything we say;
* the keypad is offered with the date-of-birth question, never in the
  silence of a block.

Pure logic, no I/O: feed events with a clock value, get actions back.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, List, Optional

from .normalize import looks_unfinished

FIRST_NUDGE_S = 15.0      # STAMMA script: wait 15 s before saying anything
SECOND_NUDGE_S = 45.0     # then +30 s: offer "tap twice"
REPEAT_NUDGE_S = 90.0     # afterwards a quiet reminder every 90 s
HOLD_EXTRA_S = 120.0      # "2 2" pressed: stay silent this much longer
DOUBLE_TAP_WINDOW_S = 3.0
WORDS_PER_SECOND = 2.4    # estimate of our TTS speed, to know when we stopped

NUDGE_1 = "I'm still here. Take all the time you need."
NUDGE_2 = ("No rush at all. If you'd like me to keep waiting, press two twice. "
           "Or just carry on whenever you're ready.")
# While the line is listening for a typed date of birth, digits are the date,
# so the "press two twice" offer would collide with it (and with "22nd").
NUDGE_2_TYPING = "No rush at all. Carry on whenever you're ready."
NUDGE_REPEAT = "Still here, whenever you're ready."
HOLD_ACK = "Of course. I'll wait."


@dataclass
class Action:
    kind: str                 # "say" | "reply" | "end"
    text: str = ""            # for "say": exact words; for "reply": the caller's full turn


@dataclass
class Floor:
    """One call's turn-taking state."""

    unfinished: Callable[[str], bool] = looks_unfinished
    buffer: List[str] = field(default_factory=list)
    agent_speaking_until: float = 0.0
    last_caller_activity: float = 0.0
    silence_started: Optional[float] = None
    nudges_given: int = 0
    hold_until: float = 0.0
    last_dtmf: Optional[tuple] = None
    collecting_digits: bool = False  # set while the date-of-birth question is open: keys are the date
    keypad_digits: List[str] = field(default_factory=list)
    log: List[dict] = field(default_factory=list)

    # ------------------------------------------------------------ outbound
    def agent_said(self, text: str, now: float) -> None:
        """We sent `text` to TTS. Silence is counted from when it should end."""
        dur = max(1.0, len(text.split()) / WORDS_PER_SECOND)
        self.agent_speaking_until = now + dur
        self.silence_started = now + dur
        self.nudges_given = 0
        self.log.append({"t": now, "agent": text})

    # ------------------------------------------------------------- inbound
    def on_prompt(self, text: str, last: bool, now: float) -> List[Action]:
        """Relay `prompt` message. With partial prompts on, `last` marks turn end."""
        self.last_caller_activity = now
        self.silence_started = now
        self.nudges_given = 0
        if not last:
            return []
        text = (text or "").strip()
        if text:
            self.buffer.append(text)
        whole = " ".join(self.buffer).strip()
        self.log.append({"t": now, "caller": text, "held": self.unfinished(whole)})
        if not whole or self.unfinished(whole):
            return []  # mid-block: hold the floor, say nothing
        self.buffer.clear()
        return [Action("reply", whole)]

    def on_interrupt(self, spoken_before_cut: str, now: float) -> List[Action]:
        """Caller made a sound while we talked: Relay already stopped TTS."""
        self.agent_speaking_until = now
        self.last_caller_activity = now
        self.silence_started = now
        self.log.append({"t": now, "interrupted_after": spoken_before_cut})
        return []

    def on_dtmf(self, digit: str, now: float) -> List[Action]:
        self.log.append({"t": now, "dtmf": digit})
        if digit == "*":
            return [Action("end", "caller pressed star")]
        if self.collecting_digits:
            self.silence_started = now
            if digit == "#":
                typed = "".join(self.keypad_digits)
                self.keypad_digits.clear()
                return [Action("reply", f"[keypad] {typed}")] if typed else []
            if digit.isdigit():
                self.keypad_digits.append(digit)
            return []
        if digit == "2" and self.last_dtmf and self.last_dtmf[0] == "2" \
                and now - self.last_dtmf[1] <= DOUBLE_TAP_WINDOW_S:
            self.last_dtmf = None
            self.hold_until = now + HOLD_EXTRA_S
            self.silence_started = now
            self.nudges_given = 0
            return [Action("say", HOLD_ACK)]
        self.last_dtmf = (digit, now)
        return []

    def tick(self, now: float) -> List[Action]:
        """Call about once a second. Returns a nudge when silence is long."""
        if self.silence_started is None or now < self.agent_speaking_until:
            return []
        if now < self.hold_until:
            return []
        quiet = now - max(self.silence_started, self.hold_until)
        due = None
        if self.nudges_given == 0 and quiet >= FIRST_NUDGE_S:
            due = NUDGE_1
        elif self.nudges_given == 1 and quiet >= SECOND_NUDGE_S:
            due = NUDGE_2_TYPING if self.collecting_digits else NUDGE_2
        elif self.nudges_given >= 2 and quiet >= SECOND_NUDGE_S + REPEAT_NUDGE_S * (self.nudges_given - 1):
            due = NUDGE_REPEAT
        if due is None:
            return []
        n = self.nudges_given + 1
        start = self.silence_started
        self.agent_said(due, now)
        # a nudge is not a new question: keep counting from the same silence
        self.silence_started = start
        self.agent_speaking_until = now + max(1.0, len(due.split()) / WORDS_PER_SECOND)
        self.nudges_given = n
        return [Action("say", due)]
