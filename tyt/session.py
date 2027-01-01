"""One phone call over Twilio ConversationRelay, without the network.

`Session.handle(message, now)` takes a Relay WebSocket message (dict) and
returns the messages to send back. `Session.tick(now)` handles silence. The
FastAPI server only pumps these; tests drive them directly with a fake clock.

Call shape:
  [welcome back: did you make the real call? 1 / 2] -> menu (pick a call)
  -> the worry (1, 2, 3, or hash to skip) -> how sure, 0-10 (one key) -> [say it first? press 1, or wait]
  -> ring -> the practice call
  (floor holder + receptionist; keypad offered at the date-of-birth question)
  -> debrief: did that happen? did you say what you rang for? (skipped: how did it go, 0-10) -> end
Your own call (menu 4, tyt/own.py):
  menu -> "who do you need to ring, and what for?" -> the worry -> how sure -> [say it first?] -> "ringing them now" + ring
  -> the server hands over the scenario Claude wrote meanwhile (`own_ready`) -> the practice call

Two voices: the coach (welcome, prediction, debrief) and the receptionist,
switched with ConversationRelay `config` messages, with a ring between them.
Patience follows the question: long while the caller says something open
(reason, name, date of birth), short when the line waits for a yes or no.
"""
from __future__ import annotations

import copy
import json
import os
import re
from dataclasses import dataclass, field
from datetime import date
from typing import List, Optional

from .floor import HOLD_ACK, NUDGE_1, NUDGE_2, WORDS_PER_SECOND, Action, Floor, _norm

TIME_UP = ("We've been on the line a long while, so I'll end this call here. "
           "Ring again whenever you like. If you'd like to try the real call, now is a good time.")
from .normalize import (as_letters, day_and_month, year_only, collapse, letters_at_end, letters_only, next_letters, says_again, spelled_span, spelling_cut, parse_date, stammered, date_started, joined, year_open, looks_unfinished, may_be_whole, vowelless_name, is_fragment, tokens, said_date, FILLERS, UNITS, TENS, _chunks,
                        PRONOUN_SUBJECTS, SHORT_ANSWER_ENDINGS, OBJECT_VERBS, _date_words_only, _ordinal_suffix)
from .receptionist import _after_no, REQUEST_WORDS, ANYTHING_ELSE, SCENARIOS, Call, Scenario, scenario_for, _BIRTH, _is_bare_closing, _is_done, check_wording, given_name
from .ring import RING_S
from . import bridge, care, meant, menu, own
from . import memory as mem

# Said as the TwiML welcomeGreeting, in the coach voice. Keys interrupt it.
# The fourth choice cost the line's own name and two words of "star ends the call". "Press star
# at any time to stop" ("Star to stop" was heard as "Start a stop") puts
# four words back: the receptionist of a one-key call speaks about 17.5 s after pickup.
INTRO = ("An AI practice line for people who stammer. "
         "Take all the time you need. Press star at any time to stop. "
         "One: pharmacy. Two: doctor. Three: bank. Four: your own call.")
# Before the call: not "how badly might it go?", which mixed
# up fear, the task and how the caller would speak, but the one thing the caller fears will
# happen and how sure they are of it, a prediction the call can test. Keys or words. A worry
# in words that is none of the three is kept as "other" and never said back. Hash (or "skip",
# "none") skips both questions, and the call and its debrief go as they did before (ASK_AFTER).
ASK_WORRY = ("What are you most worried will happen? One: they'll get impatient. "
             "Two: I won't get my name out. Three: they'll hang up. Or hash to skip.")
WORRY_KEYS = "Press one, two or three, or hash to skip."
ASK_SURE = "How sure, zero to ten? Ten is certain."    # right after the worry: "of what" is plain
WORRY_KEYS_MAP = {"1": "impatient", "2": "name", "3": "hang_up"}
WORRIED = mem.WORRIED          # the worry in the line's own words, for the debrief
# After the call: did the feared thing happen, and did the caller still say what they rang
# for (an approach measure, never a rating of speech). Keys 1, 2, 3 answer the first in the
# order it names them; the second says its keys.
ASK_HAPPENED = "Did that happen? Yes, no, or partly."
ASK_HAPPENED_AGAIN = "Did that happen this time? Yes, no, or partly."
HAPPENED_KEYS = "Yes, no, or partly? Or press one, two or three."
ASK_SAID_IT = "Did you still say what you rang for? One yes, two no."
ASK_SAID_IT_NO = "And did you say what you rang for? One yes, two no."   # after "no": no "still" to say
SAID_IT_KEYS = "Press one for yes, or two for no."
# With the worry skipped, the after question of before: the rating said back, then one more go.
ASK_AFTER = "Zero to ten, or in your own words: how badly did it go?"
ASK_AFTER_SECOND = "Zero to ten, or in your own words: how badly did that one go?"
OFFER_BUSIER = ("Want the same call again with a busier receptionist? Brisker, never rude, and I still wait "
                "as long as you need. Press one to try it, or star to stop.")
OFFER_SAME = "Want the same call again, same receptionist? Press one for that, or star to stop."
OFFER_KEYS = "Press one for the call again, or star to stop."
LEVEL_UP = "Okay. Same call, busier receptionist."
SAME_AGAIN = "Okay. Same call again."
BYE_FIRST_CALL_UNFINISHED = "Okay, stopping here. You can call back any time."
BYE_STAR = "Okay, stopping here. If you'd like to try the real call, now is a good time. You can call back any time."
BYE_STAR_MID_SECOND = "Okay, stopping here. If you can, make the real call today, while the first go is fresh. You can call back any time."
BYE_STAR_HARD = "Okay, stopping here. The real call can wait until you choose. You can call back any time."
BYE = "If you can, make the real call today, while this one is fresh. Bye for now."
BYE_HARD = "The real call can wait until you choose. You can call back any time. Bye for now."
# After a sentence that has just named the real call, the goodbye does not name it again.
BYE_AFTER = "If you can, try it today. Bye for now."   # not "when you're ready": waiting to feel ready is the avoidance
BYE_HARD_AFTER = "It can wait until you choose. You can call back any time. Bye for now."
MENU_PROMPT = ("Press one for a pharmacy, two for a doctor's appointment, three for a bank, "
               "or four to practise your own call.")
MENU = {"1": "pharmacy", "2": "doctor", "3": "bank", "4": "own"}
# Key 0, not read out in the menu: only the hard bit of the call, a date of birth with a stop in it, for
# someone who wants to hear the line wait before anything else. It is the one place where the line says
# how long a caller stopped, because here that is what they pressed the key to find out. It says what it
# measured on this call, never a figure from a script.
JUST_WAIT = "Make up a date of birth. Stop halfway, for as long as you like."
JUST_WAIT_ASK = "Hello. Your date of birth, please?"
JUST_WAIT_ANY = "Any date will do. It doesn't have to be yours. Day, month and year, please?"
# "Is this a robot?" is answered by code, at every step: the model plays a receptionist, and on 29.12 it hedged.
AI_LINE = "I'm an AI. There's no person on this line."
NOT_RECORDED = "No. No audio is recorded."
JUST_WAIT_NEXT = "Press one, two or three for a whole practice call, four for your own, or zero to do that again."
# Your own call (tyt/own.py). Fixed words: nothing here is written by a model.
OWN_ASK = "Tell me who you need to ring, and what for. A few words is plenty. Take the time you need."
OWN_AGAIN = "Just a few words is fine: who you're ringing, and what it's about."
RINGING = "Okay, ringing them now."
# The keypad for the date of birth, said by the coach before the first ring a caller hears,
# not by the receptionist in her question (in
# her mouth on every call it is a cued escape; known before the call it is a planned
# accommodation). Once a session, and never to a caller the line remembers: they have heard
# it. The keys still answer the question. Thirteen words, about 5.4 s, on the first call only
# (a keypad choice asked up front cost 8 s of every call). TYT_KEYPAD_PLAN=0: the
# receptionist offers it with the question, as before.
KEYPAD_PLAN = "If they ask your date of birth, you can type it, then hash."
URGENT = own.URGENT_LINE
URGENT_WAIT_S = 20.0      # after the emergency line, quiet this long, then the two keys once more
# After the ring, the longest the line waits for the model's scenario before the built-in one.
OWN_WAIT_S = 2.0
ONE_WAIT_S = 1.5    # after "1" in the prediction, wait this long for a "0" (ten)

# When the line answers. Relay ends a turn after 2 s of silence when its end-of-turn model is
# sure (0.9), otherwise after 5 s. On the calls of 20.12 it was unsure after one finished
# sentence in four ("My name is Daniel Harper.", "No. That's all. Thank you.", "About a 3."),
# and the caller sat in 5-7 s of dead air. So the line decides for itself, from the partial
# transcripts, and Relay's long patience stays as it is underneath:
#   - a turn that looks unfinished is never answered early (the floor holds it, as before);
#   - a sentence the recogniser has closed with a full stop or question mark is answered
#     after FINISHED_S of silence: what Relay already gives in three turns out of four;
#   - words that read as finished but carry no full stop wait UNMARKED_S, nearly Relay's cap:
#     "Can it be delivered", block, "to my house" keeps its time;
#   - "No, that's all" after "Anything else?" needs CLOSE_S; nobody adds to that;
#   - a bare "No." waits BARE_NO_S, even when Relay has ended the turn: "No… actually,
#     one more thing" is one turn.
# TYT_EARLY_CLOSE=0 switches all of it off (Relay's timing alone).
FINISHED_S = 2.5
UNMARKED_S = 4.0
CLOSE_S = 1.5
BARE_NO_S = 3.0
# Patience that learns. Once a held sentence has been finished after a block, or a sound or word has
# been repeated, the receptionist waits longer after every finished-looking answer, for the rest of
# the call. A caller who never does either keeps the times above.
LEARNED_FINISHED_S = 4.0
LEARNED_UNMARKED_S = 6.0
# Rules read the end of a sentence, not its meaning. While the caller is quiet Claude is asked one
# question, does this sentence stop halfway? (voice.ClaudeVoice.stops_halfway). If it does, the words
# get this long, under the 15 s of "I'm still here". Relay can end the turn before Claude has answered
# (23.12: by 0.18 s, and the line spoke into the block), so a turn whose question is still out waits for it,
# never past FINISHED_S from the last word. A "no" releases it at once; a failure is a "no".
HALFWAY_S = 12.0
# A date of birth held mid-year ("the third of March, nineteen…"): "I'm still here" comes 6 s after
# the last word (Relay closes the turn 2 to 5 s in; counted from the close it came anywhere from
# 3 s, too soon for someone in a block), not after STAMMA's 15 s. Test call 21.12: 17 s on the year felt far too
# long, as a caller and in the film. Only the date: everywhere else the 15 s stand.
DATE_HOLD_NUDGE_S = 6.0
# The year may be whole or half ("nineteen eighty", normalize.year_open): after the same 6 s this is asked, once,
# instead of "I'm still here". It names no year: a wrong one said into a block is what it is there to prevent.
YEAR_ASK = "I'm still here. Is that the whole year? If there's more, take all the time you need."
HUSH_TAIL_S = 2.0   # our clock of when the line stops talking is an estimate: speech may run a little longer
REOPEN_S = 15.0     # after the goodbye, "actually, one more thing" still belongs to the practice call
# The bridge (tyt/bridge.py, off unless TYT_BRIDGE=1): after a practice call that did not go
# hard, the line offers to connect the caller to the real number and step out. It hears none of
# that call and records none of it. The typed number goes to the server in handoffData only:
# never into summary(), the transcript or a log line.
BRIDGE_OFFER = ("One more thing. If you'd like to make the real call now, press nine. "
                "I'll connect you and step out. I won't listen and I won't record. Or just hang up.")
BRIDGE_ASK = "Type their number, then the {key} key."
BRIDGE_ASK_AGAIN = "Type their number on the keypad, then the {key} key. Or press star to stop."
BRIDGE_CHECK = "That's {number}. Press one to connect, or two to type it again."
BRIDGE_GO = "Connecting you now. You've just practised this. Good luck."
BRIDGE_NO = {
    "format": "That number looks incomplete. Type it again, then the {key} key.",
    "emergency": "I can't connect that one. If it's an emergency, hang up and dial {emergency} yourself now.",
    "yourself": "That one works from any phone, so hang up and dial it yourself now. Bye for now.",
    "foreign": "I can only connect ordinary numbers in your own country. This one is yours to dial. Bye for now.",
    "premium": "I can only connect ordinary numbers in your own country. This one is yours to dial. Bye for now.",
    "self": "That's this line's own number. Bye for now.",
    "cap": "I've already connected a call today, so this one is yours to dial. Bye for now.",
    "anonymous": "I can't connect from a withheld number. This one is yours to dial. Bye for now.",
}
BRIDGE_GIVE_UP = "I couldn't connect that one. It's yours to dial. Bye for now."
BRIDGE_WAIT_S = 10.0     # after the offer: silence is a no, as after "Want me to remember…?"
BRIDGE_DIGIT_S = 20.0    # between keys while typing the number; once more, then goodbye
BRIDGE_MAX_DIGITS = 16
REMEMBER_WAIT_S = 10.0   # after "Want me to remember…? Press 1. Or hang up.": silence is a no
SAYING_S = 15.0          # an offer that lapses on silence waits this much longer while an answer has begun
REAL_WAIT_S = 8.0        # after "Did you make the real call?" at the welcome-back: silence goes on to the menu

# Saying it first. Telling the listener "I have a stammer" at the start
# of a call is a skill speech and language therapists teach. Byrd, McGill, Gkalitsiou &
# Cappellini 2017, AJSLP 26(1):69–80 (n=173; listeners more often rated speakers who said they
# stutter, at the start of the video, as friendly, outgoing and confident). STAMMA's
# guidance gives the listener's half: "Take the time you need, I'm listening." So before the
# first practice call, once, the coach offers the line and the caller may take it or not.
# Silence or any other key is a no and costs DISCLOSE_WAIT_S after the offer; nothing is asked
# twice, nothing about it is kept, and the busier or same-again call is not offered it again.
# The receptionist's answer is fixed text: never re-worded, never sent to the model. Her "take
# the time you need" answers the caller's own words; unasked, it reads
# as a comment on the caller (receptionist.py, the missed-date line), so it is said nowhere else.
DISCLOSE_LINE = {False: "I have a stammer, so I may take a little longer.",
                 True: "I stutter, so I may take a little longer."}      # a caller on a US number
DISCLOSE_OFFER = "Some people start by saying: {line} Want to try that first? Press one, or just wait."
DISCLOSE_TAKE = "Okay. Say it when they answer."
DISCLOSE_RINGING = "Okay. Say it when they answer. Ringing them now."    # your own call
DISCLOSE_ACK = "Of course. Take the time you need. I'm listening."
DISCLOSE_ACK_SHORT = "Of course. Take the time you need."                # the request came in the same breath
DISCLOSE_WAIT_S = 2.5

# The receptionist's wording comes from a model and takes 0.5-0.8 s (longer on a poor network).
# Asked for when the turn ends, that time is silence on the line. So once the caller's words
# have stood still this long, the session says what it would answer if they were the whole turn
# (Session.foresee) and the server asks for the wording then. Relay needs 1.75 s or more of
# silence to end a turn (0.7 s after a yes-or-no question), so the wording has a head start:
# replayed on the recorded calls of 20.12 it was asked for 1.1-2.25 s before it was needed,
# 0.6 s on the yes-or-no turn, with 9 requests for 6 replies. Words in the middle of a
# sentence stand this long too (half the gaps between partials are over 0.3 s), but those
# read as unfinished and nothing is asked for them.
AHEAD_S = 0.3

# ElevenLabs voice ids. Coach: ConversationRelay's documented en-US default. Receptionist:
# the documented en-GB default (twilio.com/docs/voice/conversationrelay/voice-configuration),
# a different voice for a UK pharmacy, surgery and bank. "off" keeps one voice.
COACH_VOICE = "UgBBYS2sOqTuMpoF3BR0"
RECEPTIONIST_VOICE = "Fahco4VZzobUeiPqni1S"
# For a caller on a US number: the voice id that page uses in its own examples; ElevenLabs lists it
# (GET /v1/voices, 21.12) as a woman with a neutral American accent and a professional tone.
US_RECEPTIONIST_VOICE = "21m00Tcm4TlvDq8ikWAM"

# Turn-detection settings per question, sent as `config` {"session": {...}}
# (twilio.com/docs/voice/conversationrelay/turn-detection: turnMinSilence 100-2000 ms,
# speechTimeout 600-5000 ms and >= turnMinSilence + 300, eotThreshold 0.5-0.9).
# LONG is also the TwiML starting point: the most patience Relay allows.
PATIENCE = {
    "long": {"turnMinSilence": 2000, "speechTimeout": 5000, "eotThreshold": 0.9},
    "quick": {"turnMinSilence": 700, "speechTimeout": 1500, "eotThreshold": 0.8},
}


def text(t: str) -> dict:
    bad = check_wording(t)
    if bad:
        raise ValueError(f"banned wording {bad} in: {t}")
    return {"type": "text", "token": t, "last": True}


def _env_voice(name: str, default: str) -> str:
    v = os.environ.get(name, default)
    return "" if v.lower() in ("", "off", "none") else v


@dataclass
class Session:
    today: date = field(default_factory=date.today)
    stage: str = "menu"          # real_call, menu, describe, urgent, worry, predict, disclose_offer, ringing, disclose, call,
                                 # happened, said_it, debrief, offer_level, remember, bridge_offer, bridge_number, over
    call: Optional[Call] = None
    floor: Floor = field(default_factory=lambda: Floor(unfinished=_menu_unfinished))
    worry: Optional[str] = None  # impatient / name / hang_up / other: never the caller's words
    prediction: Optional[int] = None   # how sure of the worry, 0-10 (None: skipped or not a number)
    happeneds: List[Optional[str]] = field(default_factory=list)   # did the worry happen, per call: yes / no / partly
    said_its: List[Optional[str]] = field(default_factory=list)    # said what they rang for (first call): yes / no / partly
    real_call: Optional[str] = None    # the answer at the welcome-back: yes / not_yet
    _real_until: float = 0.0
    _real_asked: float = 0.0     # when "Did you make the real call?" begins; a 1 or 2 before it is the menu
    _keys_said: tuple = ()       # (call, stage) whose short keys line has been said: once per question
    call_sid: str = ""
    caller: str = ""
    transcript: List[dict] = field(default_factory=list)
    scenario_key: Optional[str] = None
    manner: str = "warm"
    level: int = 1
    levels_done: int = 0
    calls_done: int = 0          # practice calls carried to their end in this session
    _calls: List[Call] = field(default_factory=list)   # every practice call begun: the log counts all of them
    afters: List[Optional[int]] = field(default_factory=list)   # the rating after each call, if a number
    felts: List[Optional[str]] = field(default_factory=list)    # better / same / worse than the guess, or okay / hard
    _before: tuple = ()              # (the coach's question just answered aloud, the answer): the rest may follow a block
    _went_on_at: tuple = ()          # the question said again after the caller went on: once per question
    _added_at: int = -1              # and once more at the name, when a second "and …" follows
    just_wait: bool = False      # key 0: only the date of birth, and then how long the caller stopped
    _word_at: Optional[float] = None    # key 0: when the last new word of the date came
    _words: str = ""
    _closed: float = 0.0         # key 0: Relay ended the turn this long after the last word (0: it has not)
    _longest: tuple = (0.0, 0.0) # key 0: the longest stop inside the date, and when Relay closed the turn in it
    dark: bool = False           # the crisis words came up in this session: no push to anything after
    said_hard: bool = False      # the caller's words for the last call were "hard" or "worse", whatever the number
    offer: str = ""              # what the coach offered after the call: "busier" or "same"
    ring_url: str = ""           # set by the server from PUBLIC_HOST; no ring without it
    coach_voice: str = field(default_factory=lambda: _env_voice("TYT_COACH_VOICE", COACH_VOICE))
    receptionist_voice: str = field(default_factory=lambda: _env_voice("TYT_RECEPTIONIST_VOICE", RECEPTIONIST_VOICE))
    adaptive_patience: bool = field(default_factory=lambda: os.environ.get("TYT_RELAY_DEFAULTS") != "1")
    speaker: str = "coach"       # who is talking now
    voice: str = ""              # the voice id Relay is set to (the TwiML voice = coach)
    patience: str = "long"       # turn-detection settings in force (TwiML starts at long)
    early_close: bool = field(default_factory=lambda: os.environ.get("TYT_EARLY_CLOSE", "1") != "0")
    stepped_out: int = 0         # times the role was stopped because the caller asked (tyt/care.py)
    _out_kind: str = ""          # why the role was last stopped: "stop", "help" or "low"
    ended: str = ""              # done | star | stopped | support | time; "": they hung up
    hush_url: str = ""           # a moment of silence; played over a guarded answer, it stops it
    guarded: int = 0             # answers sent while Relay still counted the caller's turn as open
    hushed: int = 0              # guarded answers the line stopped because the caller went on
    _relay_open: bool = False    # partials have come and Relay has not ended the turn
    _guard: bool = False         # the last thing said was sent guarded: stopping it is up to us
    _one_at: Optional[float] = None
    _foreseen: Optional[tuple] = None   # the standing words foresee() has already answered for
    slower: bool = False         # this caller has blocked or repeated a sound: LEARNED_* from here on
    halfway: int = 0             # times Claude said a sentence stops halfway
    checks_halfway: bool = False # somebody asks Claude and calls judged(): set by the server
    _halfway: str = ""           # the words it said that about
    _whole: str = ""             # the words it last said the opposite about
    _halfway_asked: str = ""     # the words it was last asked about
    _line: tuple = (MENU_PROMPT, "coach")       # the last question, and who asked it
    _back: str = ""              # the stage the caller stepped out of
    _support_until: float = 0.0
    _urgent_said: str = ""        # the words that sounded like an emergency, held for "press one" only
    _urgent_until: float = 0.0
    _support_said: float = 0.0   # when the numbers were last said
    _aside_said: str = ""        # the words that brought them, if they may be the call itself ("my GP, about self-harm")
    _way_told: bool = False      # and how to hear them again has been said
    _numbers_given: bool = False # the caller has heard the numbers and chosen to carry on
    _not_now: bool = False       # the caller has said the emergency is not happening now
    _not_these: bool = False     # and it was about tablets: another emergency's "not now" does not cover them
    _late: Optional[Scenario] = None   # the model's scenario, come while the caller had stepped out
    _closed_at: float = -1e9     # when the receptionist last said goodbye
    own: Optional[Scenario] = None           # your own call: the scenario it is played with
    own_fallback: Optional[bool] = None      # True: a built-in call stood in for the model's
    _own_nearest: Optional[Scenario] = None  # the built-in call closest to the caller's words
    _own_reasked: bool = False
    _pause_told: bool = False        # the line has offered "press two" for more time
    _ring_end: float = 0.0
    memory: Optional[mem.Memory] = field(default_factory=mem.line_memory)   # None: remembers nobody (tyt/memory.py)
    recalled: Optional[dict] = None   # what the line remembered of this number when the call began
    _remember_until: float = 0.0
    disclose_offer: bool = field(default_factory=lambda: os.environ.get("TYT_DISCLOSE", "1") != "0")
    keypad_plan: bool = field(default_factory=lambda: os.environ.get("TYT_KEYPAD_PLAN", "1") != "0")
    _keypad_told: bool = False   # KEYPAD_PLAN said, or not needed: the line remembers this caller
    _disclose: str = ""          # "", "offered", "taken", "skipped": the say-it-first offer, once per call
    _disclose_hold: float = 0.0       # the floor's hold when the offer was made: a new one is "hold on"
    _disclose_until: float = 0.0
    bridge: str = ""             # "", "offered", "typing", "connected", or the reason it was refused: no digits
    _checking: bool = False      # the number has been read back; one connects, two types it again
    _typed: str = ""             # the number as typed; leaves only in the end message's handoffData
    _bridge_until: float = 0.0
    _bridge_nudged: bool = False
    _bridge_tries: int = 0
    _bridge_ok: bool = False     # this goodbye may carry the offer (a finished call that did not go hard)
    _bridge_from: float = 0.0    # keys before the offer is being said are not an answer to it


    @property
    def us(self) -> bool:
        """A caller on a US number hears US English: month before day, a refill, a doctor's office."""
        return self.caller.startswith("+1")

    def __post_init__(self) -> None:
        self.voice = self.voice or self.coach_voice
        self.floor.settle = self._settle
        self.floor.held_nudge = self._held_nudge
        self.floor.linger = self._linger
        self.floor.aside = self._is_aside       # a bound method, so a copy of the session asks itself
        self.floor.hollow = self._is_hollow
        self.floor.half = self._half
        self.floor.grave = self._is_grave
        self.floor.held_line = lambda whole: care.HALF_LINE
        self.floor.closes = self._closes
        self.floor.ask_whole = self._ask_whole
        self.floor.can_close = self._can_close
        self.floor.afresh = self._afresh
        self.floor.answer_in = self._read_back

    def _can_close(self) -> bool:
        """A question answered in one's own words, where the line can take a whole sentence for half of one."""
        held = joined(self.floor.buffer)
        if self._open_year(held) or self._cut_name(held):
            return True
        return (self.stage in ("describe", "worry") or self.stage == "call" and self.call is not None and self.call.stage in ("reason", "done")) \
            and not self._half(held) and not self._aside_kind(held)

    def _read_back(self, text: str) -> bool:
        """One of the answers the line has just read out, and nothing more of its line: people
        answer "What are you most worried will happen?" in the words they were offered."""
        t = tokens(collapse(text))
        if self.stage == "worry" or self.stage == "predict" and self._before[:1] == ("worry",):
            return not set(t) & {"one", "two", "three", "or", "press", "pound", "hash", "skip", "worried"} \
                and _worry(text) in ("impatient", "name", "hang_up")
        if self.stage == "stepped_out":        # "I'd like" [block] "to carry on"
            return care.choice(text) == "go" and not set(t) & {"press", "one", "two", "for", "or", "star"}
        return self.stage == "disclose_offer" and bool(_DISCLOSES.search(" ".join(t))) and not set(t) & {"some", "want", "press"}

    # Relay messages ----------------------------------------------------
    def handle(self, msg: dict, now: float) -> List[dict]:
        hush = self._hush(msg, now)
        if msg.get("type") == "prompt":
            self._relay_open = not msg.get("last", True)
        return hush + self._guarded(self._handle(msg, now))

    def _guarded(self, out: List[dict]) -> List[dict]:
        """Relay cuts anything said while it still counts the caller's turn as open: 10 ms after
        an early answer came an `interrupt`, and the caller heard nothing for 8 s (live call of
        20.12). So an early answer goes out as not interruptible, and _hush stops it instead."""
        said = [m for m in out if m.get("type") in ("text", "play")]
        if not said:
            return out
        self._guard = self._relay_open
        if self._guard:
            self.guarded += 1
            for m in said:
                m["interruptible"], m["preemptible"] = False, m is said[-1]   # a preemptible ring would be cut by the words after it
        return out

    def _hush(self, msg: dict, now: float) -> List[dict]:
        """The caller goes on (or presses a key) over a guarded answer: stop talking.
        A new message replaces a preemptible one, so the line plays a moment of silence."""
        if not self._guard or not self.hush_url:
            return []
        if now >= self.floor.agent_speaking_until + HUSH_TAIL_S:
            self._guard = False
            return []
        kind = msg.get("type")
        if kind != "dtmf" and not (kind == "prompt" and self.floor.more(msg.get("voicePrompt", ""), now, bool(msg.get("last")))):
            return []
        self._guard = False
        self.hushed += 1
        self.floor.on_interrupt("", now)
        return [{"type": "play", "source": self.hush_url, "interruptible": False}]

    def _handle(self, msg: dict, now: float) -> List[dict]:
        kind = msg.get("type")
        if kind == "setup":
            self.call_sid = msg.get("callSid", "")
            self.caller = msg.get("from", "")
            self.recalled = self.memory.recall(self.caller, self.today) if self.memory else None
            self.floor.agent_said(self.intro(), now)
            if mem.asks(self.recalled):          # the greeting ends on "Did you make the real call?"
                self.stage = "real_call"
                self.floor.unfinished = lambda t: _only_empty(t) or looks_unfinished(t) and _real(t) is None
                self._real_until = self.floor.agent_speaking_until + REAL_WAIT_S
                ahead = self.intro().split(mem.REAL_ASK)[0]
                self._real_asked = now + len(ahead.split()) / WORDS_PER_SECOND
            return []          # the intro goes out as welcomeGreeting in TwiML
        if kind == "prompt":
            if self.just_wait and self.stage == "call" and self.call.stage in ("dob", "confirm_dob"):
                said, last = msg.get("voicePrompt", ""), bool(msg.get("last", True))
                if self._open_year(joined(self.floor.buffer)) and not _chunks(tokens(said)):
                    said = ""          # "Yes" to "Is that the whole year?" ends no stop
                # Relay closing a turn the line has already answered brings no new words
                self._time_words(said if self.floor.more(said, now, last) else "", last, now)
            acts = self._heard(msg.get("voicePrompt", ""), msg.get("last", True), now)
            return self._run(acts, now)
        if kind == "interrupt":
            return self._run(self.floor.on_interrupt(msg.get("utteranceUntilInterrupt", ""), now), now)
        if kind == "dtmf":
            digit = str(msg.get("digit", ""))
            self.floor.key_at = now
            if self.stage in ("bridge_offer", "bridge_number"):
                return self._bridge_key(digit, now)
            if self.stage == "support" and digit != "*":
                return self._key_reply(digit, now) if digit == "1" else []
            if self.stage == "stepped_out" and digit != "*":
                return self._key_reply(digit, now)
            if self.stage in ("predict", "debrief") and digit.isdigit():
                return self._predict_key(digit, now)
            if self.stage in ("real_call", "menu", "worry", "predict", "disclose_offer", "debrief", "happened", "said_it",
                              "offer_level", "remember", "urgent") and digit not in ("*",):
                return self._key_reply(digit, now)
            if digit == "0" and self._numbers_given and self.stage in ("describe", "disclose", "call") and not (self.stage == "call" and self.call.stage in ("dob", "over")):
                return self._support(now)      # the way back that needs no word
            if self.stage == "describe" and digit in "01234" and not (self.floor.buffer or self.floor.partial or self.floor.pending) \
                    and not (digit == "2" and self._pause_told):
                self.stage = "menu"            # four by mistake, or she changed her mind: the menu's keys still work here
                self.floor.unfinished = _menu_unfinished
                return self._key_reply(digit, now)
            return self._run(self.floor.on_dtmf(digit, now), now)
        if kind == "info":     # config-updated echo: proof a voice or patience change took effect
            self.transcript.append({"t": now, "info": msg.get("name"), "value": msg.get("value")})
        if kind == "error":
            self.transcript.append({"t": now, "error": msg.get("description")})
        return []

    def intro(self) -> str:
        """The welcome line: INTRO, with one line about last time for a caller the line remembers."""
        return mem.greeting(INTRO, self.recalled)

    def foresee(self, now: float) -> Optional[dict]:
        """What the receptionist will be asked to say if the caller adds nothing more.

        -> the `_voice` context of that reply (the scripted line, the date that must survive
        re-wording, the caller's words), or None: nothing is open, the words are still moving,
        the turn would be held as unfinished, or the answer is not the receptionist's.
        Asked once per standing set of words. It is worked out on a copy; this session, its
        floor and its log are not touched, so a wrong guess costs one unused request and can
        never be spoken (the server matches the line again when the turn really ends).
        """
        f = self.floor
        if self.stage in ("over", "support") or not (f.partial or f.pending):
            self._foreseen = None
            return None
        if f.partial and now - f.partial_at < AHEAD_S - 1e-6:
            return None
        mark = (f.partial, len(f.buffer), f.pending, len(f.log))   # the log grows with every turn
        if mark == self._foreseen:
            return None
        self._foreseen = mark
        twin = copy.deepcopy(self, {id(self.memory): None})   # a guess never saves or forgets anyone
        out: List[dict] = []
        if f.partial:
            out = twin.handle({"type": "prompt", "voicePrompt": f.partial, "last": True}, now)
        if not out and twin.floor.pending:       # a bare "No." that waits for "actually, one more thing"
            out = twin.tick(max(now, twin.floor.pending[1]))
        return next((m["_voice"] for m in out if "_voice" in m), None)

    def spoke(self, scripted: str, spoken: str, now: float) -> None:
        """The server reports the words that really went to TTS after the model re-worded a line."""
        self.floor.voiced(scripted, spoken, now)

    def tick(self, now: float) -> List[dict]:
        return self._guarded(self._tick(now))

    def time_up(self, now: float) -> List[dict]:
        """The call has run as long as one line can give anyone (server.CALL_CAP_S)."""
        if self.stage == "over":
            return []
        if self.stage == "support":
            line = care.SUPPORT_TIME_UP[self._country()]
        elif self.stage == "urgent":
            line = own.URGENT_TIME_UP.format(number=own.emergency_number(self.caller))
        elif self.stage == "stepped_out" and self._out_kind == "low":
            line = care.LOW_TIME_UP[self._country()]
        else:
            line = TIME_UP
        self.stage, self.ended = "over", self.ended or "time"
        out = self._say(line, now, keep=False)
        return out + [{"type": "end", "handoffData": json.dumps(self.handoff())}]

    def _tick(self, now: float) -> List[dict]:
        if self.stage == "over":
            return []
        if self.stage in ("predict", "debrief") and self._one_at is not None and now - self._one_at >= ONE_WAIT_S:
            self._one_at = None
            return self._key_reply("1", now)
        so_far = " ".join(self.floor.buffer + [self.floor.partial or (self.floor.pending or ("",))[0]]).strip()
        saying = bool(so_far) and not _no(so_far)      # a block is not silence; a no needs no more time
        if self.stage == "remember" and now >= self._remember_until + (SAYING_S if saying else 0.0):
            return self._remembered(False, now)
        if self.stage == "real_call" and now >= self._real_until and not (
                self.floor.partial or self.floor.buffer or self.floor.pending):
            self._before = ("real_call", "")       # the "Yes" may still be on its way
            return self._real_answer(None, now)
        if self.stage in ("bridge_offer", "bridge_number") and now >= self._bridge_until + (SAYING_S if saying else 0.0):
            if self.stage == "bridge_number" and not self._bridge_nudged:
                self._bridge_nudged = True
                if self._checking:
                    return self._bridge_check(now)
                return self._bridge_say(BRIDGE_ASK_AGAIN.format(key=self._hash_key()), BRIDGE_DIGIT_S, now)
            return self._bridge_end(mem.NOT_KEPT, now)
        if self.stage in ("bridge_offer", "bridge_number"):
            return []
        if self.stage == "disclose_offer" and self._disclose_due(now):
            self._disclose, self._before = "skipped", ("disclose_offer", "")
            return self._put_through(now)
        if self.stage in ("support", "urgent"):
            self.floor.hold_until = max(self.floor.hold_until, now + 60.0)   # fixed lines only: no nudges
        if self.stage == "support" and now >= self._support_until:
            return self._numbers(care.SUPPORT_AGAIN, care.SUPPORT_REPEAT_S, now)
        if self.stage == "urgent" and self._urgent_until and now >= self._urgent_until:
            self._urgent_until = 0.0
            return self._say(own.URGENT_AGAIN.format(number=own.emergency_number(self.caller)), now)
        if self.floor.reask_due(now):
            again = self._asking()
            if again:
                out = self._say(again, now, self.speaker, keep=False)
                self.transcript[-1]["reask"] = True
                self.floor.reasked = True
                if self.stage == "disclose_offer":
                    self._arm_disclose(now)        # the wait starts again from the end of the question
                return out
        # "press two" only where two reaches the floor (see _handle): elsewhere it is a menu choice or a number
        self.floor.keys_taken = self.stage not in ("describe", "disclose", "call")
        acts = self.floor.tick(now)
        if any(a.kind == "say" and a.text == NUDGE_2 for a in acts):
            self._pause_told = True             # from now on "two" is more time, as she was told
        if any(a.kind == "say" and a.text == YEAR_ASK for a in acts):
            self.call.year_asked = True
        if self.call is not None and any(a.kind == "say" and a.text == NUDGE_1 for a in acts) \
                and self._held_nudge(" ".join(self.floor.buffer)) is not None:
            self.call.quick_nudged = True       # once per date: a second block waits the full 15 s
        return self._run(acts, now)

    # internals ---------------------------------------------------------
    def _predict_key(self, digit: str, now: float) -> List[dict]:
        """One key is the whole answer; only "1" waits briefly in case "0" follows (ten)."""
        if self._one_at is not None:
            self._one_at = None
            return self._key_reply("10" if digit == "0" else "1", now)
        if digit == "1":
            self._one_at = now
            return []
        return self._key_reply(digit, now)

    def _key_reply(self, digit: str, now: float) -> List[dict]:
        self.floor.buffer.clear()      # the key is the answer; a half-said one before it is dropped
        return self._run([Action("reply", f"[key] {digit}")], now)

    def _wanted_patience(self) -> str:
        if self.stage in ("offer_level", "remember", "disclose_offer", "bridge_offer", "bridge_number"):
            return "quick"
        if self.stage == "call" and self.call and self.call.stage == "confirm_dob":
            return "quick"
        return "long"

    def _asking(self) -> str:
        """What the line was asking, for a caller whose own sound cut the question off.
        Short, in the voice that asked, and no word about who interrupted whom."""
        if self.stage == "menu":
            what = "which call: one for pharmacy, two for doctor, three for bank, four for your own."
        elif self.stage == "describe":
            what = "who you need to ring, and what for."
        elif self.stage == "real_call":
            what = "if you made the real call: one yes, two not yet."
        elif self.stage == "worry":
            what = f"what you're most worried will happen. {self._worry_keys()}"
        elif self.stage == "predict":
            what = "how sure you are, zero to ten."
        elif self.stage == "happened":
            what = "if that happened: yes, no, or partly."
        elif self.stage == "said_it":
            what = "if you said what you rang for: one yes, two no."
        elif self.stage == "debrief":
            what = "how badly the call went: zero to ten, or in your own words."
        elif self.stage == "offer_level":
            what = "if you'd like the same call again. Press one to try it, or star to stop."
        elif self.stage == "disclose_offer":
            what = "if you'd like to start the call by saying you may take a little longer. Press one, or just wait."
        elif self.stage == "disclose":
            what = "how I can help, whenever you're ready."
        elif self.stage == "call":
            shown = said_date(self.floor.asked, full=True)
            what = {"reason": "how I can help, whenever you're ready.",
                    "name": "for your name, whenever you're ready.",
                    "dob": ("for your date of birth, whenever you're ready." if self.keypad_plan else
                            "for your date of birth. Say it, or type it on the keypad, whenever you're ready."),
                    "confirm_dob": f"if your date of birth is {shown}." if shown else "",
                    "done": "if there's anything else you need."}.get(self.call.stage, "")
            if self.call.stage == "detail":
                return "I'm still here. " + self.call._slot("ask_detail")
        else:
            what = ""
        return f"I'm still here. I was asking {what}" if what else ""

    def _at_anything_else(self) -> bool:
        return self.stage == "call" and bool(self.call) and self.call.stage == "done"

    # the caller steps out of the role (tyt/care.py) ---------------------
    def _is_aside(self, said: str) -> bool:
        return self._aside_kind(said) is not None

    def _aside_kind(self, said: str) -> Optional[str]:
        """Is this turn about the call itself rather than an answer in it?"""
        if self.stage in ("over", "support"):
            return None
        if self._numbers_given and care.numbers_again(said):
            return "crisis"            # the numbers, asked for by name
        kind = care.signal(said)
        if kind is None and self._numbers_given and self.stage in ("describe", "disclose", "call") and care.wider(said):
            return "crisis"
        if kind == "stop" and self._before[:1] == ("offer_level",) and self.stage == "call" and self.call.stage == "reason" \
                and tokens(self._before[1])[-1:] == ["to"]:
            return None                # "I'd like to" [block] "stop": see _rest_of
        if kind == "pause" and self.stage == "disclose_offer" and _JUST_WAIT.fullmatch(" ".join(tokens(collapse(said)))):
            return None                # "Press one, or just wait": they chose to
        if kind in ("crisis", "low") and self._numbers_given and care.about_the_call(said):
            return None                # they have the numbers and are practising saying this
        if kind == "crisis":
            return kind
        if self.stage in ("stepped_out", "urgent") and not (kind == "low" and self._out_kind != "low"):
            return None                # there the words are the caller's choice
        if kind == "low":
            return kind                # during the call or after it, "hopeless" is never only an answer
        if kind == "pause" and self.stage in ("happened", "said_it") and _happened(said) == "partly" \
                and not _PAUSE_VERB.search(" ".join(tokens(collapse(said)))):
            return None                # "A bit." answers "Did that happen?"; "Wait a bit." is still a pause
        if kind == "pause":
            return kind
        if self.stage not in ("menu", "describe", "worry", "predict", "disclose_offer", "disclose", "call"):
            return None                # after the call "it was too much" is the answer to "how did it go?"
        if kind is None and self.stage == "call" and self.call.stage in ("name", "dob", "confirm_dob", "done") and self._told(said) == "":
            return "told"              # "I stammer": nothing in it is an answer, and the question stays open
        if kind == "help?" and (self.stage == "disclose" or self.stage == "call" and self.call.stage in ("reason", "detail", "done")):
            return None                # "can you help me…" is how a request starts
        return "help" if kind == "help?" else kind

    def _is_grave(self, said: str) -> bool:
        return self._aside_kind(said) in ("crisis", "low") or self._is_urgent(said)

    def _is_urgent(self, said: str) -> bool:
        """Words about an emergency inside a call, unless the caller has said that it is not happening now."""
        if self.stage not in ("menu", "disclose", "call") or said.startswith("["):
            return False
        return (not self._not_now or not self._not_these and own.took_too_much(said)) and own.urgent(said, called=False)

    def _half(self, said: str) -> Optional[str]:
        """May these words be the first half of a sentence? (Floor.half)"""
        if self.stage == "call" and meant.question_begun(said):
            return None                # held as any begun sentence is: "Are you" … "a robot?" was a name (29.12)
        kind = care.half(said)
        if kind == "low":
            return "act" if self._aside_kind(said) else None
        if self.stage == "call" and self.call.stage in ("name", "dob", "done") and spelling_cut(tokens(as_letters(said))) \
                and (self.call.stage == "name" or _more_name(said)):
            return "turn"              # "Harper, H A R P" [block] "E R"
        if self._at_anything_else() and "?" not in said and tokens(collapse(said))[-1:] and tokens(collapse(said))[-1] in _CUT_REQUEST and not _request_unfinished(said):
            return "turn"              # "Can they ring me before" [block] "they come"
        if self.stage == "call" and self.call.asks_back(said) == "no":
            return "turn"              # "I don't know" [block] "if you have it"
        if self._is_urgent(said) and self.floor.unfinished(said):
            return "turn"              # "Is it dangerous, because I have": never held for good
        if self.stage == "call" and self.call.stage == "name" and _may_be_a_name(said):
            return "turn"              # "Ng.", "J P": a name on its own, or a sound on the way to one
        if self.stage == "real_call" and len(tokens(said)) >= 3 and self.floor.unfinished(said):
            return "turn"              # "I tried to."
        if self.stage == "worry" and tokens(said)[-1:] == ["name"] and self.floor.unfinished(said) \
                or self.stage != "call" and re.fullmatch(r"(?:but )?do i (?:really )?(?:have|need) to", " ".join(tokens(said))):
            return "turn"              # "My own name."; "Do I have to?"
        if self.stage == "call" and self.call.stage == "name" and re.fullmatch(r"(?:[A-Z][\w'-]+ )+[A-Z][\w'-]*[aeiouy][\w'-]*[.?!]?|(?:[A-Z][\w'-]+ )+(?:To|On|An|In|Be|So|My)[.?!]?", said.strip()) \
                and self.floor.unfinished(said):
            return "turn"              # "Mary To": a surname the rules take for a small word
        if self.stage not in ("bridge_number", "stepped_out", "support", "urgent") and not (self.stage == "call" and self.call.stage in ("name", "dob", "confirm_dob")) \
                and self.floor.unfinished(said) and may_be_whole(said):
            return "turn"              # "Who do I speak to", "the hospital my dad is in": all of it, or cut
        if self.stage in ("offer_level", "remember", "bridge_offer") and _DONT_WANT_TO.search(" ".join(tokens(collapse(said)))):
            return "turn"              # a no, or "I don't want to" [block] "be here any more": the goodbye waits 6 s
        if self.stage == "stepped_out" and kind == "stop" and care.cant(said):
            return kind                # "I can't" [block] "go on": nobody is told goodbye in the middle of that
        if self.stage == "stepped_out" and tokens(collapse(said)) == ["no"]:
            return "turn"
        if kind is None or self.stage not in ("menu", "describe", "worry", "predict", "disclose_offer", "disclose", "call"):
            return None
        if not self._aside_kind(said):
            return "turn"              # "I need help" answers "How can I help?", and may go on
        if kind == "help":             # to "your name, please?" it is help with that, and is not kept waiting
            return "act" if self.stage in ("menu", "describe", "disclose") else None
        return kind

    def _is_hollow(self, said: str) -> bool:
        """"Sorry." and "Hi." are sounds a person makes on the way to an answer. Taken as the
        answer they became the caller's name, their date of birth, their reason for calling.
        With a question mark ("Sorry?") they ask for the question again, and that is a turn."""
        if self.stage not in ("real_call", "describe", "worry", "predict", "disclose", "call", "happened", "said_it",
                              "debrief") or said.startswith("[") or "?" in said:
            return False
        return bool(_HOLLOW.fullmatch(" ".join(tokens(collapse(said)))))

    def _aside(self, said: str, now: float) -> List[dict]:
        kind = self._aside_kind(said)
        self._aside_said = said if kind in ("crisis", "low") and care.an_answer_too(said) else ""
        if kind == "crisis":
            return self._support(now)
        if kind == "pause":            # the spoken twin of two-two: whoever is speaking waits
            self.floor.hold(now)
            self._word_at, self._words = None, ""      # key 0: a wait they asked for is not a stop inside the date
            self.transcript.append({"t": now, "agent": HOLD_ACK, "nudge": True})
            return [text(HOLD_ACK)]
        if kind in ("stop", "help", "low"):
            return self._step_out(kind, now)
        if kind == "told":
            return self._say(DISCLOSE_ACK, now, "receptionist", keep=False)
        return self._turn(said, now)

    def _told(self, said: str) -> Optional[str]:
        """The answer in a turn that also says the caller stammers: "" when it holds none, and that is the usual
        case: people wrap "I stammer" in all kinds of words, so what is left is an answer only when it is plainly a
        name, a date or a request. None: the turn does not say so, or says it inside a request."""
        at = self.call.stage
        if not _says_stammer(said, open_words=at in ("name", "dob")):
            return None
        if at == "name":
            return _name_beside(said)
        if at == "dob":
            if self.floor.buffer and any(isinstance(c.value, int) and c.value > 1 for c in _chunks(tokens(collapse(said)))):
                return None            # "Sorry, I got stuck, eighty one": the rest of the held date
            return _date_beside(said)
        if at == "confirm_dob":
            return said if set(tokens(collapse(said))) & {"yes", "yeah", "yep", "correct", "right", "no", "nope", "wrong"} else ""
        return _request_beside(said)

    def _clear_floor(self) -> None:
        self.floor.buffer.clear()
        self.floor.keypad_digits.clear()
        self.floor.partial = ""
        self.floor.pending = None
        self.floor.collecting_digits = False
        self.floor.unfinished = _only_empty

    def _step_out(self, kind: str, now: float) -> List[dict]:
        """Stop the role. The coach hands the choice back: a pause, carry on, or finish."""
        where = self.call.stage if self.stage == "call" else self.stage
        if self.stage not in ("stepped_out", "urgent"):
            self._back = self.stage
        self.stage = "stepped_out"
        self.stepped_out += 1
        self._out_kind = kind
        self._clear_floor()
        if kind == "low":
            return self._say(care.LOW_OUT[self._country()], now)
        return self._say(care.STEP_OUT if kind == "stop" else care.HELP_OUT.format(hint=care.HINTS[where]), now)

    def _country(self) -> str:
        """Whose numbers to say: the caller's own country, or both when it is not known."""
        return "us" if self.us else "uk" if self.caller.startswith("+44") else ""

    def _step_in(self, now: float, said: str = "") -> List[dict]:
        """Carry on: the same question again, from whoever asked it, and no ring. `said`: words
        that were an answer all along; nobody is asked for what they have just got out."""
        line, speaker = self._line
        self.stage, self._back = self._back, ""
        self.floor.hold_until = now
        if self.stage == "ringing":
            self._ring_end = now
            return self.own_ready(self._late, now)
        if self.stage in ("real_call", "remember", "bridge_offer", "bridge_number"):
            self.stage = "menu"        # what was on offer there has gone by
            return self._say(f"Okay. {MENU_PROMPT}", now)
        if self.stage == "call":
            self.floor.collecting_digits = self.call.stage == "dob"
            self.floor.unfinished = self._call_unfinished()
        elif self.stage in ("describe", "disclose", "worry"):
            self.floor.unfinished = looks_unfinished
        elif self.stage == "disclose_offer":
            self.floor.unfinished = self._offer_held
        if said and self.stage == "describe":
            return self._own_go(said, now)
        if said and (self.stage == "disclose" or self.stage == "call" and self.call.stage in ("reason", "detail")):
            back = self._back_line()
            out = self._say(back, now, keep=False)
            at = now + len(back.split()) / 2.4
            self._hand_over_quietly(out)
            return out + (self._disclosed(said, at) if self.stage == "disclose" else self._call_turn(said, at, ring=False))
        if speaker != "receptionist":
            out = self._say(f"Okay. {line}", now)
            if self.stage == "disclose_offer":
                self._arm_disclose(now)
            return out
        back = self._back_line()
        out = self._say(back, now)
        return out + self._say(line, now + len(back.split()) / 2.4, "receptionist", ring=False)

    def _back_line(self) -> str:
        if not self._numbers_given or self._way_told:
            return care.BACK
        self._way_told = True
        return care.BACK_WORD if self.stage == "call" and self.call.stage == "dob" else care.BACK_ZERO

    def _hand_over_quietly(self, out: List[dict]) -> None:
        """Back to the receptionist's voice, without the ring."""
        out += self._hand_to("receptionist", False)[0]

    def _support(self, now: float) -> List[dict]:
        """The crisis words and the numbers, then quiet. The line stays; one key goes back, star hangs up."""
        if self.stage not in ("stepped_out", "urgent"):
            self._back = self.stage
        self.stage, self.ended = "support", "support"
        self._clear_floor()
        return self._numbers(care.CRISIS, care.SUPPORT_STAY_S, now)

    def _numbers(self, lines: dict, quiet: float, now: float) -> List[dict]:
        line = lines[self._country()]
        out = self._say(line, now)
        stay = len(line.split()) / 2.4 + quiet
        self._support_until, self._support_said = now + stay, now
        self.floor.hold(now, stay + 60.0)          # no "I'm still here" on top of this
        return out

    def _heard(self, said: str, last: bool, now: float) -> List[Action]:
        if self.stage == "call" and self.call.stage in ("name", "dob", "detail", "done"):
            begun = joined(self.floor.buffer) if self.call.stage == "name" else "" if self.call.requests else self.call.name_said
            said = next_letters(begun, said) or said       # "Maria, M A R I" [block] "Hey.": the last A
        if self.stage == "call" and not self.slower:
            before = self.floor.went_on
            self.slower = stammered(said) and not self.floor.echo(said, now)
            acts = self.floor.on_prompt(said, last, now)
            self.slower = self.slower or self.floor.went_on > before
            return acts
        return self.floor.on_prompt(said, last, now)

    def _open_answer(self, whole: str) -> bool:
        """The receptionist's question is one that people answer in their own words: more may come."""
        return self.early_close and self.stage == "call" and self._wanted_patience() == "long" \
            and not self._date_said(whole) and not _asks_again(whole) and not self._is_grave(whole) and not own.urgent(whole) \
            and not (self._at_anything_else() and _is_done(collapse(whole)))

    def _date_said(self, whole: str) -> bool:
        """A whole date of birth: nothing more is coming."""
        return self.call.stage == "dob" and bool(parse_date(whole, self.today, self.us))

    def _more_time(self, whole: str) -> float:
        """Seconds of quiet this caller's finished-looking words need. 0: nothing asks for more."""
        if not whole or not self._open_answer(whole):
            return 0.0
        if self._halfway and self._halfway == _norm(whole):
            return HALFWAY_S
        if self.slower:
            return LEARNED_FINISHED_S if whole.rstrip()[-1:] in ".?!" else LEARNED_UNMARKED_S
        return 0.0

    def _answer_out(self, whole: str) -> bool:
        """Claude has been, or is about to be, asked about these words and has not answered."""
        return self.checks_halfway and self._whole != _norm(whole) and self._open_answer(whole) and self._can_ask(whole)

    def ask_halfway(self, now: float) -> Optional[tuple]:
        """-> (the question, the caller's words) to ask Claude about, once per standing set of words;
        None: nothing is open, the words still move, or the line already knows."""
        f = self.floor
        words = f.partial or (f.pending[0] if f.pending else "")
        if not words or now - f.partial_at < AHEAD_S - 1e-6:
            return None
        whole = " ".join(f.buffer + [f.partial]).strip() if f.partial else words
        if self._halfway_asked == _norm(whole) or not self._open_answer(whole) or not self._can_ask(whole):
            return None
        self._halfway_asked = _norm(whole)
        return f.asked, whole

    def _can_ask(self, whole: str) -> bool:
        return len(tokens(whole)) >= 2 and not (self._aside_kind(whole) or self._is_hollow(whole) or self._half(whole)
                                                or self.floor.unfinished(whole))

    def judged(self, whole: str, halfway: bool) -> None:
        """Claude's answer. It counts only while these are still the caller's last words."""
        if halfway:
            self._halfway = _norm(whole)
            self.halfway += 1
        else:
            self._whole = _norm(whole)
        self.floor.due(whole, self.floor.partial_at + self._linger(whole))

    def _settle(self, whole: str) -> Optional[float]:
        """Seconds a still partial transcript must stand before the line answers it.
        None: leave the end of the turn to Relay."""
        if not self.early_close:
            return None
        if not self.floor.half_asked and (self._half(self.floor.partial) or self._half(joined(self.floor.buffer + [self.floor.partial]))):
            return None                # "I can't…" may be "I can't make Thursday"
        if self._aside_kind(self.floor.partial):
            return FINISHED_S          # "Hold on." reads unfinished, and is not
        if self._is_hollow(self.floor.partial):
            return None                # "Hi." and a block: the request has not been said yet
        if self._wanted_patience() == "quick":
            return None                # yes/no questions: Relay ends those turns in 0.7-1.5 s
        if self.floor.unfinished(whole):
            return None
        if self.stage != "menu" and _asks_again(whole):
            return FINISHED_S
        if self.stage == "menu" and not _menu_choice(whole):
            return None
        if self.stage == "predict" and _number(whole) is None:
            return None
        if self.stage == "worry" and _worry(whole) is None:
            return None
        if self.stage == "happened" and _happened(whole, self.worry) is None:
            return None
        if self.stage in ("said_it", "real_call") and _said_it(whole) is None:
            return None
        if self.stage == "debrief" and not _answers_debrief(whole):
            return None
        if self._at_anything_else() and _is_done(collapse(whole)):
            return BARE_NO_S if _is_bare_closing(collapse(whole)) else CLOSE_S
        return self._more_time(whole) or (FINISHED_S if whole.rstrip()[-1:] in ".?!" else UNMARKED_S)

    def _linger(self, whole: str) -> float:
        """Silence a turn needs even after Relay has ended it."""
        if self.early_close and self._at_anything_else() and _is_bare_closing(collapse(whole)):
            return BARE_NO_S
        return self._more_time(whole) or (FINISHED_S if self._answer_out(whole) else 0.0)

    def _say(self, t: str, now: float, speaker: str = "coach", ring: bool = True, keep: bool = True) -> List[dict]:
        out: List[dict] = []
        if keep and self.stage not in ("stepped_out", "support", "urgent", "over"):
            self._line = (t, speaker)
        out, ring = self._hand_to(speaker, ring)
        want = self._wanted_patience()
        if self.adaptive_patience and want != self.patience:
            out.append({"type": "config", "session": dict(PATIENCE[want])})
            self.patience = want
        self._word_at, self._words = None, ""      # key 0: the line's own turn is no part of the caller's stop
        self.floor.agent_said(t, now + (RING_S if ring else 0.0))
        self.transcript.append({"t": now, "agent": t})
        out.append(text(t))
        return out

    def _hand_to(self, speaker: str, want_ring: bool) -> tuple:
        """Switch the voice to `speaker`, with the ring before the receptionist when wanted.
        -> (messages, whether the ring was played)."""
        out: List[dict] = []
        ring = False
        if speaker != self.speaker:
            voice = self.coach_voice
            if speaker == "receptionist":
                desk = self.receptionist_voice
                if desk and self.us:      # "off" keeps one voice for everyone
                    desk = _env_voice("TYT_US_RECEPTIONIST_VOICE", US_RECEPTIONIST_VOICE) or desk
                voice = (self.level == 2 and _env_voice("TYT_BUSY_VOICE", "")) or desk or voice
            if voice and voice != self.voice:
                out.append({"type": "config", "language": {"voice": voice}})   # applies from the next text
                self.voice = voice
            if speaker == "receptionist" and self.ring_url and want_ring:
                out.append({"type": "play", "source": self.ring_url})
                ring = True
            self.speaker = speaker
        return out, ring

    def _run(self, acts: List[Action], now: float) -> List[dict]:
        out: List[dict] = []
        for a in acts:
            if a.kind == "say":
                self.transcript.append({"t": now, "agent": a.text, "nudge": True})
                out.append(text(a.text))
            elif a.kind == "end":
                out += self._finish(now, early=True)
            elif a.kind == "reply":
                self.transcript.append({"t": now, "caller": a.text})
                out += self._turn(a.text, now, now if a.at is None else a.at)
            elif a.kind == "aside":
                self.transcript.append({"t": now, "caller": a.text})
                out += self._aside(a.text, now)
        return out

    def _pick_up(self, now: float) -> List[dict]:
        """The caller made a sound or said "okay" while the coach was still talking. If that
        stopped the coach, carry on from the sentence that was cut; if not, it plays on."""
        rest = self.floor.rest()
        if rest:
            return self._say(rest, now, keep=False)
        self.floor.reask_later(now)
        return []

    def _turn(self, said: str, now: float, at: Optional[float] = None) -> List[dict]:
        """One finished turn. The rest of the answer before, said after a block that outlasted the
        next question, is not an answer to that question."""
        at = now if at is None else at
        before, self._before = self._before, ()
        if meant.about_the_line(said)[0]:
            return self._answer(said, now, at)
        if before and not said.startswith("["):
            out = self._rest_of(before[0], before[1], said, now, at)
            if out is not None:
                return out
        stage = self.stage
        out = self._answer(said, now, at)
        if not said.startswith("[") and self.stage != "over" and (
                stage in _ASKS_ONCE and self.stage != stage or stage in _TWO_WAYS and self.stage == stage):
            self._before = (stage, said)
        elif stage == "menu" and self.stage in ("worry", "describe"):
            self._before = (stage, "")             # the wrong key: "Sorry, I meant the doctor."
        return out

    def _rest_of(self, asked: str, first: str, said: str, now: float, at: float) -> Optional[List[dict]]:
        """`said`, taken as the end of `first`, the answer to the question at `asked`; None when it
        is an answer to the question on the table now."""
        t = [w for w in tokens(collapse(said)) if w not in FILLERS]
        was = tokens(collapse(first)) or [""]
        opening = self.stage == "disclose" or self.stage == "call" and self.call.stage == "reason" and not self.call.requests
        if asked == "offer_level" and opening and _TAKEN_BACK.fullmatch(" ".join(t)):
            # "I'd like to" [block] "stop": they never asked for a second call, so there was none.
            self._calls.pop()
            self.call, self.level, self.manner, self.stage = self._calls[-1], 1, "warm", "offer_level"
            return self._finish(now, lead="Okay.")
        if not t or care.signal(said) or _asks_again(said):
            return None
        whole = f"{first.rstrip(' .,!?')} {said}".strip()
        out = self._rest_of_a_choice(asked, was, t, whole, said, opening, now, at)
        if out is not None:
            return out
        if set(t) <= _COURTESY and self.stage in ("worry", "predict"):
            return [] if self.floor.question_out(at) else self._pick_up(now)      # "The doctor" … "please."
        if asked == "menu" and self.stage in ("worry", "describe"):
            pick = menu.corrected(said)
            if pick.key and pick.key != self.scenario_key:
                self.stage = "menu"                # "The bank" … "no, sorry, the doctor"
                return self._answer(said, now, at)
            if first and self.stage == "worry" and self.scenario_key != "own" and t[0] in ("about", "for", "regarding") \
                    and not set(t) & {"being", "getting", "not", "having", "them", "they"} and _worry(said) == "other":
                return self._say(self._ask_worry_line(), now) if self.floor.question_out(at) else self._pick_up(now)   # "The bank" … "about my card"
        if (asked == "describe" or asked == "menu" and self.scenario_key == "own") and self.stage == "worry" and _worry(said) in (None, "other") \
                and (t[0] in _OF_THE_REQUEST or was[-1] in OBJECT_VERBS):
            # "My landlord" … "about the boiler": the model is asked again with all of it.
            if own.urgent(whole):
                return self._urgent(whole, now)
            self._own_nearest = own.nearest(whole, self.us)
            out = self._say(self._ask_worry_line(), now)
            out[-1]["_fill"] = whole
            return out
        if asked == "worry" and self.stage == "predict" and _number(said) is None and not set(t) & _HOW_SURE and not _WORRY_SKIP.fullmatch(" ".join(t)):
            w = _worry(whole)
            self.worry = w if w not in (None, "skip", "other") else self.worry       # "They'll hang" … "up on me"
            return self._say(ASK_SURE, now)
        if asked in ("worry", "predict") and self.stage in ("call", "disclose_offer") \
                and (self.stage != "call" or self.call.stage == "reason") \
                and (t[0] in ("or", "out", "of", "and") or was[-1] in ("or", "out", "of") if asked == "predict" else t[0] in ("really", "much", "at")) \
                and all(w in _OF_THE_NUMBER or w in UNITS or w in TENS or w.isdigit() for w in t):
            if self.stage == "call":
                return self._say(self._line[0], now, "receptionist", ring=False)
            return [] if self.floor.question_out(at) else self._pick_up(now)
        if asked == "happened" and self.stage == "said_it" and t[0] not in ("yes", "no", "i") \
                and (t[0] in _THEM or was[-1] in _THEM | {"were", "was"} or was[-1] in _CUT_BEFORE and _said_it(said) is None):
            # "No" … "it didn't", "No, they were" … "really nice": about them, not about what the caller said.
            return self._say(self._ask_said_it(), now)
        return None

    def _rest_of_a_choice(self, asked: str, was: List[str], t: List[str], whole: str, said: str, opening: bool,
                          now: float, at: float) -> Optional[List[dict]]:
        """The same at the questions with a yes or a no: saying it first, one more go, the real
        call, the keypad, stepping out; and at the caller's own words about their speech."""
        out_now = self.floor.question_out(at)
        if asked == self.stage:
            # "I don't" … "want to": the two halves are one answer, and neither is one alone.
            if asked == "support":
                # "I can't" … "carry on" never puts anyone back in a practice call.
                return self._answer(whole, now, at) if care.back_to_it(said) != care.back_to_it(whole) else None
            if asked == "urgent":
                if not _practising(said) or _practising(whole):
                    return None
                return self._say(own.URGENT_AGAIN.format(number=own.emergency_number(self.caller)), now)     # "it's a real" … "one"
            if asked == "stepped_out":
                if set(t) <= _COURTESY:
                    return []                  # "Give me a minute" … "please"
                split = was[-1] in _CUT_WANT or care.choice(said) is None
                return self._answer(whole, now, at) if split and care.choice(whole) not in (None, care.choice(said)) else None
            if asked == "bridge_number" and all(w.isdigit() or w in UNITS or w in ("oh", "double") for w in t + was):
                return []                      # still reading the number out: they have been told to type it
            if (_no(whole), _yes(whole)) != (_no(said), _yes(said)) and (_no(whole) or _yes(whole)) and not _no(said):
                return self._answer(whole, now, at)
            return None
        if asked in ("stepped_out", "urgent", "support"):
            # "Yes" … "carry on please": they are back already, and it is no answer to what is asked there.
            if not set(t) <= _BACK_ON or self.stage in ("happened", "said_it", "debrief", "offer_level"):
                return None
            line, speaker = self._line
            return self._say(line, now, speaker, ring=False) if out_now else self._pick_up(now)
        if asked == "disclose_offer" and was == [""] and self.stage == "call" and opening:
            # Silence put the call through, and the "Yes" was on its way all the time.
            if not (_yes(said) and set(t) <= _OFFER_ON):
                return None
            self.stage, self._disclose = "disclose", "taken"
            ask = self._line[0]
            out = self._say(DISCLOSE_TAKE, now)
            return out + self._say(ask, now + len(DISCLOSE_TAKE.split()) / WORDS_PER_SECOND, "receptionist", ring=False)
        if asked in ("disclose_offer", "offer_level") and opening and set(t) <= _OFFER_ON:
            # "Yes" … "please", "No" … "thank you": not what they rang for.
            self._before = (asked, whole)
            return self._say(self._line[0], now, "receptionist", ring=False) if out_now else self._pick_up(now)
        if asked == "disclose" and opening and not _REQUEST.search(collapse(said)) \
                and (set(t) <= _SPEECH_ON or _DISCLOSES.search(collapse(said)) and not _after_disclosure(said)):
            # "I have a stammer" … "so I may take a little longer": still the disclosure.
            self._before = (asked, whole)
            return self._say(DISCLOSE_ACK, now, "receptionist", keep=False)
        if asked == "real_call" and self.stage == "menu" and not _menu_choice(said):
            r = _real(whole)
            if self.real_call is None and r:
                return self._real_answer(r, now)
            if t[0] in _REAL_ON:
                return [] if out_now else self._pick_up(now)
        if asked == "bridge_offer" and self.stage == "bridge_number" and set(t) <= _OFFER_ON | {"connect", "me", "them", "call", "ring"}:
            return []
        if asked == "debrief" and self.stage == "offer_level":
            after, felt = _rating(whole), _felt(whole)
            cut = was[-1] in _CUT_FELT
            if self.afters[-1] is None and self.felts[-1] is None and (after is not None or felt) and (cut or not (_yes(said) or _no(said))):
                self.said_hard = felt in ("hard", "worse")     # "It" … "went better than I thought"
                self.afters[-1], self.felts[-1] = after, felt
                return self._rated(now)
        if asked == "said_it" and self.stage == "offer_level" and _SAID_ON.match(" ".join(t)):
            # "Yes" … "yes I did" is not a yes to another call.
            return self._say(OFFER_BUSIER if self.offer == "busier" else OFFER_SAME, now) if out_now else self._pick_up(now)
        return None

    def _answer(self, said: str, now: float, at: float) -> List[dict]:
        keyed = said.startswith("[key]")
        about, rest = meant.about_the_line(said)
        if about and self.stage != "over" and not self._is_urgent(said):
            return self._what_it_is(about, rest, now, at)
        if self.stage in ("bridge_offer", "bridge_number"):
            return self._bridge_turn(said, now)
        if self.stage == "stepped_out":
            pick = care.choice(said)
            if pick == "go":
                said, self._aside_said = self._aside_said, ""
                self._numbers_given = self._numbers_given or self._out_kind == "low"
                return self._step_in(now, said)
            if pick == "end":
                return self._finish(now, early=True)
            out = self._say(care.PAUSED if pick == "pause" else care.KEYS, now)
            if pick == "pause":
                self.floor.hold(now)
            return out
        if self.stage == "urgent":
            if said == "[key] 1" or (not keyed and _practising(said)):
                said, self._urgent_said, self.ended = self._urgent_said, "", ""
                self._not_now, self._not_these = True, self._not_these or own.took_too_much(said)
                return self._step_in(now, said)
            if self._urgent_until:
                self._urgent_until = 0.0
                return self._say(own.URGENT_AGAIN.format(number=own.emergency_number(self.caller)), now)
            return []
        if self.stage == "support":
            if care.back_to_it(said):
                said, self._aside_said, self.ended = self._aside_said, "", ""
                self._numbers_given = self.dark = True
                return self._step_in(now, said)
            if now - self._support_said < care.SUPPORT_ANSWER_S:
                return []
            return self._numbers(care.SUPPORT_AGAIN, care.SUPPORT_STAY_S, now)
        if self._is_urgent(said):
            return self._urgent(said, now)
        if not keyed and _asks_again(said):
            again = self._say_again(now)
            if again is not None:
                return again
        if self.stage == "real_call":
            return self._real_turn(said, keyed, now, at)
        if self.stage == "menu":
            if self.recalled and self.memory and (said == "[key] 9" or "forget" in tokens(collapse(said))):
                return self._say(f"{self._forget()} {MENU_PROMPT}", now)
            key = _menu_choice(said)
            if said == "[key] 0":
                return self._just_wait(now)
            self.just_wait = False
            if not key:
                if not keyed and now < self.floor.agent_speaking_until:
                    self.floor.reask_later(now)
                    return []          # a word over the welcome: the choices are being said right now
                return self._say(MENU_PROMPT, now)
            self.scenario_key = key
            if key == "own":
                self.stage = "describe"
                self.floor.unfinished = _rings_unfinished  # a block in "the d… dentist" is held
                if not keyed and menu.choose(said).described:
                    return self._describe(said, now)       # "My landlord, about the boiler.": said already
                return self._say(OWN_ASK, now)
            return self._ask_worry(now)
        if self.stage == "describe":
            return self._describe(said, now)
        if self.stage == "worry":
            return self._worry_turn(said, keyed, now, at)
        if self.stage == "predict":
            self.prediction = _number(said)
            return self._predicted(now)
        if self.stage == "disclose_offer":
            return self._disclose_answer(said, keyed, now, at)
        if self.stage == "disclose":
            return self._disclosed(said, now)
        if self.stage in ("debrief", "happened") and now - self._closed_at <= REOPEN_S and _reopens(said):
            # The caller went on after a long pause: the goodbye came too soon. Back to the
            # receptionist, no ring, and the practice call is not counted twice.
            self.stage = "call"
            self.call.stage = "done"
            self.calls_done -= 1
            self.levels_done = min(self.levels_done, self.calls_done)    # and nor is its level
            return self._call_turn(said, now, ring=False)
        if self.stage == "call":
            rest = self._told(said) if self.call.stage in ("name", "dob", "done") and not keyed else None
            if rest:
                out = self._say(DISCLOSE_ACK_SHORT, now, "receptionist", keep=False)       # "I stammer. It's Sam Lee."
                return out + self._call_turn(rest, now + len(DISCLOSE_ACK_SHORT.split()) / WORDS_PER_SECOND)
            if self._went_on(said, at):
                if not self._letters_on(said):
                    self._went_on_at = (self.calls_done, self.call.stage)
                if self.call.stage == "name":
                    self.call.why += " " + said      # "I need to cancel" … "my appointment"
                if self.call.stage != "name" and self.call.name and _more_name(said):
                    self.call.add_to_name(said)      # "My name is Daniel." … "Harper."
                if self.call.stage == "done":
                    return self._say(ANYTHING_ELSE, now, "receptionist", ring=False)
                return self._say(self._line[0], now, "receptionist", ring=False)
            if self.call.stage == "reason" and not self.just_wait and _TELLS.search(collapse(said)) \
                    and not _REQUEST.search(collapse(said)) and not _after_disclosure(said):
                self._before = ("disclose", said)
                return self._say(DISCLOSE_ACK, now, "receptionist", keep=False)     # said without being offered it
            return self._call_turn(said, now, more=self._request_goes_on(said, at))
        if self.stage == "debrief":
            words = set(tokens(collapse(said)))
            if words and words <= _THANKS:
                return []              # "Thank you." over the goodbye is not an answer to the question
            if words & {"bye", "goodbye"} and not _answers_debrief(said):
                return self._finish(now, lead="Okay.")
            after, felt = _rating(said), _felt(said)
            if after is None and not keyed and (felt is None or _backchannel(said)) \
                    and not self.floor.question_out(at):
                return self._pick_up(now)      # "okay" under the summary is not the rating
            self.said_hard = felt in ("hard", "worse")
            self.afters.append(after)
            self.felts.append(felt)
            return self._rated(now)
        if self.stage == "happened":
            return self._happened_turn(said, keyed, now, at)
        if self.stage == "said_it":
            return self._said_it_turn(said, keyed, now, at)
        if self.stage == "offer_level":
            plain = said if keyed else meant.settle(meant.words(said))
            again = None if keyed else meant.last_word(said) or meant.again(plain + "?" * said.rstrip().endswith("?"))
            if again == "no" or again is None and _no(plain):
                return self._finish(now, lead="Okay.")         # stopping is allowed at any moment
            if not keyed and not self.floor.question_out(at, strict=True):
                return self._pick_up(now)      # nothing said before the offer was out is consent
            if again == "yes" or again is None and _yes(plain):
                return self._level_up(now) if self.offer == "busier" else self._again(now)
            return self._say(OFFER_KEYS, now, keep=False)
        if self.stage == "remember":
            if keyed:
                return self._remembered(True, now) if said == "[key] 1" else \
                    self._remembered(False, now) if said == "[key] 9" else self._say(mem.OFFER_KEYS, now, keep=False)
            words = set(tokens(collapse(said)))
            if _no(said) or (words and words <= _THANKS):
                return self._remembered(False, now)
            if not self.floor.question_out(at, strict=True):
                return self._pick_up(now)
            if _yes(said):
                return self._remembered(True, now)
            return self._say(mem.OFFER_KEYS, now, keep=False)
        return []

    def _went_on(self, said: str, at: float) -> bool:
        """The line answered a sentence that sounded finished; the caller, who was in a block,
        went on with it and stopped the next question before it was asked. Those words belong
        to the answer before, not to a question they never heard: the question is said again,
        word for word, once."""
        if self._letters_on(said):
            return True                # "Harper, H A R P" … "E" … "R": as many blocks as it takes
        if self.call.asks_back(said) and self.floor.question_out(at):
            return False
        if self.call.stage == "name" and (letters_only(said) or spelled_span(tokens(as_letters(said)))):
            return False               # "Anna, A N N A" is the name, not the end of the request
        if said.startswith("[") or self._line[1] != "receptionist":
            return False
        if self._went_on_at == (self.calls_done, self.call.stage):
            if self.call.stage != "name" or self._added_at == self.calls_done or not _adds(said):
                return False
            self._added_at = self.calls_done       # "And stamps." … "And a sick note."
        c = self.call
        if c.stage == "done":
            # No date asked for here: the surname lands on "Anything else?" and was read back as a request.
            return not c.scenario.needs_dob and not c.scenario.ask_detail and not c.requests \
                and bool(c.name) and (" " not in c.name or c.name.split()[-1].lower() in _NAME_LINKS) and _more_name(said)
        if self.floor.question_out(at):
            # The block outlasted the question. "Because my knee still hurts." is no name.
            if c.stage == "name":
                return _reason_goes_on(care.without_half(said))
            # "Daniel" … "Harper." is no date, and nothing was missed: the surname is the word
            # people who stammer block on most.
            return c.stage == "dob" and bool(c.name) and not (c.dob_raw or c.got_dm or c.misses or c.refused) \
                and (_more_name(said) or _more_reason(said))
        t = [w for w in tokens(collapse(said)) if w not in FILLERS]
        if not t:
            return False
        if self.call.stage == "name":
            # "And could it be delivered?" carries the request on. "Daniel Harper", said over
            # the question by someone who knew what was coming, is the name: never asked twice.
            # The same when the request is carried on and the name follows it in one breath.
            # "It's for the blue inhaler": the lead-in of a name, then no name.
            if t[0] in ("it's", "its", "that's") and len(t) > 1:
                t = t[1:]
            elif t[:2] in (["it", "is"], ["that", "is"]) and len(t) > 2:
                t = t[2:]
            # "my checkup on Thursday, please" is the reason going on too (our test call, 21.12: it
            # was taken as his name and the date of birth was asked for next).
            return (t[0] in _GOES_ON or t[0] in ("my", "the") or "?" in said) and not given_name(collapse(said)) and not _plain_name(said)
        if self.call.stage == "dob":
            return not _chunks(t)          # no part of a date in it: the rest of the name
        return False

    def _what_it_is(self, about: str, rest: str, now: float, at: float) -> List[dict]:
        """"Is this a robot?", "Is this recorded?": the plain answer in fixed words, then whatever else was said,
        or the question on the table once more. Nothing about the call moves."""
        line = AI_LINE if about == "ai" else NOT_RECORDED
        desk = self.stage in ("call", "disclose") and self._line[1] == "receptionist"
        out = self._say(line, now, "receptionist" if desk else "coach", ring=False, keep=False)
        then = now + len(line.split()) / WORDS_PER_SECOND
        if rest:
            return out + self._answer(rest, then, at)
        if self.stage == "support":
            return out + self._numbers(care.SUPPORT_AGAIN, care.SUPPORT_STAY_S, then)
        if self.stage == "urgent":
            return out + self._say(own.URGENT_AGAIN.format(number=own.emergency_number(self.caller)), then)
        if self.stage == "stepped_out":
            return out + self._say(care.KEYS, then)
        if self.stage == "menu":
            return out + self._say(MENU_PROMPT, then)
        return out + (self._say_again(then) or self._say(self._line[0], then, self._line[1], ring=False))

    def _say_again(self, now: float) -> Optional[List[dict]]:
        """"Sorry, what was that?": the question on the table once more, from whoever asked it.
        The receptionist's is said word for word as scripted: no model, so no wait and no new
        wording to miss a second time. Nothing about the call moves."""
        if self.stage == "real_call":
            return self._say(mem.REAL_ASK, now)
        if self.stage == "worry":
            return self._say(self._ask_worry_line(), now)
        if self.stage == "predict":
            return self._say(ASK_SURE, now)
        if self.stage == "happened":
            return self._say(self._ask_happened(), now)
        if self.stage == "said_it":
            return self._say(self._ask_said_it(), now)
        if self.stage == "debrief":
            return self._say(ASK_AFTER_SECOND if self.calls_done >= 2 else ASK_AFTER, now)
        if self.stage == "offer_level":        # the whole offer: consent needs to know what it is for
            return self._say(OFFER_BUSIER if self.offer == "busier" else OFFER_SAME, now)
        if self.stage == "call" and self._line[1] == "receptionist":
            return self._say(self._line[0], now, "receptionist", ring=False)
        if self.stage == "describe":
            return self._say(self._line[0], now)
        if self.stage == "disclose_offer":
            return self._offer_disclose(now)
        if self.stage == "disclose" and self._line[1] == "receptionist":
            return self._say(self._line[0], now, "receptionist", ring=False)
        return None                            # the menu answers with its own prompt

    # the worry before the call, and what came of it ----------
    def _worry_keys(self) -> str:
        return WORRY_KEYS.replace("hash", self._hash_key())

    def _ask_worry_line(self) -> str:
        return ASK_WORRY.replace("hash", self._hash_key())

    def _ask_worry(self, now: float) -> List[dict]:
        self.stage = "worry"
        self.floor.unfinished = looks_unfinished   # "I won't get my n… name out" is held through the block
        return self._say(self._ask_worry_line(), now)

    def _worry_turn(self, said: str, keyed: bool, now: float, at: float) -> List[dict]:
        """One, two, three, the worry in words, or skip. A key that names none of them, or a
        bare number, gets the keys once; the second time it is a skip."""
        w = _worry(said)
        if w is None and not keyed and not self.floor.question_out(at):
            return self._pick_up(now)          # "okay" over the question is not the answer
        if not keyed and _STALL.fullmatch(" ".join(t for t in tokens(collapse(said)) if t not in FILLERS)):
            return []                          # "Let me see.": thinking, not answering; the line waits
        if w is None and self._keys_said != (self.calls_done, self.stage):
            self._keys_said = (self.calls_done, self.stage)
            return self._say(self._worry_keys(), now, keep=False)
        if w in (None, "skip"):
            self.worry = self.prediction = None
            return self._predicted(now)
        self.worry, self.stage = w, "predict"
        self.floor.unfinished = _number_unfinished  # "About" [block] "seven"
        return self._say(ASK_SURE, now)

    def _predicted(self, now: float) -> List[dict]:
        if self.disclose_offer and not self._disclose:
            return self._offer_disclose(now)
        return self._put_through(now)

    def _real_turn(self, said: str, keyed: bool, now: float, at: float) -> List[dict]:
        """The answer to "Did you make the real call? One yes, two not yet." at the welcome-back.
        Nine still forgets; a call named from the menu goes straight to it."""
        if keyed:
            d = said[len("[key] "):]
            if d in ("1", "2") and at >= self._real_asked:
                return self._real_answer("yes" if d == "1" else "not_yet", now)
            if d == "9":
                return self._real_forget(now)
            self.stage = "menu"                    # three, four, or a one or two before the question: the menu they know
            return self._turn(said, now, at)
        words = tokens(collapse(said))
        if "forget" in words:
            return self._real_forget(now)
        if _BYE.search(" ".join(words)) or care.signal(said) == "stop":
            return self._finish(now, early=True)
        if _real(said) is None and _menu_choice(said):      # "Yes, I rang the doctor." is the answer, not a choice
            self.stage = "menu"
            return self._turn(said, now, at)
        r = _real(said)
        if (r is None or _backchannel(said)) and not self.floor.question_out(at):
            return self._pick_up(now)
        return self._real_answer(r, now)

    def _real_answer(self, r: Optional[str], now: float) -> List[dict]:
        """Yes, not yet, or no answer: then the rest of the intro and the menu, which waits as it does for everyone. A yes adds one to
        the count in the record the caller asked for (memory.made_real_call); nothing else is kept."""
        self.real_call, self.stage = r, "menu"
        self.floor.unfinished = _menu_unfinished
        count = None
        if r == "yes" and self.memory and self.recalled:
            count = self.memory.made_real_call(self.caller, self.today)
            if count:
                self.recalled = dict(self.recalled, reals=count, told=True)     # the record kept at the end carries the count on
        lead = {"yes": mem.real_yes(count), "not_yet": mem.REAL_NOT_YET}.get(r, "")
        return self._say(f"{lead} {mem.after_answer(INTRO)}".strip(), now)

    def _real_forget(self, now: float) -> List[dict]:
        self.stage = "menu"
        return self._say(f"{self._forget()} {mem.after_answer(INTRO)}", now)

    def _forget(self) -> str:
        """Forgets the caller, and says so only when it is true; if not, 9 still works at the menu."""
        if self.memory and not self.memory.forget(self.caller):
            return mem.NOT_FORGOTTEN
        self.recalled = None
        return mem.FORGOTTEN

    def _fear(self) -> str:
        """The worry, said back in the line's own words: never the caller's."""
        clause, n = WORRIED.get(self.worry), self.prediction
        if n is not None:
            return f"You were {n} out of ten sure {clause}." if clause else f"You were {n} out of ten sure of what you feared."
        return f"You were worried {clause}." if clause else "You had a worry before the call."

    def _ask_happened(self) -> str:
        if self.calls_done >= 2:
            clause = WORRIED.get(self.worry)
            return (f"You were worried {clause}. {ASK_HAPPENED_AGAIN}" if clause
                    else "Did what you feared happen this time? Yes, no, or partly.")
        return f"{self._fear()} {ASK_HAPPENED}"

    def _answer_unfinished(self, t: str) -> bool:
        """At "Did that happen?" and "Did you say what you rang for?": an answer is never held as a
        block, though "I couldn't say my name." ends like a cut-off sentence."""
        answer = _said_it(t) if self.stage == "said_it" else _happened(t, self.worry)
        return looks_unfinished(t) and answer is None and _felt(t) is None

    def _offer_held(self, t: str) -> bool:
        """"I don't" [block] "want to": with its first half it is a whole answer, not a block.
        "I don't want" and "I don't want to be here" are the other way round."""
        if _DONT_WANT_CUT.search(" ".join(tokens(collapse(t)))):
            return True
        if self._before and self.stage in _TWO_WAYS and _no(f"{self._before[1].rstrip(' .,!?')} {t}"):
            return False
        return _offer_unfinished(t)

    def _ask_said_it(self) -> str:
        return ASK_SAID_IT_NO if self.happeneds and self.happeneds[-1] == "no" else ASK_SAID_IT

    def _after_words(self, said: str, keyed: bool, at: float, answer: Optional[str]) -> Optional[str]:
        """What the debrief questions share: "" to wait (a thank-you or a backchannel over the
        summary), "bye", "keys" (said the short keys line), or None: take `answer` as it is."""
        words = set(tokens(collapse(said)))
        if words and words <= _THANKS:
            return ""                  # "Thank you." over the goodbye is not an answer
        if words & {"bye", "goodbye"} and answer is None:
            return "bye"
        if not keyed and (answer is None or _backchannel(said)) and not self.floor.question_out(at):
            return "pick_up"           # "okay" under the summary is not the answer
        if answer is None and self._keys_said != (self.calls_done, self.stage):
            self._keys_said = (self.calls_done, self.stage)
            return "keys"
        return None

    def _happened_turn(self, said: str, keyed: bool, now: float, at: float) -> List[dict]:
        h, hard = _happened(said, self.worry), _felt(said) in ("hard", "worse")
        step = None if (hard and not keyed) else self._after_words(said, keyed, at, h)
        if step is not None:
            return self._after_step(step, HAPPENED_KEYS, now)
        self.said_hard = hard                  # "Yes, and it was awful"; "It was too much" is heard, not re-asked
        self.happeneds.append(h)
        if self.calls_done >= 2 or hard:       # after "awful", whether they said it changes nothing: not asked
            return self._settled(None, now)
        self.stage = "said_it"
        return self._say(self._ask_said_it(), now)

    def _said_it_turn(self, said: str, keyed: bool, now: float, at: float) -> List[dict]:
        r = _said_it(said)
        hard = _felt(said) in ("hard", "worse")
        step = None if (hard and not keyed) else self._after_words(said, keyed, at, r)
        if step is not None:
            return self._after_step(step, SAID_IT_KEYS, now)
        self.said_hard = self.said_hard or _felt(said) in ("hard", "worse")
        self.said_its.append(r)
        return self._settled(r, now)

    def _after_step(self, step: str, keys: str, now: float) -> List[dict]:
        if step == "bye":
            return self._finish(now, lead="Okay.")
        if step == "pick_up":
            return self._pick_up(now)
        if step == "keys":
            return self._say(keys, now, keep=False)
        return []

    def _settled(self, said_it: Optional[str], now: float) -> List[dict]:
        """The two answers, put into the felt the rest of the call already runs on: _step_up_fits
        (busier or the same call again), _reflect, _finish's `hard` (the gentler goodbye, and no
        bridge to the real call), _may_remember (any felt can be kept).

          did not say what they rang for, or "awful", "too much"  -> hard   same call again, no bridge
          the worry did not happen                                -> better busier may be offered, bridge
          it partly happened, or happened and they said it anyway -> same   same call again, bridge
          no clear answer to "did that happen?"                   -> okay   as "it went okay"

        The second call asks only "did that happen this time?": its said_it is None."""
        h = self.happeneds[-1]
        if self.said_hard or said_it == "no":
            felt = "hard"
        else:
            felt = {"no": "better", "partly": "same", "yes": "same"}.get(h, "okay")
        self.afters.append(None)
        self.felts.append(felt)
        return self._rated(now)

    def _rated(self, now: float) -> List[dict]:
        """After the debrief's answers: the reflection, then one more go or the goodbye."""
        if self.calls_done >= 2:
            return self._finish(now, lead=self._reflect())
        # One more go only with consent, one step at a time, never rude
        self.stage = "offer_level"
        self.offer = "busier" if self._step_up_fits() else "same"
        self.floor.unfinished = self._offer_held  # quick patience: a cut "y-" must not read as "no"
        return self._say(self._reflect() + " " + (OFFER_BUSIER if self.offer == "busier" else OFFER_SAME), now)

    # saying it first ----------------------------------------
    def _new_call(self, scenario: Scenario, **kw) -> Call:
        self._calls.append(Call(scenario, **kw))
        return self._calls[-1]

    def _put_through(self, now: float) -> List[dict]:
        """The ring and the receptionist's first words; with the offer taken, she then waits
        for the caller to say it."""
        taken = self._disclose == "taken"
        if self.scenario_key == "own":
            return self._ring_own(now)
        self.stage = "disclose" if taken else "call"
        self.floor.unfinished = self._reason_unfinished   # blocks matter from here on
        self.call = self._new_call(scenario_for(self.scenario_key, self.us), today=self.today, us=self.us, keypad_ask=not self.keypad_plan)
        out = self._keypad_first(now)
        if out:
            now += len(KEYPAD_PLAN.split()) / WORDS_PER_SECOND
        if taken:
            out += self._say(DISCLOSE_TAKE, now)
            now += len(DISCLOSE_TAKE.split()) / WORDS_PER_SECOND
        return out + self._say(self.call.opening(), now, "receptionist")

    # key 0: hear it wait ------------------------------------------------
    def _just_wait(self, now: float) -> List[dict]:
        self.just_wait, self.scenario_key = True, "just_wait"
        self._word_at, self._words, self._closed, self._longest = None, "", 0.0, (0.0, 0.0)
        self.stage = "call"
        self.call = self._new_call(scenario_for("pharmacy", self.us), today=self.today, us=self.us, keypad_ask=False, stage="dob")
        self.floor.collecting_digits = True
        self.floor.unfinished = self._call_unfinished()
        out = self._say(JUST_WAIT, now)
        return out + self._say(JUST_WAIT_ASK, now + len(JUST_WAIT.split()) / WORDS_PER_SECOND, "receptionist")

    def _time_words(self, words: str, last: bool, now: float) -> None:
        """The stops inside the date, from the moments its words came. The closed turn may be the
        same words written another way ("the 3rd" for "the third"): nobody spoke again."""
        words = " ".join(tokens(words))
        if words and words != self._words and not (last and self._words):
            if self._word_at is not None and now - self._word_at > self._longest[0]:
                self._longest = (now - self._word_at, self._closed)
            self._word_at, self._words, self._closed = now, words, 0.0
        if last and self._word_at is not None and not self._closed:
            self._closed = now - self._word_at
            self._words = ""           # the next turn may begin with the same word

    def _waited(self, now: float) -> List[dict]:
        """What just happened, in the coach's voice: this call's own seconds, or no figure at all."""
        stop, closed = self._longest
        if stop < 2.0:
            line = "You said it in one go. Stop in the middle next time, and hear what happens."
        elif closed:
            line = (f"You stopped for {round(stop)} seconds. After {max(1, round(closed))}, Twilio's Relay said your turn was over. "
                    "This line knew half a date when it heard one, and waited.")
        else:
            line = f"You stopped for {round(stop)} seconds, and nobody cut in. Try a longer one."
        self.stage, self.call = "menu", None
        self.floor.collecting_digits, self.floor.unfinished = False, _only_empty
        return self._say(f"{line} {JUST_WAIT_NEXT}", now)

    def _keypad_due(self) -> bool:
        return self.keypad_plan and not self._keypad_told and not self.recalled

    def _keypad_first(self, now: float) -> List[dict]:
        """KEYPAD_PLAN before the first built-in call rings, when it is due."""
        if not self._keypad_due():
            return []
        self._keypad_told = True
        return self._say(KEYPAD_PLAN.replace("hash", self._hash_key()), now)

    def _offer_disclose(self, now: float) -> List[dict]:
        self.stage, self._disclose = "disclose_offer", "offered"
        self.floor.unfinished = self._offer_held   # quick patience: a cut "y-" must not read as "no"
        out = self._say(DISCLOSE_OFFER.format(line=DISCLOSE_LINE[self.us]), now)
        self._arm_disclose(now)
        return out

    def _arm_disclose(self, now: float) -> None:
        self._disclose_hold = self.floor.hold_until
        self._disclose_until = self.floor.agent_speaking_until + DISCLOSE_WAIT_S

    def _disclose_due(self, now: float) -> bool:
        """Silence after the offer is a no. Not while words are coming, not while the offer
        waits to be said again after a sound cut it, and not after "hold on": then the caller
        says or presses what they want."""
        f = self.floor
        return (now >= self._disclose_until and f.hold_until == self._disclose_hold and f.cut_at is None
                and not (f.partial or f.buffer or f.pending))

    def _disclose_answer(self, said: str, keyed: bool, now: float, at: float) -> List[dict]:
        """One, yes, or the words themselves: take it. Anything else puts the call through.
        Only "bye" ends here; "no" is a no to the offer, not to the practice."""
        if keyed:
            self._disclose = "taken" if said == "[key] 1" else "skipped"
            return self._put_through(now)
        if _BYE.search(" ".join(tokens(collapse(said)))):
            return self._finish(now, early=True)
        if _no(said):
            self._disclose = "skipped"
            return self._put_through(now)
        told = bool(_DISCLOSES.search(collapse(said)))
        if not told and not self.floor.question_out(at, strict=True):
            return self._pick_up(now)      # "okay" under the offer is not a yes to it
        self._disclose = "taken" if told or _yes(said) else "skipped"
        return self._put_through(now)

    def _disclosed(self, said: str, now: float) -> List[dict]:
        """The caller's first words to the receptionist after taking the offer. Whatever they
        managed to say is their disclosure, and she answers it: no judging how it came out.
        Only a turn that is plainly the request, with nothing about speech in it, goes straight
        to the call. A request said in the same breath is answered after the acknowledgement,
        and a name said with it is kept: nobody is asked for what they have just got out."""
        t = collapse(said)
        told = given_name(t)
        if told:
            self.call.name = told
        self.stage = "call"
        if not _DISCLOSES.search(t) and _REQUEST.search(t):
            return self._call_turn(said, now)
        rest = _after_disclosure(said)
        if not rest:
            return self._say(DISCLOSE_ACK, now, "receptionist", keep=False)
        out = self._say(DISCLOSE_ACK_SHORT, now, "receptionist", keep=False)
        return out + self._call_turn(rest, now + len(DISCLOSE_ACK_SHORT.split()) / WORDS_PER_SECOND)

    # your own call (tyt/own.py) ----------------------------------------
    def _describe(self, said: str, now: float) -> List[dict]:
        """The caller has said who they need to ring. Words about an emergency get where help is
        and a choice, before anything goes to the model; words that name no call are asked for
        once more, then the front desk stands in. The words go to the server once (`_fill`, never
        logged) and are not kept here past the call."""
        if own.urgent(said):
            return self._urgent(said, now)
        return self._own_go(said, now)

    def _urgent(self, said: str, now: float) -> List[dict]:
        self._back = self.stage
        self.stage, self.ended, self._urgent_said = "urgent", "urgent", said
        self._clear_floor()
        line = URGENT.format(number=own.emergency_number(self.caller))
        self._urgent_until = now + len(line.split()) / 2.4 + URGENT_WAIT_S
        self.floor.hold(now, 120.0)
        return self._say(line, now, keep=False)

    def _own_go(self, said: str, now: float) -> List[dict]:
        fill = own.usable(said)
        if not fill and not self._own_reasked:
            self._own_reasked = True
            return self._say(OWN_AGAIN, now)
        self._own_nearest = own.nearest(said, self.us) if fill else own.GENERAL
        out = self._ask_worry(now)
        if fill:
            out[-1]["_fill"] = said                # the server asks Claude for the scenario now
        return out

    def _ring_own(self, now: float) -> List[dict]:
        """"Ringing them now", the receptionist's voice and the ring. Her first words wait for
        the scenario: the server calls `own_ready` once it has it, or once OWN_WAIT_S past the
        ring has gone by (`_own_wait`: the second to stop waiting at). The say-it-first offer
        comes before this, so the model has those seconds too."""
        self.stage = "ringing"
        line = DISCLOSE_RINGING if self._disclose == "taken" else RINGING
        if self._keypad_due():
            self._keypad_told = True
            line = KEYPAD_PLAN.replace("hash", self._hash_key()) + " " + line
        out = self._say(line, now)
        at = now + len(line.split()) / WORDS_PER_SECOND
        more, rang = self._hand_to("receptionist", True)
        self._ring_end = at + (RING_S if rang else 0.0)
        out += more
        out[-1]["_own_wait"] = self._ring_end + OWN_WAIT_S
        return out

    def own_ready(self, scenario: Optional[Scenario], now: float) -> List[dict]:
        """The scenario for the caller's own call, or None: the model was late, failed or was
        refused, and the built-in call nearest the caller's words is played instead."""
        if self.stage != "ringing":
            self._late = scenario                  # star, a crisis or the time limit came first
            return []
        self.own_fallback = scenario is None
        self.own = scenario or self._own_nearest or own.GENERAL
        self.stage = "disclose" if self._disclose == "taken" else "call"
        self.floor.unfinished = self._reason_unfinished
        self.call = self._new_call(self.own, today=self.today, us=self.us, keypad_ask=not self.keypad_plan)
        return self._guarded(self._say(self.call.opening(), max(now, self._ring_end), "receptionist"))

    def _scenario(self) -> Scenario:
        return self.own if self.scenario_key == "own" and self.own else scenario_for(self.scenario_key, self.us)

    def _request_goes_on(self, said: str, at: float) -> bool:
        """After "You asked: …": is this the end of that request, and not another one?"""
        c = self.call
        t = tokens(collapse(said))
        if c.stage != "done" or not c.requests or not c.request_said or said.startswith("[") or not t or _is_done(" ".join(t)) or set(t) <= _COURTESY \
                or len(tokens(c.request_said)) + len(t) > REQUEST_WORDS:
            return False
        was = tokens(collapse(c.request_said))[-1]
        new = t[1:] if t[0] in ("and", "or", "also", "but") and len(t) > 1 else t
        if _clause_waits(tokens(collapse(c.request_said)), new):
            return True                # "Can you check if the clinic" … "is open"
        if new[0] in _NEW_QUESTION:
            return False
        if was in _CUT_REQUEST or was in OBJECT_VERBS:
            return True                # "Can they ring me before" … "they come"
        if _and_does(t):
            return True                # "Can I come in" … "and see the nurse"
        if new[0] in _NEW_REQUEST or t[0] in ("and", "also"):
            return False               # "And can they ring first?"
        # "Will the doctor see" … "my son", "copy of my test" … "results". After a question the
        # recogniser closed with "?", words that carry nothing on are the next one: "Window locks."
        return t[0] in _REQUEST_ON or not c.request_asked or not self.floor.question_out(at)

    def _call_turn(self, said: str, now: float, ring: bool = True, more: bool = False) -> List[dict]:
        if self.just_wait and self.call.stage == "dob" and (self.call.asks_back(said) in ("why", "no", "whose") or _ANY_DATE.search(collapse(said))):
            return self._say(JUST_WAIT_ANY, now, "receptionist", ring=False)      # key 0 is a try, not a pharmacy
        answering = self.call.stage == "detail"     # the open question: its answer is never said back
        self.call.quiet = self._numbers_given
        reply = self.call.add_to_request(said) if more else self.call.hear(care.without_half(said) if self.call.stage == "name" else said)
        if self.just_wait and self.call.stage not in ("dob", "confirm_dob"):
            return self._waited(now)
        self.floor.collecting_digits = self.call.stage == "dob"
        if not self.floor.collecting_digits:
            self.floor.keypad_digits.clear()       # a date said aloud after a key or two: the keys are done with
        self.floor.unfinished = self._call_unfinished()
        out = self._say(reply, now, "receptionist", ring=ring)
        if self.just_wait:
            return out                 # one question, one date: nothing here for a model to word
        keep = said_date(reply)
        out[-1]["_voice"] = {"line": reply, "must_keep": keep if keep else
                             ("keypad" if self.call.stage == "dob" and "keypad" in reply else "press zero" if "press zero" in reply else None),
                             "caller": self.call.request_said if more else said, "place": self.call.scenario.place,
                             "manner": self.manner, "no_echo": answering or self._numbers_given or care.mentions_harm(said) or bool(self.call.requests) and care.mentions_harm(self.call.request_said)}
        if self.call.stage == "over":
            self._closed_at = now
            return out + self._debrief(now + len(reply.split()) / 2.4)
        return out

    def _step_up_fits(self) -> bool:
        """A busier receptionist only after a call that went no worse than feared: the worry did
        not happen (better), or with the worry skipped, a low rating or "it went okay"."""
        after, felt = self.afters[-1], self.felts[-1]
        if felt in ("worse", "hard") or self.said_hard or self.dark:
            return False
        if after is not None:
            return after <= 3
        return felt in ("better", "okay")

    def _reflect(self) -> str:
        """What the answers mean for the real call. About the call and the task, never about how
        the caller spoke, and never in the caller's own words."""
        if self.worry:
            return self._reflect_worry()
        after = self.afters[-1]        # the worry was skipped: no guess to set the rating against
        if after is None:              # words, not a number; after a hard one, as the worry path says it (21.12)
            felt = self.felts[-1]
            if felt in ("hard", "worse") or self.said_hard:
                return "Thanks for telling me. One hard practice is not a forecast for the real call."
            return "Thanks for telling me."
        return f"You say {after} out of ten. Before the real call, try naming what worries you most, then see if it happens."

    def _reflect_worry(self) -> str:
        h, felt, task = self.happeneds[-1], self.felts[-1], self.call.task
        if felt == "hard":
            return f"{_SO.get(h, 'Thanks for telling me.')} One hard practice is not a forecast for the real call."
        if h is None:
            return "Thanks for telling me." if self.calls_done >= 2 else f"Thanks for telling me. And {task}."
        if self.calls_done >= 2:
            first = self.happeneds[0] if len(self.happeneds) >= 2 else None
            head = f"The first time {_WAS[first]}. This time {_WAS[h]}." if first and first != h else f"This time {_WAS[h]}."
            return head + (" That's worth remembering before the real call." if h == "no"
                           else " You still got it done. That's the part to take into the real call.")
        if h == "no":
            return f"So it didn't happen, and {task}. That's worth remembering before the real call."
        return f"{_SO[h][:-1]}, and {task} all the same. That's the part to take into the real call."

    def _held_nudge(self, whole: str):
        if self.floor.buffer and (self._half(joined(self.floor.buffer)) or self._half(self.floor.buffer[-1])):
            return care.HALF_S
        y = self._open_year(whole)
        if y:                          # "nineteen… nineteen" is one block, and it has had its early "I'm still here"
            asked = self.call.year_asked or y < 1920 and self.call.quick_nudged
            return DATE_HOLD_NUDGE_S if self.floor.said_again or not asked else None
        if self.stage == "call" and self.call is not None and self.call.stage in ("dob", "confirm_dob") \
                and not self.call.quick_nudged and date_started(self._as_date(whole), self.today, self.us):
            return DATE_HOLD_NUDGE_S
        return None

    def _date_unfinished(self, t: str) -> bool:
        if self.call.stage == "dob" and _says_stammer(t):       # "I stammer, it's the third of March, nineteen" is half a date
            t = _date_beside(t) or t
        return looks_unfinished(t) or date_started(t, self.today, self.us) or bool(self._open_year(t))

    def _reason_unfinished(self, t: str) -> bool:
        return looks_unfinished(t) or bool(self._open_year(t))

    def _readback_unfinished(self, t: str) -> bool:
        """"No, nineteen" [block] "eighty six": the correction has only begun."""
        d = self._as_date(t)
        return _readback_unfinished(t) or d != t and date_started(d, self.today, self.us) or bool(self._open_year(t))

    # the year that may have only begun ----------------------------------
    def _as_date(self, t: str) -> str:
        """The words as the date they are part of: a year said alone, after the day and the month were heard
        or read back, with those in front of it. "" where no date of birth is being given."""
        c = self.call
        if self.stage != "call" or c is None or not t:
            return ""
        if c.stage in ("reason", "name"):              # "my name is Sam Lee, born the third of March…"
            return t if c.scenario.needs_dob and (c.stage == "name" or given_name(collapse(t)) or _BIRTH.search(collapse(t))) else ""
        if c.stage not in ("dob", "confirm_dob"):
            return ""
        dm = c.got_dm or c.refused and (c.refused.month, c.refused.day)
        year = t
        if c.stage == "confirm_dob":
            shown, year = c.dob_options[0].value, _after_no(collapse(t))
            dm = (shown.month, shown.day)
        toks = tokens(collapse(year))
        ch = _chunks(toks)
        if dm and ch and _date_words_only(toks) and not any(x.ordinal or isinstance(x.value, tuple) for x in ch):
            return f"{date(2000, *dm).strftime('%B')} {dm[1]}{_ordinal_suffix(dm[1])} {year}"
        return t

    def _open_year(self, t: str) -> Optional[int]:
        """The year `t` ends on, if it may go on ("nineteen eighty" … "five"). Not the one being read back."""
        d = self._as_date(t)
        y = year_open(d, self.today, self.us) if d else None
        return None if y and self.call.stage == "confirm_dob" and y == self.call.dob_options[0].value.year else y

    def _afresh(self, held: str, said: str) -> tuple:
        """"Nineteen eighty." "Is that the whole year?" "The eleventh of May 1985.": the date said whole takes the
        place of the half. Read together they are no date, and until 01.01.2027 the line held them for good,
        whatever the caller said next (found by random callers, attack_2027-01-01).
        -> (the words to take instead, whether they also answer the question about the year)."""
        c, y = self.call, self._open_year(held) if self.stage == "call" and self.call is not None else None
        plain = " ".join(tokens(said))
        if not y and self.stage == "call" and c is not None and c.stage == "confirm_dob" and (plain in _YES_ALL or plain in ("no", "nope")):
            # "That's the 1st of May, 1991?" "Nineteen…" [block] "Yes.": the half is dropped and the yes is the answer.
            # After "No, nineteen…" a yes may be about anything: said twice, it is the answer too.
            twice = len(self.floor.buffer) > 1 and " ".join(tokens(self.floor.buffer[-1])) == plain
            if twice or not _no(held):
                return said, False
        both = parse_date(f"{held} {said}", self.today, self.us) if y else []
        if not y or c.stage not in ("dob", "confirm_dob") or both and both[0].value.year != y:
            return "", False               # the rest of it
        new = _after_no(collapse(said))
        whole = parse_date(new, self.today, self.us)
        if whole:                          # asked about 1980 and told "the eleventh of May 1980": that was the whole year
            return said, self.floor.all_asked and whole[0].value.year == y
        year = year_only(new, self.today)
        if not year or year == y or len(_chunks(tokens(new))) < 2 and not re.search(r"\d{4}", new):
            return "", False
        dm = day_and_month(held, self.us) if c.stage == "dob" else None
        return f"{date(2000, *dm).strftime('%B')} {dm[1]}{_ordinal_suffix(dm[1])} {new}" if dm else said, False

    def _ask_whole(self, whole: str) -> Optional[str]:
        return YEAR_ASK if self._open_year(whole) and not self.call.year_asked else None

    def _closes(self, said: str) -> Optional[str]:
        """What words said into a held turn are about it (Floor.closes). Of a year that may be whole: anything
        with a new number in it is the rest of it; "yes", "that's the year" and "just 1980" say that it is all."""
        y = self._open_year(joined(self.floor.buffer))
        kind = _closes(said)
        if not y or kind in ("all", "there"):
            return kind
        if self.floor.all_asked and ("?" in said or _asks_again(said) or self.call.asks_back(said)):
            return kind                    # a question of their own: it is answered
        said = _NO_NUMBER.sub("wait", said.lower())
        t = tokens(collapse(said))
        words, asked = " ".join(t), self.floor.all_asked
        now = parse_date(f"{self._as_date(joined(self.floor.buffer))} {said}", self.today, self.us)
        if _chunks(t) and now and now[0].value.year != y:
            return None                    # the rest of it
        if _chunks(t) and not now and (year_only(f"{joined(self.floor.buffer)} {said}", self.today) or y) != y:
            return None                    # "nineteen eighty" … "five", with no day and month yet
        more = bool(set(t) & _YEAR_MORE) and not _NO_MORE.search(words)
        spelled = "".join(str(UNITS[w]) if w in UNITS else w for w in t if w in UNITS or w.isdigit())
        if len(spelled) == 4 and spelled[:2] in ("19", "20") and all(len(w) == 1 or UNITS.get(w, 10) < 10 for w in t if w in UNITS or w.isdigit()):
            return None if int(spelled) != y else "all" if asked else "sound"       # "one nine eight four", "one nine eight zero"
        small = set(t) <= _YEAR_WHOLE | {"the", "a", "year", "that", "was", "my", "born", "in", "of", "thanks", "thank", "you", "please"} or bool(_chunks(t))
        sure = bool(set(t) & (_YEAR_WHOLE - ({"it", "is", "that's", "only", "just"} if not small else set()) if asked else {"just", "only", "exactly"})) and not (t[0] in ("no", "nope") and _chunks(t) and not set(t) & {"just", "only"})
        if not more and (sure or _NO_MORE.search(words)):
            return "all"
        if not asked and kind is None and not _chunks(t) and not set(t) & (_YEAR_MORE | {"no", "nope", "sorry", "so", "well"}):
            return None                    # not about the year at all
        if asked and self.floor.said_again and y == year_only(_after_no(collapse(said)), self.today):
            return "all"                   # asked, they said the same year, and now once more: it is the year
        return "no" if more and asked else "sound"           # neither a yes nor a number: they may be on their way to one

    def _call_unfinished(self):
        """While the date of birth is open, a date that has begun is a held turn too; after
        the read-back, "It is." answers it."""
        if self.call.stage == "name":
            return self._name_unfinished
        if self.call.stage == "confirm_dob":
            return self._readback_unfinished
        whole = self._date_unfinished if self.call.stage == "dob" else _request_unfinished if self.call.stage == "done" else self._reason_unfinished
        return lambda t: meant.question_begun(t) or whole(t) and not self._letters_on(t) and not self.call.asks_back(t) and not self._surname_late(t)

    def _surname_late(self, t: str) -> bool:
        """"Daniel." … "Ng.", said after the next question."""
        c = self.call
        return c.stage in ("dob", "done") and bool(c.name) and " " not in c.name and not c.dob_raw and not c.requests and vowelless_name(tokens(collapse(t))[-1:][0] if tokens(collapse(t)) else "")

    def _name_unfinished(self, t: str) -> bool:
        if meant.question_begun(t):
            return True
        last = tokens(t)[-1:]
        cut = looks_unfinished(as_letters(t)) or bool(last) and is_fragment(last[0]) and not spelled_span(tokens(as_letters(t)))      # "Yes, it's L" too
        return cut and not letters_only(t) and not self.call.asks_back(t) and not _whole_name(t) or bool(self._open_year(t))

    def _cut_name(self, held: str) -> bool:
        """"My name is Daniel S": a name and a sound. It is held for the rest of the surname, and it may be all of it,
        so "That's it" ends the wait here too."""
        t = tokens(_LEAD_IN.sub("", held.lower()))
        return self.stage == "call" and self.call is not None and self.call.stage == "name" and len(t) > 1 and is_fragment(t[-1]) and not all(map(is_fragment, t))

    def _letters_on(self, said: str) -> bool:
        """The last letters of a name being spelled, said after a block that outlasted the next question."""
        c = self.call
        t = tokens(as_letters(said))
        if not (self.stage == "call" and c and c.name and c.stage in ("dob", "detail", "done") and t and letters_at_end(t) == 0) \
                or c.dob_raw or c.got_dm or c.dob or c.misses or c.requests:
            return False
        was = c.name_said.split()
        return letters_at_end(was) < len(was) or says_again(was + t, len(was), len(was) + len(t)) > 0 \
            or len(t) > 2 and spelling_cut(was + t)          # "Daniel Harper" … "H A R P E R"

    def _level_up(self, now: float) -> List[dict]:
        self.level, self.manner = 2, "busy"
        self.stage = "call"
        self.floor.unfinished = self._reason_unfinished
        self.floor.collecting_digits = False
        self.call = self._new_call(self._scenario(), today=self.today, level=2, us=self.us, keypad_ask=not self.keypad_plan)
        out = self._say(LEVEL_UP, now)
        out += self._say(self.call.opening(), now + len(LEVEL_UP.split()) / 2.4, "receptionist")
        return out

    def _again(self, now: float) -> List[dict]:
        """The same call once more, same receptionist: after a call that went worse than feared."""
        self.stage = "call"
        self.floor.unfinished = self._reason_unfinished
        self.floor.collecting_digits = False
        self.call = self._new_call(self._scenario(), today=self.today, us=self.us, keypad_ask=not self.keypad_plan)
        out = self._say(SAME_AGAIN, now)
        out += self._say(self.call.opening(), now + len(SAME_AGAIN.split()) / 2.4, "receptionist")
        return out

    def _debrief(self, now: float) -> List[dict]:
        self.stage = "debrief"
        self.floor.collecting_digits = False
        self.calls_done += 1
        self.levels_done = max(self.levels_done, self.level)
        task = self.call.task
        task = task[0].upper() + task[1:]
        if self.worry:
            self.stage = "happened"
            self.floor.unfinished = self._answer_unfinished
        else:
            self.floor.unfinished = _felt_unfinished
        if self.calls_done >= 2:
            ask = self._ask_happened() if self.worry else ASK_AFTER_SECOND
            return self._say(f"That's the end of the second call. {task} again. {ask}", now)
        msg = f"That's the end of the practice call. {task}."       # the task as a fact, no verdict on it
        return self._say(f"{msg} {self._ask_happened() if self.worry else ASK_AFTER}", now)

    def _finish(self, now: float, early: bool = False, lead: str = "") -> List[dict]:
        """Say goodbye. Once a practice call has been carried to its end, every way out,
        star included, keeps the pointer to the real call (it used to be lost on star)."""
        if self.stage == "remember":
            self._bridge_ok = False            # star over "Want me to remember…?" is a stop
            return self._remembered(False, now)
        hard = self.dark or (bool(self.felts) and self.felts[-1] in ("worse", "hard")) or self.stage == "stepped_out"
        self._bridge_ok = (not early and not hard and self.calls_done >= 1
                           and self.stage not in ("support", "urgent", "stepped_out"))
        self.ended = self.ended or ("stopped" if self.stage == "stepped_out" else "star" if early else "done")
        if self.stage in ("support", "urgent"):
            bye = care.SUPPORT_STAR
        elif early and not self.calls_done:
            bye = BYE_FIRST_CALL_UNFINISHED
        elif early:
            bye = BYE_STAR_HARD if hard else BYE_STAR_MID_SECOND if self.stage == "call" else BYE_STAR
        else:
            named = "real call" in lead
            bye = f"{lead} {(BYE_HARD_AFTER if named else BYE_HARD) if hard else (BYE_AFTER if named else BYE)}".strip()
        if self._may_remember():
            return self._ask_remember(bye, now)
        return self._close(bye, now)

    # remembering the caller, only if they ask (tyt/memory.py) ---------------
    def _may_remember(self) -> bool:
        """Offer once, after a call the caller has rated, when the line can remember anyone at all."""
        return (self.memory is not None and self.memory.key(self.caller) is not None and bool(self.felts)
                and (self.afters[-1] is not None or self.felts[-1] is not None)
                and self.stage not in ("support", "stepped_out", "remember", "over"))

    def _ask_remember(self, bye: str, now: float) -> List[dict]:
        lead = bye[:-len(" Bye for now.")] if bye.endswith(" Bye for now.") else bye
        line = f"{lead} {mem.OFFER}"
        self.stage = "remember"
        self.floor.unfinished = self._offer_held
        wait = len(line.split()) / 2.4 + REMEMBER_WAIT_S
        self._remember_until = now + wait
        self.floor.hold(now, wait + 60.0)          # no "I'm still here" on top of a goodbye
        return self._say(line, now)

    def _remembered(self, keep: bool, now: float) -> List[dict]:
        kept = None
        if keep and self.memory:
            before = self.recalled["practices"] if self.recalled else 0
            kept = self.memory.keep(self.caller, self.today, self.scenario_key, None if self.worry else self.prediction,
                                    self.afters[-1], self.felts[-1], before + max(1, self.calls_done),
                                    worry=self.worry, sure=self.prediction if self.worry else None,
                                    happened=self.happeneds[-1] if self.worry and self.happeneds else None,
                                    reals=self.recalled.get("reals", 0) if self.recalled else 0)
        return self._close(mem.KEPT if kept else mem.NOT_SAVED if keep and self.memory else mem.NOT_KEPT, now)

    # the bridge to the real call (tyt/bridge.py) -------------------------------
    def _close(self, bye: str, now: float) -> List[dict]:
        """The last line of the call; after a call that did not go hard, it offers the bridge."""
        if not (self._bridge_ok and bridge.offerable(self.caller)):
            return self._bridge_end(bye, now)
        lead = bye[:-len(" Bye for now.")] if bye.endswith(" Bye for now.") else ""
        self.stage, self.bridge = "bridge_offer", "offered"
        self._bridge_from = now + len(lead.split()) / WORDS_PER_SECOND
        self.floor.unfinished = self._offer_held
        return self._bridge_say(f"{lead} {BRIDGE_OFFER}".strip(), BRIDGE_WAIT_S, now)

    def _hash_key(self) -> str:
        return "pound" if self.us else "hash"

    def _bridge_say(self, line: str, wait: float, now: float) -> List[dict]:
        self._bridge_until = now + len(line.split()) / WORDS_PER_SECOND + wait
        self.floor.hold(now, self._bridge_until - now + 60.0)   # no "I'm still here" over this
        return self._say(line, now, keep=False)

    def _bridge_key(self, digit: str, now: float) -> List[dict]:
        if digit == "*":
            return self._bridge_end(mem.NOT_KEPT, now)
        if self.stage == "bridge_offer":
            if now < self._bridge_from:
                return []
            return self._bridge_start(now) if digit == "9" else \
                self._bridge_say("Press nine to be connected, or just hang up.", BRIDGE_WAIT_S, now)
        if self._checking:
            if digit == "1":
                self.bridge = "connected"
                return self._bridge_end(BRIDGE_GO, now, typed=self._typed)
            if digit == "2":
                self._typed, self._checking = "", False
                return self._bridge_say(BRIDGE_ASK.format(key=self._hash_key()), BRIDGE_DIGIT_S, now)
            return self._bridge_check(now)
        if digit == "#":
            return self._bridge_dial(now)
        if digit.isdigit() and len(self._typed) < BRIDGE_MAX_DIGITS:
            self._typed += digit
        self._bridge_until = max(self._bridge_until, now + BRIDGE_DIGIT_S)
        return []

    def _bridge_start(self, now: float) -> List[dict]:
        self.stage, self.bridge, self._typed = "bridge_number", "typing", ""
        return self._bridge_say(BRIDGE_ASK.format(key=self._hash_key()), BRIDGE_DIGIT_S, now)

    def _bridge_dial(self, now: float) -> List[dict]:
        v = bridge.check(self.caller, self._typed, bridge.own_number())
        if v.ok and not bridge.offerable(self.caller):
            v = bridge.Verdict(False, "cap")
        if v.ok:
            self._checking, self._bridge_nudged = True, False
            return self._bridge_check(now)
        self._typed = ""
        if v.reason == "format":
            self._bridge_tries += 1
            if self._bridge_tries < 2:
                return self._bridge_say(BRIDGE_NO["format"].format(key=self._hash_key()), BRIDGE_DIGIT_S, now)
            self.bridge = "format"
            return self._bridge_end(BRIDGE_GIVE_UP, now)
        self.bridge = v.reason
        return self._bridge_end(BRIDGE_NO[v.reason].format(emergency=own.emergency_number(self.caller)), now)

    def _bridge_check(self, now: float) -> List[dict]:
        """One wrong key would ring a stranger from the caller's own number: they hear it first.
        The digits go to the voice and nowhere else (not to the transcript, the trace or the log)."""
        v = bridge.check(self.caller, self._typed, bridge.own_number())
        out = self._bridge_say(BRIDGE_CHECK.format(number="that number"), BRIDGE_DIGIT_S + 6, now)
        for m in out:
            if m.get("type") == "text":
                m["token"], m["_private"] = BRIDGE_CHECK.format(number=bridge.aloud(v.e164)), True
        return out

    def _bridge_end(self, line: str, now: float, typed: str = "") -> List[dict]:
        """Say the last line and end. Only a number the line will connect leaves, in handoffData."""
        if self.bridge in ("offered", "typing"):
            self.bridge = "declined"
        self.stage = "over"
        out = self._say(line, now)
        hand = self.handoff()
        if typed:
            hand["bridge_number"] = typed
        out.append({"type": "end", "handoffData": json.dumps(hand)})
        return out

    def _bridge_turn(self, said: str, now: float) -> List[dict]:
        """Words while the offer is open. The number itself is typed: a misheard digit would
        ring a stranger, so spoken numbers are never dialled."""
        words = set(tokens(collapse(said)))
        if _no(said) or _BYE.search(" ".join(tokens(collapse(said)))) or (words and words <= _THANKS):
            return self._bridge_end(mem.NOT_KEPT, now)
        if self.stage == "bridge_offer" and _yes(said):
            return self._bridge_start(now)
        if self._checking:
            if _yes(said):
                self.bridge = "connected"
                return self._bridge_end(BRIDGE_GO, now, typed=self._typed)
            return self._bridge_check(now)
        if self.stage == "bridge_offer":
            return self._bridge_say("Press nine to be connected, or just hang up.", BRIDGE_WAIT_S, now)
        return self._bridge_say(BRIDGE_ASK_AGAIN.format(key=self._hash_key()), BRIDGE_DIGIT_S, now)

    def diagnostics(self) -> dict:
        """Counts for the call log: how Relay reported this call. No words."""
        return _diag(self)

    def handoff(self) -> dict:
        """What goes back to Twilio with the end of the session: how it ended, nothing about the caller."""
        return {"ended": self.ended, "completed": self.calls_done >= 1, "bridge": self.bridge or None}

    def counts(self) -> dict:
        """What the server logs per call: summary() without what the caller told us."""
        told = ("worry", "prediction", "happened", "said_it", "real_call", "after", "felt")
        return {k: v for k, v in self.summary().items() if k not in told}

    def summary(self) -> dict:
        calls = self._calls                      # both practice calls of a session, not only the last
        extra = {"own_fallback": self.own_fallback} if self.scenario_key == "own" else {}
        return {**extra,
            "scenario": self.scenario_key,
            "completed": self.calls_done >= 1,
            "worry": self.worry,
            "prediction": self.prediction,
            "happened": self.happeneds[-1] if self.happeneds else None,
            "said_it": self.said_its[-1] if self.said_its else None,
            "real_call": self.real_call,
            "after": self.afters[-1] if self.afters else None,
            "felt": self.felts[-1] if self.felts else None,
            "keypad_id": any(c.keypad_id for c in calls),
            "readback_corrections": sum(c.readbacks for c in calls),
            "slower": self.slower,              # the line gave this caller more time after each answer
            "halfway": self.halfway,
            "held_turns": sum(1 for e in self.floor.log if e.get("held")),
            "levels_done": self.levels_done,
            "stepped_out": self.stepped_out,
            "ended": self.ended,
            "requests": sum(len(c.requests) for c in calls),
            "bridge": self.bridge or None,      # what came of the offer; never the number
        }


def _diag(s: "Session") -> dict:
    f = s.floor
    return {"over_line": f.over_line, "echoes_dropped": f.echoes, "repeats_dropped": f.repeats,
            "guarded": s.guarded, "hushed": s.hushed,
            "early_answers": sum(1 for e in f.log if e.get("from_partial")),
            "reasked": sum(1 for e in s.transcript if e.get("reask"))}


_YES_PHRASE = re.compile(r"(?:i think so|i guess so|i suppose so|(?:i'd|i would) (?:like|love) to(?: try)?(?: that| it)?|"
                         r"i'll try(?: that| it)?|i will|go on|go ahead|why not|let's|let's do it|let's go|let's try(?: that| it)?)"
                         r"(?: then| please)*")
# Questions with one answer, and a next thing said after it; and those that stay until the answer is clear.
_ASKS_ONCE = ("menu", "describe", "worry", "predict", "happened", "real_call", "disclose_offer", "disclose", "debrief", "said_it",
              "offer_level", "bridge_offer", "stepped_out", "urgent", "support")
_TWO_WAYS = ("offer_level", "remember", "bridge_offer", "bridge_number", "stepped_out", "urgent", "support")
_BACK_ON = {"please", "thanks", "thank", "you", "carry", "on", "go", "back", "to", "the", "it", "call", "then", "yes", "yeah", "okay", "ok",
            "practice", "practise", "practising", "practicing", "just", "i'm", "ready", "a", "this", "want", "with"}
_DONT_WANT_TO = re.compile(r"\bi (?:just |really )?(?:don't|do not) want to$")
_DONT_WANT_CUT = re.compile(r"\bi (?:just |really )?(?:don't|do not) want(?: to be(?: here)?)?$")
_TAKEN_BACK = re.compile(r"(?:no|nope|stop|finish|end it|end the call|leave it|not now|not today|rather not)(?: (?:please|thanks|thank|you|now|there|here|actually))*")
_ANY_DATE = re.compile(r"\b(?:make (?:one|it|that|a date|something) up|made up|fake|invent|(?:be|have to be|need to be) (?:my |a |the )?(?:real|true|mine|own)|not (?:giving|telling)|any date)\b")
_JUST_WAIT = re.compile(r"(?:(?:i'll|i will|i'd rather|i'd) )?(?:just|rather) wait(?: then| please| thanks| thank| you)*|(?:i'll|i will) wait(?: then| thanks)*")
_OFFER_ON = {"please", "thanks", "thank", "you", "then", "on", "go", "ahead", "let's", "do", "it", "that", "this", "try", "again", "same",
             "one", "want", "to", "like", "love", "i", "i'd", "i'll", "i'm", "will", "would", "just", "wait", "not", "don't", "now", "today",
             "okay", "ok", "yeah", "yes", "no", "sure", "fine", "skip", "time"}
_SPEECH_ON = {"with", "me", "a", "little", "bit", "longer", "more", "while", "time", "please", "so", "i", "may", "might", "will", "take", "it",
              "be", "slow", "and", "thanks", "thank", "you", "to", "speak", "talk", "get", "words", "out", "my", "sometimes", "ok", "okay"}
_REAL_ON = {"yet", "i", "but", "them", "it", "yesterday", "today", "this", "last", "did", "have", "haven't", "going", "to", "and", "not", "yes", "no"}
_CUT_WANT = {"to", "ready", "want", "don't", "can't", "not", "rather", "wanna"}
_CUT_FELT = {"it", "it's", "that", "was", "went", "not", "really", "so", "too", "very", "pretty", "quite", "felt", "a", "bit", "i", "than", "as"}
_SAID_ON = re.compile(r"(?:(?:yes|no|yeah) )?i (?:did|didn't|said|got|couldn't)\b|did(?:n't)?\b|(?:but|most|some|all|not all|half|part|of|it)\b")
_NOT_YET = re.compile(r"\bnot yet\b|\b(?:haven't|have not|hadn't|(?:was|am|i'm) going to|meant to)\b|^no not\b")


def _practising(said: str) -> bool:
    """After "To practise this call, press one": a plain yes, or that it is practice. "Yes, he isn't
    breathing" and "I'm not practising" are neither."""
    t = tokens(collapse(said))
    if any(w.startswith("practi") for w in t):
        return not set(t) & {"not", "isn't", "don't", "never", "can't"}
    return bool(t) and set(t) <= {"yes", "yeah", "yep", "please", "one", "1", "okay", "ok", "sure", "press", "thanks", "thank", "you"} and _yes(said)


def _real(said: str) -> Optional[str]:
    """"Did you make the real call?": yes / not_yet, or None."""
    known = None if said.startswith("[") else {"yes": "yes", "no": "not_yet"}.get(meant.last_word(said) or "") or meant.rang(meant.settle(meant.words(said)))
    if known:
        return None if known == "ask" else known
    if not said.startswith("[") and _NOT_YET.search(" ".join(tokens(collapse(said)))):
        return "not_yet"
    return {"yes": "yes", "no": "not_yet"}.get(_said_it(said))


def _yes(said: str) -> bool:
    if said.startswith("[key] 1"):
        return True
    t = tokens(collapse(said))
    return bool(t) and (t[0] in {"yes", "yeah", "yep", "sure", "ok", "okay", "alright", "please", "one", "1"}
                        or bool(_YES_PHRASE.fullmatch(" ".join(t))))


# "I don't know" is not a no: it gets the two keys again, not a goodbye (read-through, 20.12).
_NO = re.compile(r"^(?:oh |um |uh |well |okay |ok )*(?:no|nope|nah|stop|bye|goodbye|enough|not (?:right |just )?now|not this time|not today|"
                 r"maybe later|another time|i'm done|i am done|im done|that's all|thats all|that's enough|"
                 r"thats enough|i (?:don't|dont|do not) (?:think so|want|wanna|feel like|fancy|need)|"
                 r"i'd rather not|id rather not|star)\b")
# Anywhere in the answer these mean stop, whatever word it opened with ("Okay, I'd like to stop").
_NO_ANYWHERE = re.compile(r"\b(?:stop|quit|hang up|end (?:the|this) call|no more|not (?:now|today|again|really)|"
                          r"rather not|(?:that's|thats|i've had|had) enough|i'm done|im done)\b")
_BACKCHANNEL = {"okay", "ok", "right", "yeah", "yes", "yep", "mm", "mhm", "mhmm", "mmhmm", "hmm", "hm", "uh",
                "huh", "um", "oh", "ah", "sure", "thanks", "thank", "you", "alright", "good", "great", "fine",
                "cool", "got", "it", "i", "see"}


_GREETING = r"(?:hi|hello|hey|hiya|(?:hi|hello|hey) there|good (?:morning|afternoon|evening)|morning)"
_APOLOGY = (r"(?:sorry|so sorry|i'm sorry|im sorry|i am sorry|i'm so sorry|sorry about (?:that|this)|excuse me|pardon me|"
            r"my apologies|apologies|i apologi[sz]e)")
_HOLLOW = re.compile(rf"(?:(?:oh|well|so|and) )*(?:{_GREETING}|{_APOLOGY})(?: (?:{_GREETING}|{_APOLOGY}))*")


_AGAIN_LEAD = r"(?:(?:sorry|i'm sorry|im sorry|oh|pardon|excuse me|wait|hello|hi|but|and|so) )*"
_AGAIN = re.compile(_AGAIN_LEAD + r"(?:what|pardon|come again|say again|what was that again|"
    r"what (?:was|is|'s) (?:that|it|the question)|what(?:'s| is) the question|what (?:did|do) you (?:say|ask|mean)|"
    r"(?:can|could|would|will) you (?:please |just )?(?:repeat|say) (?:that|it|the question)"
    r"(?: again| once more| one more time)?(?: please)?|"
    r"(?:can|could|would|will) you (?:please )?repeat(?: please)?|(?:please )?repeat(?: please)?|"
    r"(?:please )?(?:repeat|say) (?:that|it|the question)(?: again| once more| one more time)?(?: please)?|"
    r"(?:i )?(?:didn't|didnt|did not|couldn't|couldnt|could not) (?:quite )?(?:catch|hear|get|understand) "
    r"(?:that|you|it|the question|what you said)|i missed (?:that|it|the question|what you said)|"
    r"i (?:didn't|didnt|did not|don't|dont) understand(?: that| the question)?)")
# With a question mark these ask for the question again; without one they are a sound (see _HOLLOW).
_AGAIN_MARKED = re.compile(r"(?:oh )?(?:sorry|i'm sorry|im sorry|hello|hi|excuse me|pardon me|huh)(?: (?:sorry|hello))*")


_ALL_SAID = re.compile(r"(?:(?:yes|yeah|yep|no|okay|ok|sorry|oh|well|um|uh) )*(?:(?:and )?(?:that's|thats|that is|that was) (?:it|all|everything|the question|my question|the whole question|"
                       r"all of it|the end|all i (?:said|asked|wanted)|what i (?:said|asked|wanted to (?:know|ask)))|i'm (?:done|finished)|i've finished|i have finished|end of (?:the )?question)"
                       r"(?: (?:really|yes|yeah|thanks|thank you|please|now))*")
_THERE = re.compile(r"(?:(?:sorry|um|uh|oh|so|well|and) )*(?:hello(?: hello)*|(?:hello )?(?:are you|is anyone|is anybody|is someone) (?:still )?there|(?:hello )?(?:can|could) you (?:hear|understand) me|"
                    r"(?:hello )?did you (?:hear|get|catch|understand) (?:me|that|it|what i said)|you still there)(?: (?:hello|please|sorry|at all|okay|ok))*")
# Said to "Is that the whole year?"
_YEAR_WHOLE = {"yes", "yeah", "yep", "yup", "yea", "aye", "that's", "it", "is", "all", "whole", "right", "correct", "only", "just", "done", "everything", "nothing", "sure", "definitely",
               "full", "mhm", "affirmative", "absolutely", "spot", "nowt", "okay", "ok", "exactly", "complete"}
_YEAR_MORE = {"more", "seconds", "digit", "digits", "left", "didn't", "haven't", "breath", "add", "put", "wait", "yet", "hang", "hold", "still", "isn't", "wasn't", "not", "nearly", "almost", "another", "second", "sec", "minute", "moment", "coming", "finish", "half", "rest",
              "trying", "stuck", "can't", "last", "bit", "but", "part", "let", "something", "started", "begun", "off", "to", "going"}
_NO_NUMBER = re.compile(r"\b(?:one|a|1|two|2|a few) (?:more|last|digits?|numbers?|secs?|seconds?|moments?|minutes?|bits?|little)\b")        # "one more bit to come" is no 1981
_NO_MORE = re.compile(r"\b(?:no|not any|nothing|isn't any|ain't any|isn't|there's no) more\b|\bnothing (?:else|to add)\b|\bno(?: no)? (?:that's|that is|it's) (?:it|all|the (?:whole|full)|everything)\b")
_YES_ALL = {"yes", "yeah", "yep", "yup", "yes please", "it was", "yes it was", "it is", "yes it is", "correct", "right", "that's right", "okay", "ok"}
_NOT_ALL = {"no", "nope", "not yet", "no not yet", "no it wasn't", "it wasn't", "wait", "no wait", "hang on", "no hang on"}


def _closes(said: str) -> Optional[str]:
    """Words said into a held sentence that are about it, not more of it (Floor.closes).
    "Well…", "So…" and an unasked "Yes" may be a sound on the way to the next word: "sound"."""
    t = " ".join(tokens(said))
    if _ALL_SAID.fullmatch(t):
        return "all"
    return "there" if _THERE.fullmatch(t) else "yes" if t in _YES_ALL else "no" if t in _NOT_ALL else "sound" if t in ("so", "well") else None


def _asks_again(said: str) -> bool:
    """"Sorry, what was that?", "Pardon?", "Can you repeat that?": the caller did not catch the question."""
    if said.startswith("["):
        return False
    t = " ".join(tokens(collapse(said)))
    return bool(_AGAIN.fullmatch(t)) or ("?" in said and bool(_AGAIN_MARKED.fullmatch(t)))


def _no(said: str) -> bool:
    t = " ".join(tokens(collapse(said)))
    return bool(_NO.match(t) or _NO_ANYWHERE.search(t))


# Saying it first: words that are about speech or time. "I have a st… stammer", "I stutter",
# "please bear with me", "I might be slow", "I have a speech impediment".
_DISCLOSES = re.compile(r"\b(?:stamm\w*|stutt\w*|longer|bear with me|patient|patience|speech|impediment|slow\w*|"
                        r"take (?:a (?:while|bit|moment)|my time|some time|time))\b")
# The same, plainly about themselves: said to a receptionist without the coach offering it first.
_TELLS = re.compile(r"\bi(?:'ve got| have| have got|'ve)? (?:a |an )?(?:stammer|stutter|speech impediment)\b(?! (?:clinic|group|therap))|\bbear with me\b|"
                    r"\btake (?:me )?a (?:little|bit) longer\b")
# Said at any later question: the word for it, said of oneself. "I've got a bad stammer, sorry", "if I pause it's
# because I stammer", "it's just my stutter". Not of someone else, and not as what a request is about.
_SPEECH_WORD = re.compile(r"\b(?:stamm|stutt)(?:er|ers|ering|ered|erer|erers)\b")
_NOT_ITS_NOUN = (r"(?! (?:clinic|groups?|therap\w+|appointments?|support|specialist|association|society|foundation|referral|nurse|team|services?|app|course|helpline|charity|cards?|"
                 r"letters?|sessions?|assessment|review|treatment|test|leaflets?|meeting|workshop|medication|notes?|form|awareness|research|study|friendly)\b)")
_MY_SPEECH = re.compile(r"\b(?:speech|speaking) (?:impediment|problem|issue|disorder|difficulty|condition|thing|impairment|disability)\b" + _NOT_ITS_NOUN)
_ABOUT_IT = re.compile(r"\b(?:about|for|of|regarding|help|helps|helping|treat|help with|deal with|dealing with|come with|(?<!speak )(?<!talk )(?<!live )(?<!person )(?<!am )(?<!i'm )(?<!someone )with)(?: (?:my|a|the|this|his|her|their|your|having|bad|severe))*$")
_ANOTHER = re.compile(r"\b(?:son|daughter|wife|husband|partner|brother|sister|mum|mom|dad|mother|father|friend|child|boy|girl|nephew|niece|kids?|he|she|he's|she's|they|his|her|people|adults|children|anyone|those|everyone)\b")
_MYSELF = re.compile(r"\b(?:i|i'm|i've|i'd|i'll|im|ive|me)\b")
# Said without the word. At the name and the date anything like this is about speech; at "Anything else?" only
# when nothing but small words are around it: "I need a bit longer to pay" is a request there.
_SPEECH_TOO = re.compile(r"\b(?:trouble|difficulty|hard|difficult|struggle|struggling|problems?|stuck|block|blocking)\b.*\b(?:words?|say|saying|speak|speaking|speech|talk|talking|names?|sounds?|sentences?|out)\b|"
                         r"\b(?:i|i'll|i'm|words?|it|speech|mouth|voice|tongue)\b.*\b(?:gets?|getting|got|be) (?:a bit )?(?:stuck|jammed|tangled)\b|\bi (?:sometimes )?block\b|\bwords? .*\bcome out\b|"
                         r"\b(?:take|takes|need|be|have) (?:me )?(?:a |an )?(?:little |bit |wee |some |extra |few |lot |good |more |of |while )*(?:longer|while|minute|moment|time|minutes|moments|slow|slower)\b|"
                         r"\bbe (?:a (?:bit|little) )?patient\b|\b(?:go|goes) (?:quiet|silent)\b|\bbear with me\b")
_SMALL = {"i", "i'm", "i've", "i'll", "i'd", "it", "it's", "it'll", "its", "that's", "that", "this", "is", "am", "are", "be", "have", "has", "got", "get", "gets", "do", "does", "a", "an", "the", "my", "me", "you", "you'll",
          "just", "so", "and", "but", "because", "as", "with", "of", "to", "on", "in", "at", "when", "if", "for", "or", "sorry", "um", "uh", "er", "oh", "yeah", "yes", "no", "well", "okay", "please", "thanks", "actually",
          "really", "very", "quite", "bad", "little", "bit", "lot", "know", "can", "could", "may", "might", "will", "would", "sometimes", "often", "today", "here", "take", "takes", "need", "while", "longer", "time", "minute",
          "minutes", "moment", "moments", "more", "extra", "few", "some", "slow", "slower", "bear", "patient", "wait", "say", "saying", "speak", "speaking", "speech", "talk", "talking", "word", "words", "name", "names", "sound",
          "sounds", "out", "phone", "stuck", "block", "trouble", "difficulty", "hard", "difficult", "struggle", "problem", "problems", "mouth", "come", "don't", "always", "goes", "go", "quiet", "silent", "still", "there", "than", "most",
          "people", "usual", "going", "gonna", "certain", "mind", "where", "that'll", "jammed", "worry", "there's", "silence", "silences", "pause", "pauses", "pausing", "gap", "gaps", "first", "getting", "can't"}


def _says_stammer(said: str, open_words: bool = False) -> bool:
    """The caller says that they stammer, or that their words may take a while. `open_words`: at the name and the date."""
    if said.startswith("["):
        return False
    said = re.sub(r"\b([A-Z][a-z]+) (?:Stammers?|Stutters?)\b", r"\1", said)       # Mr Stammers
    for sentence in re.split(r"(?<=[.!?;])\s+", said):
        s = " ".join(w for w in tokens(collapse(sentence)) if w not in FILLERS)
        hits = [m for rx in (_SPEECH_WORD, _MY_SPEECH) for m in rx.finditer(s)]
        for m in hits:
            lead, after = re.sub(r"\b(?:bit|lot|sort|kind|touch) of (?=a )|\b(?:because|account|side effect) of\b", "", s[:m.start()]).rstrip(), s[m.end():]
            if re.match(_NOT_ITS_NOUN, after) is None or _ABOUT_IT.search(lead) or sentence.rstrip().endswith("?") and len(after.split()) < 3:
                continue
            if re.match(r"(?:(?:and|so|but|also) )*(?:is|are|do|does|did|can|could|would|what|how|who|where|when|why)\b", lead or s) and not re.search(r"[,.]", sentence):
                continue                       # "Is stuttering a disability"
            me, other = [x.end() for x in _MYSELF.finditer(lead)], [x.end() for x in _ANOTHER.finditer(lead)]
            if other and (not me or other[-1] > me[-1]):
                continue
            asks = _REQUEST.search(lead) and not re.search(r"\b(?:say|mention|tell|let you know|warn|point out|admit|explain|add)\b", lead)
            if asks and not re.search(r"[,.]", sentence):
                continue                       # "I need to see someone because I stammer"
            return True
    whole = " ".join(w for w in tokens(collapse(said)) if w not in FILLERS)
    if "?" in said or _SPEECH_WORD.search(whole) or not _SPEECH_TOO.search(whole) or len(whole.split()) < 3 or _ANOTHER.search(whole.replace("you'll", "")) and not _MYSELF.search(whole):
        return False
    return set(whole.split()) <= _SMALL or open_words and not _name_beside(said) and not _REQUEST.search(whole) and len(_chunks(tokens(whole))) < 2


def _name_beside(said: str) -> str:
    """The name said in the same breath as "I stammer", or ""."""
    told = given_name(collapse(said))
    if told and not _SPEECH_WORD.search(told.lower()) and not set(told.lower().split()) & {"hard", "stuck", "difficult", "always", "often"}:
        return f"My name is {told}"
    best: List[str] = []
    for part in re.split(r"[.,!?;]+\s*|\s+(?:and|but|so|because|cos)\s+", said):
        words = part.split()
        run: List[str] = []
        for i, w in enumerate(words + ["."]):
            low = " ".join(tokens(w))
            if w[:1].isupper() and low.split("'")[0] != "i" and not (i == 0 and (low in _SMALL or low in _NOT_IN_FRONT)) and not _SPEECH_WORD.search(low):
                run.append(w)
                continue
            if len(run) > len(best):
                best = run
            run = []
    if not best:                           # all in small letters: only the plain ways of giving a name
        m = re.search(r"(?:^|[.,] )(?:it's|i'm|this is) ((?!a\b|my\b|the\b|just\b|not\b|because\b|hard\b|gonna\b|going\b|sorry\b)[a-z'-]+(?: [a-z'-]+)?)(?=[.,]| and | but |$)", said)
        best = m.group(1).split() if m and not _SPEECH_WORD.search(m.group(1)) and not set(m.group(1).split()) & _SMALL else []
    return " ".join(best)


def _date_beside(said: str) -> str:
    """The date, whole or begun, said in the same breath as "I stammer", or "". One number is none ("one thing"),
    nor is "may" ("there may be some pauses")."""
    runs: List[List[str]] = [[]]
    for w in tokens(collapse(said)):
        if w in FILLERS:
            continue
        if _date_words_only([w]) and w not in ("i", "so", "yes", "yeah", "okay", "ok", "sure"):
            runs[-1].append(w)
        else:
            runs.append([])
    best = max(runs, key=lambda r: len(_chunks(r)))
    ch = _chunks(best)
    while best and best[-1] in ("and", "it", "it's", "is", "my", "that's", "was"):
        best.pop()
    return " ".join(best) if len(ch) > 1 or "the" in best and any(c.ordinal for c in ch) else ""       # not "give me a second"


_NOT_IN_FRONT = {"hi", "hello", "hey", "sure", "just", "before", "one", "nothing", "phones", "words", "honestly", "basically", "obviously", "apologies", "also", "please", "bear", "only", "look", "right", "good", "now", "there",
                 "not", "what", "why", "how", "having", "people", "everyone", "sometimes", "anyway", "excuse", "pardon", "forgive"}
_ASKS_FOR = re.compile(r"\b(?:have|has) (?:you|it|he|she|they) \b|^[^,.?]{4,}\bplease\b|\b(?:can|could|would|will|do|does|is|are|may|should|what|when|where|how|who) (?:somebody|anyone|anybody|i|you|it|they|we|he|she|there|the|my|someone|that|this|time|much|long)\b|"
                       r"\b(?:i need|i want|i'd like|i would like|i was hoping|i was wondering|i wanna|i'm after|i also)\b(?! (?:to (?:say|mention|tell|let|warn|add)|(?:a )?(?:bit|little|minute|moment|more time|while|second|longer|time)))")


def _request_beside(said: str) -> str:
    """The request said in the same breath, or "": a clause of its own that begins as one."""
    low = said.lower()
    m = _SPEECH_WORD.search(low) or _MY_SPEECH.search(low)
    if not m:
        return ""
    for part, tail in ((said[m.end():], True), (said[:m.start()], False)):
        clause = re.compile(r"(?:^|[.,;?!]|\b(?:so|and|but|anyway|please|if|thanks))[ ,]*(?=(.+))", re.I)
        for c in clause.finditer(part):
            asks = _ASKS_FOR.match(part[c.end():].lower())
            if asks and not re.match(r"(?:can|could|would|will) you (?:please |just )?(?:wait|bear|give me|be patient|hold on|slow down|let me finish)", part[c.end():].lower()):
                rest = part[c.end():]
                if not tail:           # up to where they begin to say that they stammer
                    rest = re.split(r"[.,;?!] |\b(?:because|but|sorry|and i|so)\b", rest)[0]
                return rest.strip(" ,")
    return ""


_MAY_TAKE = re.compile(r"^(?:i|it|i'll|it'll)(?: (?:may|might|will|can|could|sometimes|just))* (?:take|pause|block|stop|get stuck|be)\b(?: me)?(?: a| the| some| my| little| bit| few)*$")
# The caller went straight to the request instead ("I'd like to order my prescription").
_REQUEST = re.compile(r"\b(?:i'd like|i would like|i need|i want|i'm calling|i am calling|i'm ringing|i am ringing|"
                      r"calling (?:about|to|for)|ringing (?:about|to|for)|can i|could i|i was hoping|i'm after)\b")
_BYE = re.compile(r"\b(?:bye|goodbye|hang up|i'm done|im done|i am done)\b")
# What may sit between the disclosure and a request said in the same breath.
_JOINERS = {"so", "and", "but", "if", "with", "me", "you", "that's", "thats", "ok", "okay", "thanks", "thank",
            "please", "just", "anyway", "alright", "right", "is", "fine", "that", "much", "very", "cheers",
            "hi", "hello", "oh", "well", "sorry"} | set(FILLERS)


def _after_disclosure(said: str) -> str:
    """What the caller said after the disclosure, in the same turn: "" or the request.
    "I have a stammer, so I may take a little longer. I need my repeat prescription."
    -> "I need my repeat prescription." Leading joiners ("so", "with me") are dropped,
    and fewer than three words left is no request."""
    sentences = [x for x in re.split(r"(?<=[.?!])\s+", said.strip()) if x]
    last = max((i for i, x in enumerate(sentences) if _DISCLOSES.search(collapse(x))), default=None)
    if last is None:
        return ""
    toks = tokens(collapse(sentences[last]))
    marks = [m.end() for m in _DISCLOSES.finditer(" ".join(toks))]
    tail = " ".join(toks)[marks[-1]:].split() if marks else []
    while tail and tail[0] in _JOINERS:
        tail = tail[1:]
    parts = ([" ".join(tail)] if tail else []) + sentences[last + 1:]
    rest = " ".join(parts).strip()
    if _MAY_TAKE.match(" ".join(tokens(collapse(rest)))):
        return ""                      # "so I may take" [block] "a little longer"
    return rest if len([w for w in tokens(collapse(rest)) if w not in _JOINERS]) >= 3 else ""


# A request read back too soon ("Anything else?"): words it does not end on, words that carry it on, and
# words that begin another one.
_CUT_REQUEST = {"they", "he", "she", "before", "after", "near", "until", "when", "if", "while", "because", "which", "whether", "with", "for",
                "send", "bring", "leave", "put", "repeat", "also", "just", "still", "be", "my", "your", "next", "every"}
_REQUEST_ON = {"to", "for", "on", "at", "in", "near", "by", "with", "without", "from", "before", "after", "because", "until", "instead", "of", "about",
               "around", "between", "through", "into", "next", "when", "if", "while", "or", "as", "since", "during", "every", "than", "rather",
               "me", "us", "him", "them", "street", "road", "avenue", "lane", "drive"}
_NEW_QUESTION = {"can", "could", "would", "will", "do", "does", "did", "is", "are", "am", "may", "should", "what", "what's", "where", "where's", "how", "why"}
_NEW_REQUEST = _NEW_QUESTION | {"have", "has", "i", "i'm", "i'd", "i've", "i'll",
                "when's", "who", "which", "no", "yes", "yeah", "one", "another", "please", "sorry",
                "actually", "we", "let", "there's", "it's",
                               "and", "also"}
_HOW_MUCH = {"time", "day", "days", "date", "number", "address", "long", "much", "many", "far", "soon", "often", "early", "late"}
_ASKS_ABOUT = {"it", "they", "he", "she", "there", "this", "that", "someone", "somebody", "anyone"}


_VERB_NEXT = {"is", "are", "was", "were", "am", "will", "can", "could", "would", "should", "may", "might", "do", "does", "did", "has", "have", "had",
              "isn't", "aren't", "wasn't", "won't", "can't", "couldn't", "doesn't", "don't", "didn't", "hasn't", "haven't"}
_ITS_SUBJECT = {"i", "you", "we", "they", "he", "she", "it", "there", "this", "that", "the", "a", "my", "your", "someone", "somebody", "anyone", "anybody"}
_NOUN_STARTS = {"the", "my", "your", "a", "an", "his", "her", "our", "their", "this", "that", "any", "some", "someone", "somebody", "anyone", "anybody", "everything"}


def _clause_waits(was: list, new: list) -> bool:
    """Did a request stop between a clause's subject and its verb, and is this the verb?
    "Can you check if the clinic" … "is open on Saturday". "Is there parking?" puts a subject after its
    verb and is a new question."""
    if new[0] in ("what", "where", "who", "how", "when", "which", "why", "whether", "if"):
        return (was[-1] == "know" or was[-2:] in (["tell", "me"], ["find", "out"])) and not (was[-3:] == ["let", "me", "know"] and set(new[1:4]) & _NEW_QUESTION)
    if new[0] not in _VERB_NEXT or new[1:2] and new[1] in _ITS_SUBJECT and not (new[0] in ("has", "have", "had") and new[1] != "you"):
        return False
    who = {"i", "we", "they", "he", "she", "it"}
    for i in range(len(was) - 1, 0, -1):
        w, np = was[i], was[i + 1:]
        if w in ("how", "what", "which") and np[:1] and np[0] in _HOW_MUCH:
            np = np[1:]
        if w in ("if", "whether", "because", "while", "when", "where", "why", "what", "which", "who", "how", "before", "after", "until", "since"):
            if not np or len(np) > 3 or set(np) & _VERB_NEXT:
                return False
            if np[0] in who:
                return len(np) == 1
            return w in ("if", "whether", "because", "while", "where", "why") or w in ("when", "what", "which", "who", "how") and np[0] in _NOUN_STARTS
    return False


_DOES = set("""ask bring buy call change check collect come discuss drop email fetch fill find finish fix get give go have help keep leave let
look meet move open order organise organize pay pick post print put reschedule renew return ring schedule see send set show sign sit sort speak start
stay switch take talk tell try turn use wait write""".split())
_DONE_TO = {"the", "a", "an", "my", "your", "his", "her", "our", "their", "me", "it", "them", "him", "us", "someone", "somebody", "everything", "that", "this",
            "one", "what", "when", "if", "whether", "up", "off", "back", "down", "round", "over"}
_NOT_DONE = _NOUN_STARTS | _NEW_REQUEST | {"both", "all", "half", "maybe", "not", "just", "how", "for", "to", "with", "about", "if", "when", "because"}


def _and_does(t: list) -> bool:
    """"Can I come in" … "and see the nurse", "and book it": one more thing done, with no one new to do it,
    is the same request. "And stamps", "and a letter for work" are another."""
    if t[:1] != ["and"]:
        return False
    t = t[2:] if t[1:2] == ["then"] else t[1:]
    if t[:1] == ["let"]:
        return t[2:3] == ["know"]              # "and let me know", not "and let me ask you something"
    return len(t) >= 2 and t[0] not in _NOT_DONE and (t[0] in _DOES or t[1] in _DONE_TO)


def _request_unfinished(t: str) -> bool:
    """At "Anything else?": "Can they", "What time", "Is there", "I also" have only begun."""
    w = tokens(collapse(t))
    return looks_unfinished(t) or "?" not in t and (len(w) == 1 and w[0] in _NEW_QUESTION or len(w) == 2 and w[0] in ("what", "how") and w[1] in _HOW_MUCH) \
        or len(w) == 2 and (w[0] in ("can", "could", "would", "will", "do", "does", "is", "are") and w[1] in _ASKS_ABOUT
                            or w[0] == "i" and w[1] in ("also", "just", "still"))


def _offer_unfinished(t: str) -> bool:
    """At the offer, "I don't want to." and "I think so." end on a word that usually means a
    block, and are whole answers."""
    return looks_unfinished(t) and not (_no(t) or _yes(t))


# First words that carry a sentence on and never begin the answer to "your name?".
# ("Will", "Can", "So" and "Do" are also names, and are left out: a question carries its "?".)
_GOES_ON = {"and", "also", "plus", "or", "but", "because", "cause", "with", "for", "to", "if", "then", "from",
            "on", "at", "in", "by", "that", "which", "when", "before", "after", "today", "tomorrow", "please",
            "thanks", "thank"}
_NOT_A_NAME = _GOES_ON | {"yes", "yeah", "yep", "okay", "ok", "no", "right", "sure", "you", "it", "the", "a", "my",
                          "is", "can", "could", "would", "will", "do", "does", "so"}


_LEAD_IN = re.compile(r"^(?:(?:um|uh|er|hi|hello|yes|yeah|sorry|sure|so|okay|it's|it is|i'm|i am|this is|my (?:full |last |first )?(?:name|surname)(?:'s| is|s)?|the name(?:'s| is)|surname(?: is)?|name's)[ ,.]+)+")


def _whole_name(said: str) -> bool:
    """A name that ends on a surname with no vowel in it: "Daniel Ng", "my surname is Ng"."""
    t = [w for w in tokens(said) if w not in FILLERS]
    return len(t) > 1 and (vowelless_name(t[-1]) or bool(re.search(r"\b(?:spell(?:ed|t)|with (?:a|an|one|two)) (?:\w+ )?(?:\w )*\w$", " ".join(t))))      # "Lyn with one N"


def _may_be_a_name(said: str) -> bool:
    """Said with nothing before it: "Ng.", and initials, "J P" or "T.J." (not "t h", a sound spelled out)."""
    t = tokens(collapse(_LEAD_IN.sub("", said.lower())))
    return len(t) == 1 and len(tokens(said)) == 1 and vowelless_name(t[0]) or len(t) == 2 and all(len(w) == 1 for w in t) and vowelless_name("".join(t))


_NAME_LINKS = {"de", "da", "di", "del", "della", "la", "le", "al", "el", "van", "von", "der", "den", "bin", "ibn", "st", "san", "o"}
_NO_SURNAME = _NOT_A_NAME | {"i", "i'd", "i'm", "i've", "i'll", "don't", "can't", "not", "never", "none", "know", "remember", "rather", "say",
                             "why", "what", "when", "who", "how", "where", "next", "question", "skip", "pass", "sorry", "wait",
                             "hello", "hi", "hang", "hold", "one", "moment", "second", "nope", "nah", "it's", "that's", "of", "me", "we",
                             "pardon", "repeat", "again", "private", "forgot", "forgotten", "forget", "later", "early", "help", "stop",
                             "agent", "operator", "human", "continue", "refuse", "same", "louder", "slowly", "speak", "monday",
                             "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "morning", "afternoon", "anytime"}


def _more_name(said: str) -> bool:
    """Up to three words with nothing in them but a name, or letters spelled one by one."""
    t = tokens(collapse(as_letters(said)))
    if not t or "?" in said or any(w[0].isdigit() for w in t):
        return False
    span = spelled_span(t)
    if span:
        t = t[:span[0]] + t[span[1]:] or t[:1]             # "Lloyd, L L O Y D" is one more name
    elif spelling_cut(t):
        t = t[:letters_at_end(t)]
    if all(len(w) == 1 for w in t):
        return True
    return len(t) <= 3 and not set(t) & _NO_SURNAME and not _chunks(t)


def _more_reason(said: str) -> bool:
    """After the name: "and I need it today". No part of a date, and not a word about not having one."""
    t = tokens(collapse(said))
    return len(t) >= (2 if _adds(said) else 3) and "?" not in said and t[0] in ("and", "but", "because", "so") and not _chunks(t) \
        and not set(t) & {"know", "remember", "say", "birth", "birthday", "date"}


# Words a sentence is held together with. `_ONLY_ON`: no name starts with one of these.
_ONLY_ON = {"because", "but", "since", "if", "when", "about", "on", "at", "with", "which", "who", "that", "until", "before", "after"}
_JOINS = _ONLY_ON | {"to", "for", "from", "and", "or", "so", "in", "by", "as", "the", "a", "of", "is", "was", "were", "am", "are", "has",
                     "have", "had", "my", "me", "i", "her", "his", "our", "their", "we", "they", "it", "this", "said", "still", "not"}
_KIN = {"mum", "mom", "mother", "dad", "father", "son", "daughter", "wife", "husband", "partner", "sister", "brother", "nan",
        "gran", "grandma", "grandad", "grandpa", "friend", "baby"}


_RUNG_FOR = {"prescription", "prescriptions", "appointment", "inhaler", "inhalers", "medication", "medicine", "tablets", "checkup", "referral"}


_SAYS_A_NAME = {"it's", "its", "that's", "it", "i'm", "i", "yes", "yeah", "no", "sorry", "oh", "so", "okay", "well"}
_DAYS = {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"}
_WHEN = _DAYS | {"today", "tomorrow", "tonight", "morning", "afternoon", "evening", "week", "weeks", "month", "months", "weekend"}
_NEVER_IN_A_NAME = _WHEN | {"the", "a", "an", "his", "her", "their", "somebody", "someone", "something", "anyone", "some", "these", "those", "this", "my"}


def _named(said: str) -> list:
    """What the recogniser wrote with a capital after the first word, as it writes "and Sam Lee"."""
    return [w for w in said.split()[1:] if w[:1].isupper() and tokens(w) and tokens(w)[0] not in _DAYS and tokens(w)[0].split("'")[0] != "i"]


_HERE_IS = re.compile(r"^(?:(?:and|also|plus|so|oh|um|uh|er|yes|yeah)[ ,.]+)*(?:(?:it's|it is|that's|that is|this is|this one's|this one is|i'm|i am)(?: for)?|for) +", re.I)


def _plain_name(said: str) -> bool:
    """"And this is Sofia Rossi", "And that's for Omar Haddad": after the lead-in every word is written as
    a name is. Never asked for twice."""
    m = _HERE_IS.match(said.replace("\u2019", "'").strip())
    rest = said.strip()[m.end():].split() if m else []
    return 1 <= len(rest) <= 5 and rest[0][:1].isupper() and all(w[:1].isupper() or w.strip(".,").lower() in _NAME_LINKS for w in rest) \
        and not {w.strip(".,").lower() for w in rest} & _WHEN and tokens(rest[0])[:1] not in (["i"], ["i'm"], ["i'd"], ["i've"])


def _adds(said: str) -> bool:
    """"And stamps", "and a sick note": no name begins with "and", and none is written in it."""
    t = [w for w in tokens(collapse(said)) if w not in FILLERS]
    return len(t) >= 2 and t[0] in ("and", "also", "plus") and (not set(t) & _KIN or _and_does(t)) and not set(t) & {"name", "patient"} \
        and not _named(said) and not any(w[0].isdigit() for w in t)


def _no_name_in(said: str, t: list) -> bool:
    """"this afternoon", "for his jab", "the waiting list": words no name is made of, and nothing the
    recogniser wrote with a capital after the first word, as it writes "for Sam Lee"."""
    if t and set(t) <= _WHEN:
        return True
    return len(t) >= 2 and not _named(said) and bool(set(t) & _NEVER_IN_A_NAME) and not set(t) & (_KIN | {"patient", "patient's"}) \
        and t[:2] != ["this", "is"] and t[0] in (_JOINS | _NEVER_IN_A_NAME | _GOES_ON | {"next", "last", "early", "late"}) - _SAYS_A_NAME


def _reason_goes_on(said: str) -> bool:
    """Said after "What's your name?": the rest of the request, and plainly no name in it.
    Being asked twice for a name just got out is worse than a wrong name in a practice call, so
    anything that could hold one is left to be the name."""
    whole = collapse(said)
    t = [w for w in tokens(whole) if w not in FILLERS]
    if t and set(t) <= _RUNG_FOR | {"please", "and", "refill", "today"} and set(t) & _RUNG_FOR:
        return True                            # "I need my repeat" … "prescription"
    if set(t) <= _WHEN and t:
        return True                            # "Can I come in" … "tomorrow morning"
    if len(t) < 2 or _plain_name(said) or set(t) & {"name", "patient"} or given_name(whole) or _BIRTH.search(whole) or any(w[0].isdigit() for w in t):
        return False
    if _no_name_in(said, t):
        return True
    if _adds(said):
        return True                            # "I need a repeat prescription" … "and stamps"
    for lead in (["it's"], ["its"], ["that's"], ["it", "is"], ["this", "is"], ["i'm"], ["i", "am"]):
        if t[:len(lead)] == lead:
            t = t[len(lead):]
            if not t or t[0] not in _JOINS:
                return False                   # "It's Sam Lee"
            break
    kin = [i for i, w in enumerate(t) if w in _KIN]
    if kin and 1 <= len(t) - 1 - kin[-1] <= 3 and not set(t[kin[-1] + 1:]) & _JOINS:
        return False                           # "for my mum, Mary Smith"
    last = tokens(collapse(re.split(r"(?<=[.!?])\s+", said.strip())[-1]))
    if 0 < len(last) < len(t) and len(last) <= 3 and not set(last) & _JOINS:
        return False                           # "To see my mum. Sam Lee."
    if t[0] in _ONLY_ON:
        return len(t) > 1
    joins = [i for i, w in enumerate(t) if w in _JOINS]
    if len(t) >= 3 and (t[1] in ("who", "which", "because") or t[0] in ("can", "could", "would", "do", "does") and joins):
        return True                            # "member who works there", "can it be delivered"
    if t[0] in _JOINS:
        return len(t) >= 4 and len(joins) >= 2
    if joins and (joins[0] > 1 or t[1:2] == ["and"] and t[2:3] and t[2] in ("i", "i'm", "i'd", "it's", "it")):
        return False                           # "Sam Lee and I need it today"
    return len(t) >= 4 and len(joins) >= 2


def _backchannel(said: str) -> bool:
    """Only the small words people say while someone else is still talking."""
    words = tokens(collapse(said))
    return bool(words) and set(words) <= _BACKCHANNEL


_THANKS = {"thanks", "thank", "you", "cheers", "very", "much", "so"}
_REOPEN = re.compile(r"^(?:no |oh |sorry |wait |well |and |um |uh )*"
                     r"(?:actually|also|one (?:more|other|last) (?:thing|question)|something else|another (?:thing|question)|"
                     r"(?:can|could|may|would|will|do|does|is) (?:i|you|it|they|that|there)\b)")


def _answers_debrief(said: str) -> bool:
    return _rating(said) is not None or _felt(said) is not None


def _reopens(said: str) -> bool:
    """Said over the goodbye: a request that belongs to the practice call, not a rating."""
    t = " ".join(tokens(collapse(said)))
    return bool(_REOPEN.match(t)) and not _answers_debrief(said) and _happened(said) is None


def _readback_unfinished(t: str) -> bool:
    """After "That's the 3rd of March, 1985?", a bare "It is." / "That is." / "It was." is the
    whole answer. The recogniser can drop the "Yes" in front of it (self-call 21.12 05:12:
    "Yes. It is." came through as "It is.", the line held it as a block and waited)."""
    toks = [w for w in tokens(t) if w not in FILLERS]
    if len(toks) == 2 and toks[0] in PRONOUN_SUBJECTS and toks[1] in SHORT_ANSWER_ENDINGS:
        return False
    return looks_unfinished(t)


def _only_empty(t: str) -> bool:
    return not t.strip()


_COURTESY = {"please", "thanks", "thank", "you"}
_OF_THE_REQUEST = {"about", "to", "for", "because", "and", "with", "at", "from", "regarding"}
_HOW_SURE = {"sure", "certain", "very", "quite", "pretty", "fairly", "totally", "completely", "extremely", "definitely", "really",
             "lot", "bit", "much", "all", "idea", "know", "pass", "skip", "maybe", "no", "yes", "not"}
_OF_THE_NUMBER = {"or", "out", "of", "and", "a", "half", "maybe", "even", "really", "much", "at", "all"}
_THEM = {"it", "they", "she", "he"}
_CUT_BEFORE = {"really", "so", "very", "a", "bit", "just", "the"}


def _rings_unfinished(t: str) -> bool:
    """"I need to ring" [block] "my landlord": who, is still to come."""
    toks = tokens(collapse(t))
    return looks_unfinished(t) or (len(toks) >= 2 and toks[-1] in ("ring", "call", "phone") and toks[-2] in ("to", "i'll", "should"))


def _felt_unfinished(t: str) -> bool:
    """"How badly did it go?" "It" [block] "went better than I thought"."""
    toks = tokens(collapse(t))
    if re.fullmatch(r"(?:well |but |yes |yeah )*i (?:just |still )?(?:did|made|managed|got through|survived|finished) (?:it|that)|.+ (?:tried|did|enjoyed|hated|liked|loved|finished|over|through|with|about) it", " ".join(toks)):
        return False                           # "I got through it." is how it went
    return _only_empty(t) or (_rating(t) is None and _felt(t) is None and bool(toks)
                              and (looks_unfinished(t) or toks[-1] in _CUT_FELT))


def _menu_unfinished(t: str) -> bool:
    """At the menu a choice that has only begun is waited for: "The" [block] "doctor" got the
    whole menu read out again after 5 s, on the first words of the call."""
    return _only_empty(t) or (_menu_choice(t) is None and (_rings_unfinished(t) or menu.turned_down_only(t)))


def _number_unfinished(t: str) -> bool:
    """"About" [block] "seven", "I'd say" [block] "an eight"."""
    toks = tokens(collapse(t))
    return _only_empty(t) or (_number(t) is None and bool(toks) and (looks_unfinished(t) or toks[-1] == "say" and toks[-3:-1] != ["hard", "to"] and toks[-2:-1] not in (["can't"], ["couldn't"]) or toks[-1] in ("about", "maybe", "probably", "around", "think", "it's")))


def _menu_choice(said: str) -> Optional[str]:
    m = re.match(r"\[key\] (\d)", said)
    return MENU.get(m.group(1)) if m else menu.choose(said).key


def _rating(said: str) -> Optional[int]:
    """A 0-10 rating in a spoken or keyed answer: "about a three", "Maybe a 3.", "[key] 10".

    The last number wins ("I said seven but it was a three"); "out of ten" is the scale,
    not the answer; "oh" is a word here, not zero; "one of the…" / "one more" is no number.
    """
    m = re.match(r"\[key\] (\d+)", said)
    if m:
        n = int(m.group(1))
        return n if 0 <= n <= 10 else None
    s = " ".join(tokens(collapse(said)))
    if meant.no_number(s):
        return None
    t = meant.plain_number(s).split()
    found = None
    for i, w in enumerate(t):
        nxt = t[i + 1] if i + 1 < len(t) else ""
        if t[max(0, i - 2):i] == ["out", "of"]:
            continue
        if w in ("oh", "o") or (w in ("one", "1") and nxt in ("of", "more", "other", "last", "thing", "question", "bit", "time", "second", "moment")):
            continue
        n = int(w) if w.isdigit() else UNITS.get(w)
        if n is not None and 0 <= n <= 10:
            found = n
    return found


_number = _rating

_NEG = r"(?:not|no|wasn't|wasnt|isn't|isnt|didn't|didnt|don't think it (?:was|went))"
_SOFT = r"(?:go |went |been |very |really |that |so |too |all that |any |much |as |at all |particularly |especially )*"
_HEARD = [(re.compile(rx), kind) for rx, kind in [
    # said against the guess: a comparison
    (rf"\b{_NEG} {_SOFT}(?:worse|harder|better|easier)\b", "same"),
    (r"\b(?:worse|harder|tougher)\b|\bnot as (?:good|well|easy)\b", "worse"),
    (rf"\b(?:better|easier)\b|\b{_NEG} (?:nearly |quite |anywhere near )?(?:as|that|so) (?:bad|hard|difficult|badly|scary)\b",
     "better"),
    (r"\b(?:the same|same as|as expected|as i expected|what i expected|as i thought|like i thought|what i thought|"
     r"about right)\b", "same"),
    # said about the call itself: no comparison
    (rf"\b{_NEG} {_SOFT}(?:bad|badly|hard|difficult)\b", "okay"),
    (rf"\b{_NEG} {_SOFT}(?:good|great|fine|okay|ok|well|easy)\b", "hard"),
    (r"\b(?:awful|terrible|horrible|horrid|dreadful|nightmare|disaster|hated|bad|badly)\b", "hard"),
    (r"\b(?:hard|difficult|tough|rough|too much|overwhelming|stressful|scary|a struggle|struggled|gave up|"
     r"(?:can't|cant|can t|cannot) do (?:this|it|that))\b", "hard"),
    (r"\bfine\b", "okay"),
    (r"\b(?:okay|ok|alright|all right)\b", "okay"),
    (r"\b(?:good|great|well|easy)\b", "okay"),
]]


def _felt(said: str) -> Optional[str]:
    """How the caller says the call went: "better" / "same" / "worse" when they compared it with
    what they expected, "okay" / "hard" when they described the call, None when the words say
    neither. Only the kind is used; nothing the caller said is kept."""
    t = " ".join(tokens(collapse(said)))
    for rx, kind in _HEARD:
        if rx.search(t):
            return kind
    return None


# The worry, its answers, and the real call ---------------------------------------------
_SO = {"no": "So that didn't happen.", "partly": "So it partly happened.", "yes": "So it happened."}
_WAS = {"no": "it didn't happen", "partly": "it partly happened", "yes": "it happened"}

_WORRY_WORDS = [
    ("hang_up", re.compile(r"\b(?:hang(?:s|ing)? up|hung up|put (?:the phone|it) down|cut(?:ting|s)? (?:me|us) off|(?:line|phone) (?:\w+ )?(?:goes|go|going|went) dead|the click|they're gone|hang on me)\b")),
    ("name", re.compile(r"\b(?:names?|surname|say(?:ing)? who i am)\b")),
    ("impatient", re.compile(r"\b(?:impatient|patience|annoyed|irritated|frustrated|fed up|cross|rush(?:ed|ing)?|"
                             r"hurr(?:y|ied|ying)|sigh\w*|huff\w*|tut|tutting|short with (?:me|you|us)|snappy|(?:won't|don't|can't be bothered(?: to)?) wait(?:ing)?)\b")),
]
_WORRY_SKIP = re.compile(r"(?:skip|pass|none|nothing|no|nope|not sure|i'm not sure|im not sure|i don't know|"
                         r"(?:i'm |im |i am )?not (?:really |that |too )?worried(?: about anything)?|"
                         r"i dont know|don't know|dont know|no idea|none of (?:them|those|these)|nothing really|"
                         r"not really)(?: (?:thanks|thank you|please|it|that|one|really))*")
_STALL = re.compile(r"(?:(?:um|uh|hmm|well|so|oh|okay|ok) )*(?:let me (?:see|think)|let's see|lets see|i'm thinking|"
                    r"im thinking|thinking|good question|hmm+|that's a good question|i need to think)(?: about (?:it|that))?")
_ORDINAL = {"one": 1, "1": 1, "first": 1, "two": 2, "2": 2, "second": 2, "three": 3, "3": 3, "third": 3}
_LEAD_WORDS = {"um", "uh", "er", "erm", "hmm", "oh", "well", "so", "actually", "i", "think", "guess", "the", "number",
               "option", "maybe", "probably", "that", "please", "it's", "its", "is", "a"}


def _only_a_number(clause: str) -> Optional[str]:
    """"the first one", "no wait three": a clause that is a choice and nothing else."""
    rest = [w for w in tokens(collapse(clause)) if w not in _LEAD_WORDS | {"no", "wait", "sorry", "definitely", "mean", "make", "say", "i'd", "go", "for", "with"}]
    return rest[0] if rest and rest[0] in _ORDINAL and rest[1:] in ([], ["one"]) else None


def _worry(said: str) -> Optional[str]:
    """impatient / name / hang_up / other / skip, or None: no answer in it (a backchannel, a
    number that names none of the three). "other" is all that is kept of words of the caller's
    own: they are never stored and never said back."""
    m = re.match(r"\[key\] (.+)", said)
    if m:
        return "skip" if m.group(1) == "#" else WORRY_KEYS_MAP.get(m.group(1))
    t = [w for w in tokens(collapse(said)) if w not in FILLERS]
    s = " ".join(t)
    if not t or _backchannel(said) or _STALL.fullmatch(s):
        return None
    if meant.asks_back(said, s):
        return None                                            # "Do I have to answer this one?" is no worry
    named = [(m.start(), kind) for kind, rx in _WORRY_WORDS for m in rx.finditer(s) if not meant.ruled_out(kind, s, m.start(), m.end())]
    if named:
        first = {}
        for at, kind in named:
            first.setdefault(kind, at)
        return next(kind for kind, _ in _WORRY_WORDS if kind in first)
    if _WORRY_SKIP.fullmatch(s) or meant.wont_say(s):
        return "skip"
    if meant.thinking(s):
        return None
    picks = [w for w in (_only_a_number(c) for c in re.split(r"[.,;!?]", said)) if w]
    if picks:
        return WORRY_KEYS_MAP[str(_ORDINAL[picks[-1]])]        # "Two. No, wait. Three."
    rest = [w for w in t if w not in _LEAD_WORDS]
    if len(rest) <= 2 and rest and all(w in _ORDINAL or w in ("one",) for w in rest):
        return WORRY_KEYS_MAP[str(_ORDINAL[rest[0]])]          # "two", "number two", "the first one"
    if len(rest) <= 2 and any(w.isdigit() or w in UNITS or w in TENS for w in rest):
        return None                                            # "seven": a number for the other question
    return "other"


# "Hardly." also stands in for "Partly.": the recogniser heard one as the other on a live call (21.12)
_PARTLY = re.compile(r"\b(?:partly|partially|part of it|a bit|a little(?: bit)?|sort of|kind of|kinda|somewhat|"
                     r"slightly|hardly|barely|half|a touch|some of it|in a way|mostly|most of it|not quite|not exactly|"
                     r"not completely|not fully|not all of it|not all$)\b")
_NO_LEAD = re.compile(r"(?:(?:well|actually|so|oh|hmm|um|uh) )*(?:no|nope|nah|never|not at all|not really|"
                      r"i don't think so|i dont think so|not yet)\b")
_DIDNT_LEAD = re.compile(r"(?:(?:well|actually|so|oh|hmm|um|uh) )*(?:they didn't|it didn't|i didn't|didn't|didnt)\b")
_YES_LEAD = re.compile(r"(?:(?:well|actually|so|oh|hmm|um|uh) )*(?:yes|yeah|yep|yup|yea|aye|definitely|absolutely|"
                       r"i think so|i guess so|it did|they did|i did|that happened|it happened)\b")
_PAUSE_VERB = re.compile(r"\b(?:wait|hold|hang|pause|moment|minute|second|sec|break|think|give me)\b")
_NOT_SURE = re.compile(r"\b(?:not sure|don't know|dont know|no idea|can't remember|cant remember)\b")
_NEGATED = re.compile(r"\b(?:didn't|didnt|did not|wasn't|wasnt|weren't|werent|never|not at all)\b")


# The worry in the caller's own telling: "I didn't get my name out" means the name worry happened.
_ABOUT = {"name": re.compile(r"\bname\b"), "impatient": _WORRY_WORDS[2][1], "hang_up": _WORRY_WORDS[0][1]}
_CANT_DO = re.compile(r"\b(?:didn't|didnt|did not|couldn't|couldnt|could not|wasn't|wasnt|weren't|werent|"
                      r"never|not|no)\b")


def _happened(said: str, worry: Optional[str] = None) -> Optional[str]:
    """yes / no / partly for "Did that happen?", or None. Keys in the order the question names
    them: 1 yes, 2 no, 3 partly. A sentence about the worry itself is read against it: for "I
    won't get my name out", "I didn't get my name out" is a yes and "I got my name out" a no."""
    m = re.match(r"\[key\] (.+)", said)
    if m:
        return {"1": "yes", "2": "no", "3": "partly"}.get(m.group(1))
    s = meant.settle(meant.words(said))
    if meant.both(s):
        return "partly"
    if meant.last_word(said):
        return meant.last_word(said)
    if not s or _NOT_SURE.search(s) or meant.asks_back(said, s) or "wouldn't call it" in s:
        return None
    if re.search(r"\bnot (?:at all|even a (?:bit|little))\b|^(?:it )?(?:didn't|never) happen", s):
        return "no"
    if _PARTLY.search(s):
        return "partly"
    if _NO_LEAD.match(s):
        return "no"
    if _YES_LEAD.match(s):
        return "yes"
    if worry in _ABOUT and _ABOUT[worry].search(s):
        near = s if worry == "name" else " ".join(s[:_ABOUT[worry].search(s).start()].split()[-4:])
        negated = bool(_CANT_DO.search(near)) or worry != "name" and bool(re.search(r"\b(?:nobody|no one|didn't|never)\b", near))
        return ("yes" if negated else "no") if worry == "name" else ("no" if negated else "yes")
    if _felt(said) in ("hard", "worse"):
        return None                    # "It didn't go well." is about the call, not the worry
    if _DIDNT_LEAD.match(s) or _NEGATED.search(s):
        return "no"
    if re.search(r"\b(?:it|they|that|she|he) did\b|\bhappened\b", s):
        return "yes"
    return None


def _said_it(said: str) -> Optional[str]:
    """yes / no / partly for "Did you say what you rang for? One yes, two no." (and the real-call
    question at the welcome-back), or None."""
    m = re.match(r"\[key\] (.+)", said)
    if m:
        return {"1": "yes", "2": "no"}.get(m.group(1))
    s = " ".join(w for w in tokens(collapse(said)) if w not in FILLERS)
    if s in ("one", "1"):
        return "yes"
    if s in ("two", "2"):
        return "no"
    return meant.last_word(said) or meant.said_it(meant.settle(s)) or _happened(said)
