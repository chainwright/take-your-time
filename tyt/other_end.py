"""The Other End: the caller is the one who has to wait.

You pick up, you are the pharmacy, and a real person begins to say their name. The
recording is two files, "It's J" and "amie. It's Jamie.", and between them the line is
really silent for as long as that person really needed. Whatever you say into the silence,
the name comes when it comes. Then the host tells you two numbers: when you spoke, and how
long they needed. After the second caller the line turns round and waits for you.

This is the mirror of `floor.Floor`: the floor holds the line's tongue while a caller is
stuck; here the line measures how long the caller can hold theirs. `OtherEnd` has the same
surface as `Session` (handle / tick / stage / call_sid / summary) and hands the call over to
it when somebody presses 1 to practise. No network here; tests drive it with a fake clock.

Timing comes from Relay's own events, checked against recordings of five calls (20.12.2026):
`mediaPlaying off` falls on the end of the clip, a `play` is heard PLAY_LAG_S after it is
sent, and `clientSpeaking on` arrives SPEECH_LAG_S after the first sound. A short word can come
only as a finished turn, 1.7 to 4 s late, so the numbers people are told come from `ear.Ear`,
which hears the call itself. Without it, a number we can't stand behind is left out.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Callable, List, Optional

from .ear import Ear
from .normalize import parse_date
from .session import TIME_UP, INTRO, PATIENCE, Session, text

PLAY_LAG_S = 0.14
SPEECH_LAG_S = 0.7
STAY_ON_S = 2.0         # after the greeting: time to press 1 before the phone rings
ASK_AGAIN_S = 9.0       # nobody asked for the name: say the one thing to do
SETTLE_S = 1.6          # "Hello, pharmacy." may still be going on to "can I take your name?"
BEAT_S = 0.9            # between the caller's name and the host's numbers
FLIP_GIVE_UP_S = 45.0   # after the last word: long enough that nobody feels a limit
FLIP_DONE_S = 1.6
LEAVE_S = 20.0
CLIP_LOST_S = 12.0      # Relay never reported the end of a clip: go on rather than hang

GREETING = ("I'm an AI. The callers you're about to hear are not. "
            "If you stammer and you're here to practise a call, press 1. "
            "Otherwise, stay on. Someone's calling you.")
ROLE = "You're the pharmacy. Ask for their name."
ASK_AGAIN = "They're on the line. Ask: can I take your name?"
NEXT_CALLER = "One more caller. This time, just hold the line."
NEXT_CALLER_WAITED = "One more caller."
FLIP = "Now the other end. Tell me today's date, and stop halfway, for as long as you like."
FLIP_END = "That's what this line does for everyone who presses 1."
FLIP_OPEN = "You can stop there. I'd have gone on waiting."
LEAVE = "Press 1 if you'd like it to wait for you, or just hang up."
BYE = "Thanks for picking up. Bye."

_ENCOURAGE = re.compile(r"\b(take (all )?(your|the) time|no rush|no hurry|i'?m (still )?(here|listening)|whenever you'?re ready|it'?s (okay|ok|all right|alright|fine))\b", re.I)
_HELLO = re.compile(r"\b(hello|hi|hey|are you (still )?there|anyone there|still there|can you hear me|lost you)\b", re.I)
_ASKED = re.compile(r"\b(name|who|help|calling|speaking)\b|\?", re.I)
_WORDS = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
          "sixteen seventeen eighteen nineteen twenty").split()


@dataclass(frozen=True)
class Voice:
    """One real person's name, in the two halves they said it in."""
    id: str
    name: str
    gap_s: float            # their own pause, measured on their own recording
    thanks: bool = False    # <id>-thanks.wav exists: "Thanks for waiting.", same person


def load_voices(root: str) -> List[Voice]:
    """voices.json beside the clips. Only voices somebody has listened to carry "ok": true."""
    p = Path(root or "") / "voices.json"
    if not root or not p.is_file():
        return []
    out = []
    for v in json.loads(p.read_text()):
        have = [(Path(root) / f"{v['id']}-{part}.wav").is_file() for part in ("a", "b", "thanks")]
        if v.get("ok") is True and have[0] and have[1] and v["gap_s"] >= 2:
            out.append(Voice(v["id"], v["name"], float(v["gap_s"]), have[2]))
    return out


def seconds(s: float) -> str:
    n = max(1, round(s))
    return (_WORDS[n] if n < len(_WORDS) else str(n)) + (" second" if n == 1 else " seconds")


def _plain(t: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", t.lower()).strip()


def _num(s: float) -> str:
    return seconds(s).rsplit(" ", 1)[0]


@dataclass
class Listener:
    """One held silence: when it began, when the listener first spoke, and what they said."""
    voice: Voice
    began: Optional[float] = None
    first_sound: Optional[float] = None      # seconds into the silence
    told_at: float = 0.0
    said: str = ""
    sure: bool = True                        # False: we know they spoke, not when
    ended: bool = False

    def start(self, now: float) -> None:
        self.began = now

    def sound(self, now: float) -> None:
        if self.began is None or self.ended or self.first_sound is not None:
            return
        # A sound heard by Relay in the first instant began over the caller's own words.
        self.told_at = now
        self.first_sound = max(0.0, now - SPEECH_LAG_S - self.began)

    def words(self, t: str, last: bool, now: float) -> None:
        if self.began is None or self.ended:
            return
        if last and not self.said and now - self.told_at < 0.3:
            self.sure = False                # no partial came first: both events waited for the turn to end
        self.said = t.strip() or self.said

    def hear(self, ear: Optional[Ear]) -> None:
        """Relay says that they spoke; the call's own audio says when."""
        if ear is None or self.began is None or self.first_sound is None:
            return
        at = ear.spoke(self.began, self.told_at)
        if at is not None:
            self.first_sound, self.sure = at - self.began, True

    @property
    def waited(self) -> bool:
        return self.first_sound is None or self.first_sound >= self.voice.gap_s

    @property
    def kind(self) -> str:
        if self.waited:
            return "waited"
        if _ENCOURAGE.search(self.said):
            return "encouraged"
        return "hello" if _HELLO.search(self.said) else "spoke"


def reveal(now: Listener, before: Optional[Listener] = None) -> str:
    """The two numbers. Built from what the line measured, never by a model."""
    name, need = now.voice.name, now.voice.gap_s
    if now.kind == "waited":
        return f"{seconds(need).capitalize()}. You waited."
    if now.kind == "encouraged":
        return f"You told {name} to take the time, and then you did the waiting. {seconds(need).capitalize()}."
    at = now.first_sound or 0.0
    if not now.sure:
        return f"You spoke before {name} did. {name} needed {_num(need)}."
    if round(at) >= round(need):
        return f"You spoke a breath before {name} did. {name} needed {_num(need)}."
    head = "You spoke right away." if at < 0.75 else f"You spoke at {seconds(at)}."
    if before is not None and not before.waited and before.sure and round(at) > round(before.first_sound):
        head = f"{_num(max(1, before.first_sound)).capitalize()} the first time. {_num(at).capitalize()} this time."
    line = f"{head} {name} needed {_num(need)}."
    if before is None:
        line += (" On the phone, silence sounds like the line went dead. It hadn't." if now.kind == "hello"
                 else f" {name} had heard you. The answer was on its way.")
    return line


@dataclass
class OtherEnd:
    """The call before, or instead of, the practice call."""
    voices: List[Voice]
    base_url: str
    inner: Session
    today: date = field(default_factory=date.today)
    waited_count: Callable[[str], Optional[int]] = lambda voice_id: None   # how many have waited for this voice
    ear: Callable[[], Optional[Ear]] = lambda: None
    stage: str = "greeting"     # greeting, stay_on, ask, first, hold, second, flip, leave, practice, over
    call_sid: str = ""
    heard: List[Listener] = field(default_factory=list)
    patience: str = "long"
    due: Optional[float] = None               # the next thing happens at this second
    flip_silence: float = 0.0                 # the longest the line waited for the date
    _flip_sure: bool = True
    _flip_from: Optional[float] = None
    _setup: Optional[dict] = None
    _asked: bool = False
    _buffer: str = ""                         # the date, as finished turns
    _partial: str = ""
    _last_word: Optional[float] = None        # when it was said, not when we were told
    _sound_at: Optional[float] = None
    _nudged: bool = False
    _bye: bool = False
    _rang: float = 0.0
    _ringing: bool = False                    # the ring's own end must not be taken for a clip's

    # ------------------------------------------------------------ Relay
    def handle(self, msg: dict, now: float) -> List[dict]:
        if self.stage == "practice":
            return self._inner(self.inner.handle(msg, now))
        kind = msg.get("type")
        if kind == "setup":
            self.call_sid, self._setup = msg.get("callSid", ""), msg
            self.due = now + CLIP_LOST_S
            return []
        if kind == "dtmf":
            d = str(msg.get("digit", ""))
            if d == "*":
                return self._end(BYE)
            return self._practice(now) if d == "1" else []
        if kind == "info":
            return self._info(str(msg.get("name")), msg.get("value"), now)
        if kind == "prompt":
            return self._prompt((msg.get("voicePrompt") or "").strip(), bool(msg.get("last", True)), now)
        return []

    def _info(self, name: str, value, now: float) -> List[dict]:
        if name == "agentSpeaking" and value == "off":
            if self.stage == "greeting":
                self.stage, self.due = "stay_on", now + STAY_ON_S
            elif self.stage == "ask" and not self._asked:
                self.due = now + ASK_AGAIN_S
            elif self.stage == "flip" and self._last_word is None:
                self.due = now + FLIP_GIVE_UP_S
            elif self.stage == "leave":
                self.due = now + (0.1 if self._bye else LEAVE_S)
        elif name == "agentSpeaking" and value == "on":
            if self.stage == "stay_on":        # the greeting paused between sentences and goes on
                self.stage, self.due = "greeting", now + CLIP_LOST_S
        elif name == "mediaPlaying" and value == "on":
            if self.stage == "second":         # "Thanks for waiting." follows the name
                self.due = now + CLIP_LOST_S
        elif name == "mediaPlaying" and value == "off":
            if self._ringing:
                self._ringing = False
            elif self.stage == "first":
                cur = self.heard[-1]
                cur.start(now)
                self.stage, self.due = "hold", now + cur.voice.gap_s - PLAY_LAG_S
            elif self.stage == "second":
                self.due = now + BEAT_S
        elif name == "clientSpeaking" and value == "on":
            if self.stage == "hold":
                self.heard[-1].sound(now)
            elif self.stage == "flip":
                self._sound_at = now
        return []

    def _prompt(self, t: str, last: bool, now: float) -> List[dict]:
        if not t:
            return []
        if self.stage == "ask":
            self._asked = True
            if not last:
                self.due = None if not self.due else now + CLIP_LOST_S   # mid-question: never talk over it
                return []
            if _ASKED.search(t) and not self._ringing:
                return self._first_half(now)
            self.due = now + (0.3 if _ASKED.search(t) else SETTLE_S)
        elif self.stage == "hold":
            self.heard[-1].sound(now)         # in case the speaker event was lost
            self.heard[-1].words(t, last, now)
        elif self.stage == "flip":
            if self._flip_from is None:
                self._flip_from = now - 4.0
            if _plain(t) != _plain(self._partial) and not (last and self._partial):   # the closed turn written another way is no new sound
                only_final = last and not self._partial
                heard = self._sound_at if self._sound_at and not self._partial else now
                if only_final and self._last_word is not None:
                    self._flip_sure = False    # told when the turn ended, not when the word began
                self._flip_sound(heard - SPEECH_LAG_S)
                self._last_word = now - SPEECH_LAG_S - (0.5 if only_final else 0.0)
                self._sound_at = None
            self._partial = "" if last else t
            if last:
                self._buffer = f"{self._buffer} {t}".strip()
            self.due = now + (FLIP_DONE_S if self._date() else FLIP_GIVE_UP_S)
        return []

    # ------------------------------------------------------------ clock
    def tick(self, now: float) -> List[dict]:
        if self.stage == "practice":
            return self._inner(self.inner.tick(now))
        if self.stage == "over" or self.due is None or now < self.due:
            return []
        self.due = None
        if self.stage in ("greeting", "stay_on"):
            return self._ring(now, [ROLE])
        if self.stage == "ask":
            if self._asked:
                if self._ringing and now - self._rang < CLIP_LOST_S:
                    self.due = now + 0.3       # they picked up early: the ring ends first
                    return []
                self._ringing = False
                return self._first_half(now)
            self.due = now + CLIP_LOST_S + ASK_AGAIN_S
            return [text(ASK_AGAIN)]
        if self.stage == "first":              # the clip's end was never reported
            return self._info("mediaPlaying", "off", now)
        if self.stage == "hold":
            cur = self.heard[-1]
            self.stage, self.due = "second", now + CLIP_LOST_S
            out = [self._clip(cur.voice, "b")]
            if cur.waited and cur.voice.thanks:
                out.append(self._clip(cur.voice, "thanks"))
            return out
        if self.stage == "second":
            return self._after(now)
        if self.stage == "flip":
            return self._flip_over(now)
        if self.stage == "leave":
            if self._bye:
                return self._end("")
            self._bye, self.due = True, now + CLIP_LOST_S
            return [text(BYE)]
        return []

    def next_due(self) -> Optional[float]:
        return None if self.stage in ("practice", "over") else self.due

    # ------------------------------------------------------------ scenes
    def _clip(self, v: Voice, part: str) -> dict:
        return {"type": "play", "source": f"{self.base_url}/voices/{v.id}-{part}.wav", "interruptible": False}

    def _ring(self, now: float, lines: List[str]) -> List[dict]:
        self.stage, self._asked, self.due = "ask", False, now + 2 * CLIP_LOST_S
        self._ringing, self._rang = True, now
        out = self._patience("quick")
        if len(self.heard):
            out += [text(t) for t in lines]
            lines = []
        out.append({"type": "play", "source": f"{self.base_url}/ring-us.wav", "interruptible": False})
        return out + [text(t) for t in lines]

    def _first_half(self, now: float) -> List[dict]:
        v = self.voices[len(self.heard) % len(self.voices)]
        self.heard.append(Listener(v))
        self.stage, self.due = "first", now + CLIP_LOST_S
        return [self._clip(v, "a")]

    def _after(self, now: float) -> List[dict]:
        cur = self.heard[-1]
        cur.hear(self.ear())
        cur.ended = True
        before = self.heard[-2] if len(self.heard) > 1 else None
        line = reveal(cur, before)
        if cur.kind in ("waited", "encouraged"):
            n = self.waited_count(cur.voice.id)
            if n and n > 1:
                line += f" {n} people have waited for {cur.voice.name} now."
        if len(self.heard) == 1:
            return self._ring(now, [line, NEXT_CALLER_WAITED if cur.waited else NEXT_CALLER])
        self.stage, self.due = "flip", now + FLIP_GIVE_UP_S + CLIP_LOST_S
        # Relay stays quick here too: it only decides how soon we are told a word was said.
        # The waiting is ours, and nothing is answered until the date is whole.
        return [text(line), text(FLIP)]

    # ------------------------------------------------------------ the line's turn to wait
    def _flip_sound(self, at: float) -> None:
        if self._last_word is not None:
            self.flip_silence = max(self.flip_silence, at - self._last_word)

    def _date(self) -> Optional[str]:
        said = f"{self._buffer} {self._partial}".strip()
        # Only the day and the month are said back, so any past leap year completes them. With this year's
        # number, "March 14" was a day to come: heard all December, and not at all from January on.
        for t in (said, f"{said.rstrip('.?! ')} 2000"):
            got = parse_date(t, self.today + timedelta(days=1))
            if got:
                d = got[0].value
                suffix = "th" if 11 <= d.day <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(d.day % 10, "th")
                return f"The {d.day}{suffix} of {d.strftime('%B')}."
        return None

    def _flip_over(self, now: float) -> List[dict]:
        when, ear = self._date(), self.ear()
        gap = ear.longest_gap(self._flip_from, now) if ear and self._flip_from is not None else None
        if gap is not None:
            self.flip_silence, self._flip_sure = gap, True
        if not when:
            line = FLIP_OPEN
        elif self.flip_silence >= 2.5:
            long = f"for {seconds(self.flip_silence)}" if self._flip_sure else "halfway"
            line = f"{when} You stopped {long}. I didn't say a word. {FLIP_END}"
        else:
            line = f"{when} {FLIP_END}"
        self.stage, self.due = "leave", now + LEAVE_S + CLIP_LOST_S
        return [text(f"{line} {LEAVE}")]

    # ------------------------------------------------------------ ways out
    def _practice(self, now: float) -> List[dict]:
        self.inner.handle(self._setup or {"type": "setup"}, now)
        self.stage = "practice"
        return self._patience("long") + [text(self.inner.intro())]   # INTRO, or with a welcome-back

    def _inner(self, out: List[dict]) -> List[dict]:
        if self.inner.stage == "over":
            self.stage = "over"
        return out

    # The practice call's own machinery; nothing here is worded by a model before it starts.
    def foresee(self, now: float) -> Optional[dict]:
        return self.inner.foresee(now) if self.stage == "practice" else None

    def spoke(self, scripted: str, spoken: str, now: float) -> None:
        if self.stage == "practice":
            self.inner.spoke(scripted, spoken, now)

    def own_ready(self, scenario, now: float) -> List[dict]:
        """Your own call (menu 4) works behind the other end too: the scenario goes to the practice call."""
        return self._inner(self.inner.own_ready(scenario, now)) if self.stage == "practice" else []

    def diagnostics(self) -> dict:
        return self.inner.diagnostics()

    def _patience(self, want: str) -> List[dict]:
        if want == self.patience:
            return []
        self.patience = want
        return [{"type": "config", "session": dict(PATIENCE[want])}]

    def time_up(self, now: float) -> List[dict]:
        if self.stage == "practice":
            return self._inner(self.inner.time_up(now))
        return [] if self.stage == "over" else self._end(TIME_UP)

    def _end(self, bye: str) -> List[dict]:
        self.stage = "over"
        return ([text(bye)] if bye else []) + [{"type": "end", "handoffData": json.dumps(self.counts())}]

    def counts(self) -> dict:
        """summary() without what the caller told the practice line: for the log and for Twilio."""
        out = self.summary()
        return {**out, "practice": self.inner.counts()} if "practice" in out else out

    def summary(self) -> dict:
        """Numbers only: who they waited for and when they spoke. Never what they said."""
        out = {"waits": [{"voice": h.voice.id, "needed": h.voice.gap_s, "kind": h.kind,
                          "spoke_at": None if h.first_sound is None else round(h.first_sound, 1)}
                         for h in self.heard if h.ended],
               "flip_silence": round(self.flip_silence, 1)}
        if self.stage == "practice" or self.inner.stage != "menu":
            out["practice"] = self.inner.summary()
        return out
