"""Floor holder: decides when the caller has finished, and what to do in silence.

ConversationRelay caps `turnMinSilence` at 2 s and `speechTimeout` at 5 s.
A caller quoted by STAMMA ("Silence on the line", 2025) sometimes needs
5-10 s to say a word. So Relay will often hand us a "finished" turn that is really
a caller stuck mid-word. This class sits between Relay and the receptionist:

* a turn that looks unfinished is buffered, not answered;
* silence is met with a ladder timed on STAMMA's advice to call handlers
  (https://stamma.org/about-us/blog/blog-call-centres-bad-lines-silent-calls, 12 Nov 2024:
  wait at least 15 seconds, and after another 30 ask the caller to tap if they want you to
  stay on the line). The words are ours: a short "I'm still here", then an offer of more
  time. This class never ends a call;
* the caller can interrupt anything we say;
* the keypad is offered with the date-of-birth question, never in the
  silence of a block.

Pure logic, no I/O: feed events with a clock value, get actions back.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Tuple

from .normalize import joined, looks_unfinished

FIRST_NUDGE_S = 15.0      # STAMMA (link above): wait at least 15 s before saying anything
NUDGE_AFTER_CLOSE_S = 1.0   # a nudge counted from the last word still leaves this much after Relay closes the turn
SECOND_NUDGE_S = 45.0     # then +30 s: offer more time on a key
REPEAT_NUDGE_S = 90.0     # afterwards a quiet reminder every 90 s
HOLD_EXTRA_S = 120.0      # "2 2" pressed: stay silent this much longer
DOUBLE_TAP_WINDOW_S = 3.0
# Relay sometimes sends partial prompts and then never the final one (self-call 20.12: the
# caller's "No. That's all." stayed a partial and the call hung on "I'm still here"). After
# this much unbroken silence the last partial is taken as the turn. Longer than the longest
# wait Relay itself allows (speechTimeout 5 s; the slowest final on that call came 5.7 s
# after its last partial), shorter than the first nudge. An unfinished partial is still held.
PARTIAL_FINAL_S = 7.0
BLOCK_S = 3.0       # quiet this long inside a sentence, and then the rest of it: a block, not a breath
# Two identical finals closer together than the shortest silence Relay needs to end a turn
# (700 ms on the yes/no questions) are one phrase reported twice, not a caller repeating it.
DUPLICATE_S = 0.7
# A question the caller's own sound cut off before it was asked is said again after this much
# silence with no words. Longer than any wait Relay allows, so a spoken start would have
# shown up as a partial by then; far short of the 15 s nudge, which says "I'm still here"
# without saying what was asked.
REASK_S = 5.0
# A key pressed over the line arrives before Relay's `interrupt` for the sentence it cut (a few ms, live calls
# of 23.12): by then the next question has gone out, and it is not the one that was cut.
KEY_CUT_S = 0.5
# With reportInputDuringAgentSpeech="speech" Relay also reports what it hears while the line
# talks. On a loudspeaker that can be the line itself. Three or more words that are a run of
# what the line is saying right now (or said up to this long ago) are its own, not an answer.
# Shorter ones are kept: "carry on", "press one", "yes" are things the line says and callers say back.
ECHO_TAIL_S = 1.0
SPAN_WORDS = 12
SPAN_S = 40.0      # a block, the line's answer into it, and the rest of the sentence
ECHO_MIN_WORDS = 3
# "They'll hang up." is what the line has just read out and also the caller's answer. The line's own
# voice would go on ("Or pound to skip"); an answer is followed by quiet. This long of it is an answer.
ECHO_ANSWER_S = 1.2
WORDS_PER_SECOND = 2.4    # estimate of our TTS speed, to know when we stopped

NUDGE_1 = "I'm still here. Take all the time you need."
# One key, not two: one keypress is what someone mid-block can manage.
# "No rush" is gone from both: it reads as a comment on the caller (receptionist.BANNED).
NUDGE_2 = ("If you'd like me to keep waiting, press two. "
           "Or just carry on whenever you're ready.")
# Where keys already mean something (the typed date of birth, the menu, the 0 to 10), a
# "press two" would collide with them, so this nudge offers no key.
NUDGE_2_TYPING = "Carry on whenever you're ready."
NUDGE_REPEAT = "Still here, whenever you're ready."
# A sentence the line took for unfinished can have been all of it ("Has the gas man been in?"), and no list
# of rules hears every one: of 120 the rules had not seen, 31 were held. So the caller can say that it was.
# Said when they ask if anyone is there; in place of "I'm still here" once they have said the same words
# again; and after 45 s.
ALL_OF_IT = "I'm here. If that was everything, say: that's it."
NUDGE_2_ALL = "If that was everything, say: that's it. Or just carry on whenever you're ready."
HOLD_ACK = "Of course. I'll wait."


@dataclass
class Action:
    kind: str                 # "say" | "reply" | "end"
    text: str = ""            # for "say": exact words; for "reply": the caller's full turn
    early: bool = False       # a "reply" the line decided on a partial, before Relay ended the turn
    at: Optional[float] = None  # when the caller began this turn (first transcript of it)


@dataclass
class Floor:
    """One call's turn-taking state."""

    unfinished: Callable[[str], bool] = looks_unfinished
    # Seconds of silence before "I'm still here" while this held turn waits, if not FIRST_NUDGE_S.
    held_nudge: Optional[Callable[[str], Optional[float]]] = None
    buffer: List[str] = field(default_factory=list)
    agent_speaking_until: float = 0.0
    last_caller_activity: float = 0.0
    silence_started: Optional[float] = None
    nudges_given: int = 0
    hold_until: float = 0.0
    last_dtmf: Optional[tuple] = None
    collecting_digits: bool = False  # set while the date-of-birth question is open: keys are the date
    keys_taken: bool = False         # the session's own question uses the keys here (menu, 0 to 10, offers)
    keypad_digits: List[str] = field(default_factory=list)
    keypad_times: List[float] = field(default_factory=list)
    tap_held: bool = False            # "2 2" and nothing more while typing was taken as the request for time
    log: List[dict] = field(default_factory=list)
    # Seconds a finished-looking partial must stand still before the line answers it without
    # waiting for Relay to end the turn (None: wait for Relay, or for PARTIAL_FINAL_S).
    settle: Callable[[str], Optional[float]] = lambda whole: None
    # Seconds of silence a turn needs even after Relay has ended it (a bare "No." may go on).
    linger: Callable[[str], float] = lambda whole: 0.0
    partial: str = ""                 # the open turn's latest unfinalized transcript (memory only)
    partial_at: float = 0.0           # when it last changed: the caller's last sound we know of
    taken: str = ""                   # transcript already acted on from a partial; Relay may repeat it
    answered_partial: bool = False    # the line replied to `taken`, not only held it as unfinished
    pending: Optional[Tuple[str, float]] = None   # (finished turn, second to answer it at)
    went_on: int = 0                  # turns held as unfinished that the caller then finished
    # Words that are not an answer to the question on the table ("hold on", "I can't do this").
    # They are never held as an unfinished turn and never glued to a half-said answer.
    aside: Callable[[str], bool] = field(default=lambda t: False)
    # Words that may be the first half of a sentence although they read as a whole one ("I can't…",
    # "I need help…"): held like an unfinished turn. -> what they are if nothing follows: "turn", an
    # ordinary answer; "act", an aside; anything else, a kind the session has words for (held_line).
    half: Callable[[str], Optional[str]] = field(default=lambda t: None)
    held_line: Callable[[str], Optional[str]] = field(default=lambda t: None)   # said instead of NUDGE_1
    # What words said into a held sentence are about it, not more of it: "all" ("That's it."), "there"
    # ("Hello?"), "yes" and "no", which only mean something once ALL_OF_IT was said, "sound" ("Well…").
    # None: more words.
    closes: Callable[[str], Optional[str]] = field(default=lambda t: None)
    can_close: Callable[[], bool] = field(default=lambda: False)   # is this a question where that can be asked?
    # A question to ask in place of the first "I'm still here", for held words that may be all of it. The answer
    # to it is read by `closes`: a yes makes them the turn.
    ask_whole: Callable[[str], Optional[str]] = field(default=lambda t: None)
    # (the held words, new ones) -> (what to take instead of both, is it all of it): a date said whole over half of one.
    afresh: Callable[[str, str], Tuple[str, bool]] = field(default=lambda held, t: ("", False))
    all_asked: bool = False
    unheard: str = ""                 # the last words the line took for a sound into a held sentence
    said_again: bool = False          # the held words were said once more, and nothing else
    half_asked: bool = False          # that line has been said: the same words again are meant
    # A block can fall inside words the line must not miss: "I wish I" is answered after 4 s, and then
    # comes "was dead". The turn before is read together with this one, for those words only.
    grave: Callable[[str], bool] = field(default=lambda t: False)
    before: Tuple[str, float] = ("", -1e9)    # (the last words answered, when)
    # Words that are a sound from the caller and nothing more: "Sorry.", "Hi." before the
    # request. Not an answer, not the start of one. The line stays quiet and keeps waiting.
    hollow: Callable[[str], bool] = field(default=lambda t: False)
    asked: str = ""                   # the line's last question (nudges are not questions)
    asked_at: float = 0.0
    asked_until: float = 0.0
    key_at: Optional[float] = None    # the caller's last key: Relay reports the sentence it cut a moment after it
    cut_at: Optional[float] = None    # the caller's sound stopped that question before it was asked
    reasked: bool = False             # it has been said again once: never a third time
    last_final: Tuple[str, float] = ("", -1e9)
    saying: List[str] = field(default_factory=list)   # the last things sent to TTS, as spoken
    stopped_at: Optional[float] = None   # the caller's sound stopped the question here
    played: str = ""                  # what Relay says had been played by then
    turn_from: Optional[float] = None  # first transcript of the caller's open turn
    over_line: int = 0                # turns that ended while the line was still talking
    answer_in: Callable[[str], bool] = lambda text: False    # are these words of the line's own also an answer to it?
    maybe: tuple = ()                 # (words dropped as an echo that would be an answer, when, was the turn over)
    echoes: int = 0                   # phrases dropped as the line's own words
    repeats: int = 0                  # finals dropped as one phrase reported twice

    # ------------------------------------------------------------ outbound
    def agent_said(self, text: str, now: float, nudge: bool = False) -> None:
        """We sent `text` to TTS. Silence is counted from when it should end."""
        dur = max(1.0, len(text.split()) / WORDS_PER_SECOND)
        self.agent_speaking_until = now + dur
        self.silence_started = now + dur
        self.nudges_given = 0
        self.saying = (self.saying + [text])[-3:]
        if not nudge:
            self.maybe = ()
            self.asked, self.asked_at, self.asked_until = text, now, now + dur
            self.cut_at, self.reasked, self.half_asked = None, False, False
            self.all_asked = self.said_again = False
            self.stopped_at, self.played = None, ""
        self.log.append({"t": now, "agent": text})

    def voiced(self, scripted: str, spoken: str, now: float) -> None:
        """The receptionist's line is re-worded by the model before it is spoken: these are
        the words that went to TTS, and this is when. Clocks and the echo check follow them."""
        self.saying = [spoken if x == scripted else x for x in self.saying]
        if self.asked != scripted:
            return
        end = self.asked_until
        start = max(self.asked_at, now)
        self.asked, self.asked_at = spoken, start
        self.asked_until = start + max(1.0, len(spoken.split()) / WORDS_PER_SECOND)
        if abs(self.agent_speaking_until - end) < 1e-6:
            self.agent_speaking_until = self.asked_until
        if self.silence_started is not None and abs(self.silence_started - end) < 1e-6:
            self.silence_started = self.asked_until

    def echo(self, text: str, now: float) -> bool:
        """Are these the line's own words, heard back while (or just after) it says them?"""
        if now > self.agent_speaking_until + ECHO_TAIL_S:
            return False
        words = _norm(text).split()
        if len(words) < ECHO_MIN_WORDS:
            return False               # "Yes", "March", "Carry on": short answers are the caller's
        run = " " + " ".join(words) + " "
        return any(run in " " + _norm(line) + " " for line in self.saying)

    def more(self, text: str, now: float, last: bool = False) -> bool:
        """Is the caller saying something beyond the words the line is already answering?
        The recogniser still polishing those words (same count or fewer) is not it, and nor is
        the final transcript adding a word or two that no partial ever showed (late_tail)."""
        text = (text or "").strip()
        if not text or self.echo(text, now):
            return False
        if not self.taken:
            return True
        rest = _after(text, self.taken)
        if last and self.late_tail(rest):
            return False
        return bool(rest) if rest is not None else len(_norm(text).split()) > len(_norm(self.taken).split())

    def late_tail(self, rest: Optional[str]) -> bool:
        """A final prompt that ends the words already answered from a partial with a word or two
        no partial ever showed: the recogniser finishing the same sentence, not the caller going
        on. Live 21.12 (barge2): "Any morning next week. I don't" was answered after 4 s of quiet;
        the final "...I don't mind." came 1.9 s later and was taken as a new request ("You asked:
        mind"), and the hush cut the receptionist's answer off."""
        return (self.answered_partial and bool(rest) and not self.partial
                and len(rest.split()) <= LATE_TAIL_WORDS)

    # ------------------------------------------------------------- inbound
    def on_prompt(self, text: str, last: bool, now: float) -> List[Action]:
        """Relay `prompt` message. With partial prompts on, `last` marks turn end."""
        text = (text or "").strip()
        if text:
            self.key_at = None         # the next question will be brought by these words, not by a key
        if self.taken:
            # Relay's transcript of this turn still starts with words we have already acted on.
            rest = _after(text, self.taken)
            if last:
                tail = self.late_tail(rest)
                self.taken, self.answered_partial = "", False
                if tail and not self._spans(rest, now):
                    self.log.append({"t": now, "late_tail": rest})
                    return []          # the end of the words already answered, not a new turn
            if rest is not None:
                if not rest:
                    return []          # nothing new: not the caller speaking again
                text = rest
        if last and text and now - self.last_final[1] < DUPLICATE_S \
                and (" " + self.last_final[0]).endswith(" " + _norm(text)):
            self.repeats += 1
            return []                  # one phrase (or its tail), reported twice
        if text and self.echo(text, now):
            self.echoes += 1 if last else 0
            self.maybe = (text, now if not self.maybe or _norm(self.maybe[0]) != _norm(text) else self.maybe[1], last) \
                if self.answer_in(text) else ()
            return []                  # the line's own words: not a sound from the caller
        if text:
            self.maybe = ()
        hollow = bool(text) and self.hollow(text)
        if text and self.buffer and self.log and self.log[-1].get("held") and not self.log[-1].get("went_on"):
            self.log[-1]["went_on"] = True      # a block, and then the rest of the sentence
            self.went_on += 1
        if text and self.turn_from is None:
            self.turn_from = now
        self.last_caller_activity = now
        self.silence_started = now
        self.nudges_given = 0
        if hollow:
            if self.cut_at is not None and not last:
                self.cut_at = now      # a sound, not an answer: a cut-off question waits from here
        elif text:
            self.cut_at = None         # words: the caller is answering, whatever they heard
        if self.pending and not hollow:   # the caller went on: the turn we were about to answer is not over
            self.went_on += now - self.partial_at >= BLOCK_S
            self.buffer.append(self.pending[0])
            self.pending = None
        if not last:
            self.partial, self.partial_at = text, now
            return []
        self.last_final = (_norm(text), now)
        spoke_at = self.partial_at if self.partial else None
        self.partial = ""
        return self._turn_end(text, now, spoke_at)

    def _turn_end(self, text: str, now: float, spoke_at: Optional[float], from_partial: bool = False) -> List[Action]:
        if text and now < self.agent_speaking_until:
            self.over_line += 1
        spans = self._spans(text, now) if text else ""
        if spans:
            self.buffer.clear()
            self.log.append({"t": now, "caller": spans, "held": False, "aside": True})
            return [self._act("aside", spans, now, from_partial)]
        new, whole = self.afresh(joined(self.buffer), text) if text and self.buffer else ("", False)
        if new:
            self.buffer.clear()
            self.all_asked = self.said_again = False
            text = new
            if whole:
                self.log.append({"t": now, "caller": text, "held": False, "all_of_it": True})
                return [self._act("reply", text, now, from_partial)]
        if text and self.buffer and self.can_close():
            held, what = joined(self.buffer), self.closes(text)
            # The same words a second time after the line has asked whether they were all: they were.
            meant = self.all_asked and self.said_again and _norm(text) == _norm(held)
            # "Yes." once may be a sound on the way to the word; "Yes." and "Yes." is an answer, asked or not.
            before = next((e for e in reversed(self.log) if "caller" in e), {})
            twice = _norm(text) in ("yes", "yeah", "yep") and bool(before.get("held")) and _norm(before["caller"]) == _norm(text)
            if what == "all" or what == "yes" and self.all_asked or meant or twice:
                self.buffer.clear()
                self.log.append({"t": now, "caller": text, "held": False, "all_of_it": True})
                return [self._act("reply", held, now, from_partial)]
            if what == "there":        # they are asking us: the one time to speak into a held sentence
                self.log.append({"t": now, "caller": text, "held": True})
                self.all_asked = True
                self.agent_said(ALL_OF_IT, now, nudge=True)
                return [Action("say", ALL_OF_IT)]
            again = what == "sound" and self.all_asked and self.unheard == _norm(text) and len(_norm(text).split()) > 1 \
                and not self.hollow(text) and not self.unfinished(text)
            self.unheard = _norm(text) if what == "sound" else ""
            if again:                  # "Sam Lee." … "Sam Lee.", over a year held at the name: what they say twice is the answer
                self.buffer.clear()
            elif what == "no" and self.all_asked or what == "sound" or _norm(text) in ("yes", "yeah") or _norm(text) == _norm(held):
                # Not everything; or a sound on the way to a word; or a stammered restart, which may also be
                # "you didn't hear me". Nothing is said into it: the next "I'm still here" asks instead.
                self.said_again = self.said_again or what != "no"
                self.log.append({"t": now, "caller": text, "held": True})
                return []
            self.all_asked = self.said_again = False
        so_far = joined(self.buffer + [text]) if text and self.buffer else text
        if text and (self.half(text) or self.half(so_far)) and not self.half_asked:
            self.buffer.append(text)
            self.log.append({"t": now, "caller": text, "held": True, **({"from_partial": True} if from_partial else {})})
            return []
        if text and so_far != text and self.aside(so_far):
            text = so_far              # "I want to" [block] "stop now": said in two turns, meant as one
            self.buffer.clear()
        if text and self.aside(text):
            self.log.append({"t": now, "caller": text, "held": False, "aside": True})
            return [self._act("aside", text, now, from_partial)]
        if text and self.hollow(text):
            # Dropped, not buffered: the name that follows "Sorry." is only the name.
            self.log.append({"t": now, "caller": text, "held": False, "hollow": True})
            if not self.buffer:
                self.turn_from = None
            return []
        if text:
            self.buffer.append(text)
        whole = " ".join(self.buffer).strip()
        held = self.unfinished(whole)
        entry = {"t": now, "caller": text, "held": held}
        if from_partial:
            entry["from_partial"] = True
        self.log.append(entry)
        if not whole or held:
            return []  # mid-block: hold the floor, say nothing
        self.buffer.clear()
        need = self.linger(whole)
        # Without partial prompts we cannot time the caller's silence; Relay's own wait stands.
        if spoke_at is not None and now - spoke_at < need:
            self.pending = (whole, spoke_at + need)
            return []
        return [self._act("reply", whole, now, from_partial)]

    def due(self, whole: str, at: float) -> None:
        """If these words are the turn waiting to be answered, `at` is when."""
        if self.pending and _norm(self.pending[0]) == _norm(whole):
            self.pending = (self.pending[0], at)

    def _spans(self, text: Optional[str], now: float) -> str:
        """The turn before with this one, if together they say what neither says alone."""
        if not self.before[0] or not text or now - self.before[1] > SPAN_S:
            return ""
        now_said = joined(self.buffer + [text])
        if self.grave(now_said) or self.half(now_said) or self.grave(text) or self.half(text):
            return ""                  # these words say it by themselves: the usual way
        whole = joined([self.before[0]] + self.buffer + [text])
        return whole if self.grave(whole) else ""

    def _act(self, kind: str, text: str, now: float, early: bool = False) -> Action:
        at, self.turn_from = (now if self.turn_from is None else self.turn_from), None
        if kind != "reply" or text.startswith("["):
            self.before = ("", -1e9)
        else:
            old = self.before[0] if now - self.before[1] <= SPAN_S else ""
            self.before = (" ".join(re.sub(r"[.!?;,:\u2026]+", " ", f"{old} {text}").split()[-SPAN_WORDS:]), now)   # two blocks, three pieces
        return Action(kind, text, early=early, at=at)

    def on_interrupt(self, spoken_before_cut: str, now: float) -> List[Action]:
        """Caller made a sound while we talked: Relay already stopped TTS."""
        # counted from the key itself while its question is still waiting behind another sentence
        if (self.key_at is not None and self.asked_at >= self.key_at
                and now - (self.asked_at if self.asked_at <= now else self.key_at) < KEY_CUT_S):
            heard = _norm(spoken_before_cut)
            if not heard or not _norm(self.asked).startswith(heard):
                self.log.append({"t": now, "interrupted_after": spoken_before_cut, "by_key": True})
                return []      # the key cut the sentence before; the question it brought is playing
        cut_question = bool(self.asked) and now < self.asked_until
        if cut_question:
            self.stopped_at, self.played = now, spoken_before_cut
        if self.cut_at is not None:
            self.cut_at = now          # another sound: they may be trying; wait from here
        elif cut_question and not self.reasked and not self.question_out(now):
            self.cut_at = now
        self.agent_speaking_until = now
        self.asked_until = min(self.asked_until, now)
        self.last_caller_activity = now
        self.silence_started = now
        if self.partial:
            self.partial_at = now
        if self.pending:
            self.pending = (self.pending[0], max(self.pending[1], now + self.linger(self.pending[0])))
        self.log.append({"t": now, "interrupted_after": spoken_before_cut})
        return []

    def _core(self) -> int:
        """Words up to the first question mark: the question itself. What follows it (the
        keypad offer, "press one…") can be lost without the caller being lost."""
        m = re.match(r".*?\?", self.asked, re.S)
        return len(_norm(m.group(0) if m else self.asked).split())

    def _out(self) -> int:
        """How many words of the question got out before the caller's sound stopped it."""
        asked, played = _norm(self.asked).split(), _norm(self.played).split()
        if not played:
            return max(0, min(len(asked), int((self.stopped_at - self.asked_at) * WORDS_PER_SECOND + 1e-6)))
        # Relay may hand back more than this sentence (the words before it in the same breath)
        # and may stop mid-word: take the longest end of `played` that begins the question.
        for k in range(min(len(played), len(asked)), 0, -1):
            tail = played[-k:]
            if tail[:-1] == asked[:k - 1] and asked[k - 1].startswith(tail[-1]):
                return k if asked[k - 1] == tail[-1] else k - 1
        return 0

    def question_out(self, at: float, strict: bool = False) -> bool:
        """Had the question itself been said when the caller spoke (at second `at`)?"""
        if self.stopped_at is not None:
            if not self.played.strip():
                return self.stopped_at >= self.asked_at + self._core() / WORDS_PER_SECOND
            return self._out() >= self._core()
        # Nothing stopped the line. Relay stops it for any sound while it plays, so it had
        # most likely finished. `strict` (consent) also asks our own clock; whoever answers
        # during the question's last three words knows what is being asked.
        return not strict or at >= self.asked_at + (self._core() - 3) / WORDS_PER_SECOND

    def rest(self) -> str:
        """The sentences of the question that did not get out before the cut ("" if nothing cut it)."""
        if self.stopped_at is None:
            return ""
        out, done = self._out(), 0
        sentences = re.split(r"(?<=[.?!])\s+", self.asked)
        for i, sentence in enumerate(sentences):
            done += len(_norm(sentence).split())
            if done > out:
                return " ".join(sentences[i:])
        return ""

    def reask_later(self, now: float) -> None:
        """Words came that were no answer, and the line was not stopped: if nothing follows,
        say what was being asked (once) rather than leave both sides waiting."""
        if not self.reasked:
            self.cut_at = max(now, self.asked_until)

    def reask_due(self, now: float) -> bool:
        """True once, when a cut-off question has met REASK_S of silence and no words."""
        if self.cut_at is None or now - self.cut_at < REASK_S or now < self.hold_until:
            return False
        if (self.partial and not self.hollow(self.partial)) or self.buffer or self.pending or self.keypad_digits:
            return False
        self.cut_at = None
        return True

    def on_dtmf(self, digit: str, now: float) -> List[Action]:
        self.log.append({"t": now, "dtmf": digit})
        self.cut_at = None
        if digit == "*":
            return [Action("end", "caller pressed star")]
        if self.collecting_digits:
            self.silence_started = now
            if digit == "#":
                typed = "".join(self.keypad_digits)
                self.keypad_digits.clear()
                if typed:
                    self.buffer.clear()        # half a date said before it was typed is not part of the next answer
                return [Action("reply", f"[keypad] {typed}")] if typed else []
            if digit.isdigit():
                self.keypad_digits.append(digit)
                self.keypad_times = (self.keypad_times + [now])[-2:]
                self.tap_held = False
            return []
        if digit == "2":
            again = self.last_dtmf and self.last_dtmf[0] == "2" and now - self.last_dtmf[1] <= DOUBLE_TAP_WINDOW_S
            self.last_dtmf = None if again else (digit, now)
            if again:
                return []          # "2 2", the old way to ask: the first two already did it
            self.hold(now)
            return [Action("say", HOLD_ACK)]
        self.last_dtmf = (digit, now)
        return []

    def hold(self, now: float, extra: float = HOLD_EXTRA_S) -> None:
        """More time, asked for: no nudges until it has passed."""
        self.hold_until = now + extra
        self.silence_started = now
        self.nudges_given = 0

    def first_nudge_s(self) -> float:
        """Silence before the first "I'm still here": STAMMA's 15 s, or less for a held turn the
        session says should hear it sooner (a date of birth held mid-year). That one is counted from
        the caller's last word; the result is from Relay's close, and never under NUDGE_AFTER_CLOSE_S."""
        if self.buffer and self.held_nudge:
            v = self.held_nudge(" ".join(self.buffer))
            if v is not None:
                start = max(self.silence_started or 0.0, self.hold_until)
                # A short "No." can arrive with no partial before it: then its last word is only known to
                # be before the close, and `partial_at` is from some earlier turn.
                # (A date held mid-year is long enough to have had partials, and is asked about soon: test_take4.)
                stale = self.turn_from is not None and self.partial_at < self.turn_from
                word = start if stale and (self.half(joined(self.buffer)) or self.half(self.buffer[-1])) else self.partial_at
                return max(NUDGE_AFTER_CLOSE_S, v - (start - word))
        return FIRST_NUDGE_S

    def tick(self, now: float) -> List[Action]:
        """Call a few times a second. Answers a turn whose time has come; nudges when silence is long."""
        if self.pending and now >= self.pending[1]:
            whole, self.pending = self.pending[0], None
            return [self._act("reply", whole, now)]
        if self.maybe and not self.partial and now >= max(self.maybe[1], self.agent_speaking_until) + ECHO_ANSWER_S:
            (text, _, last), self.maybe = self.maybe, ()
            if not last:
                self.taken, self.answered_partial = text, True
            return self._turn_end(text, now, None, from_partial=not last)
        if self.partial:
            wait = self.settle(" ".join(self.buffer + [self.partial]))
            if now - self.partial_at >= (PARTIAL_FINAL_S if wait is None else wait):
                text, self.partial = self.partial, ""
                self.taken = f"{self.taken} {text}".strip()
                acts = self._turn_end(text, now, None, from_partial=True)
                if acts:
                    self.answered_partial = True
                    return acts
        if self.collecting_digits and self.keypad_digits == ["2", "2"] and not self.tap_held \
                and len(self.keypad_times) == 2 and self.keypad_times[1] - self.keypad_times[0] <= DOUBLE_TAP_WINDOW_S \
                and now - self.keypad_times[1] >= DOUBLE_TAP_WINDOW_S:
            # Two-two and then nothing: not the start of a typed date but the request for more
            # time that works everywhere else on the call. The digits stay, in case it was the 22nd.
            self.tap_held = True
            self.hold(now)
            return [Action("say", HOLD_ACK)]
        if self.silence_started is None or now < self.agent_speaking_until:
            return []
        if now < self.hold_until:
            return []
        quiet = now - max(self.silence_started, self.hold_until)
        due, asks = None, False
        if self.nudges_given == 0 and quiet >= self.first_nudge_s():
            due = NUDGE_1
        elif self.nudges_given == 1 and quiet >= SECOND_NUDGE_S:
            due = NUDGE_2_ALL if self.buffer and self.can_close() else NUDGE_2_TYPING if self.collecting_digits or self.keys_taken else NUDGE_2
        elif self.nudges_given >= 2 and quiet >= SECOND_NUDGE_S + REPEAT_NUDGE_S * (self.nudges_given - 1):
            due = NUDGE_REPEAT
        if due is None:
            return []
        if due == NUDGE_1 and self.buffer:
            whole = joined(self.buffer)
            kind = self.half(whole) or self.half(self.buffer[-1])
            if kind in ("turn", "act"):      # nothing followed: these words were the whole of it
                self.buffer.clear()
                return [self._act("reply" if kind == "turn" else "aside", whole, now)]
            line = self.held_line(whole) if kind else None
            if line:
                due, self.half_asked = line, True
            elif self.said_again and not kind:
                due = ALL_OF_IT
            elif not kind and self.ask_whole(whole):
                due, asks = self.ask_whole(whole), True
        self.all_asked = self.all_asked or asks or due in (ALL_OF_IT, NUDGE_2_ALL)
        n = self.nudges_given + 1
        start = self.silence_started
        self.agent_said(due, now, nudge=True)
        # a nudge is not a new question: keep counting from the same silence
        self.silence_started = start
        self.agent_speaking_until = now + max(1.0, len(due.split()) / WORDS_PER_SECOND)
        self.nudges_given = n
        return [Action("say", due)]


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^\w' ]+", " ", (text or "").lower()).split())


LATE_TAIL_WORDS = 2


def _after(text: str, taken: str) -> Optional[str]:
    """What `text` adds to `taken`, if it starts with the same words ("" = nothing new).
    None when it is a different transcript. Punctuation and case are the recogniser's."""
    have, words = _norm(taken).split(), text.split()
    i = j = 0
    while i < len(words) and j < len(have):
        seen = _norm(words[i]).split()       # "check-up" is two words here: read as one, it was a new sentence, answered twice
        if have[j:j + len(seen)] != seen:
            return None
        i += 1
        j += len(seen)
    return " ".join(words[i:]).strip() if j == len(have) else ""
