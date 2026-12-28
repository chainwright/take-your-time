"""What the line says, what the turn trace shows, what the memory keeps and what the log counts
are four accounts of one call. Each was right by itself; these tests hold them to each other."""
from __future__ import annotations

import random
import re
from datetime import timedelta

import pytest

from tyt import memory as mem
from tyt import trace
from tyt.memory import DictStore, Memory
from tyt.receptionist import check_wording
from tyt.session import (ASK_HAPPENED, INTRO, WORRIED, Session)

from test_loop import TODAY, key, p, said

NUM = "+447700900123"


class Line:
    """One call with the trace watching it, driven as the server drives it."""

    def __init__(self, monkeypatch, sid="CAparts", number=NUM, memory=None, today=TODAY):
        monkeypatch.setenv("TYT_TRACE_KEY", "k")
        self.s = Session(today=today, memory=memory)
        self.w, self.t, self.out = trace.watch(self.s), 0.0, []
        self.sid = sid
        self.do({"type": "setup", "callSid": sid, "from": number})

    def _step(self, msg):
        self.w.before(self.t)
        out = self.s.handle(msg, self.t) if msg else self.s.tick(self.t)
        self.w.after(self.t, msg)
        for m in out:
            self.w.sent(m, self.t)
        self.out += out
        return out

    def wait(self, seconds):
        """The server's ticker, four times a second."""
        end, out = self.t + seconds, []
        while self.t < end - 1e-9 and self.s.stage != "over":
            self.t = min(end, self.t + 0.25)
            out += self._step(None)
        return out

    def do(self, msg, after=0.0):
        out = self.wait(after)
        return out + (self._step(msg) if self.s.stage != "over" else [])

    def says(self, words, after=1.0, relay=2.0, final=None):
        """Words arrive, then Relay closes the turn `relay` seconds later."""
        out = self.do(p(words, last=False), after)
        return out + self.do(p(final or words + "."), relay)

    def quiet(self):
        """Until the line has stopped talking."""
        return self.wait(max(0.0, self.s.floor.agent_speaking_until - self.t))

    @property
    def events(self):
        return list(trace.CALLS[self.sid].events)


def stop_said(out):
    return [t for t in said(out) if t.startswith(("You stopped for", "You said it in one go"))]


# ---------------------------------------------------------------- key 0: the seconds said and the seconds shown

def pressed_zero(monkeypatch):
    c = Line(monkeypatch)
    c.do(key("0"), 1)
    c.quiet()
    return c


def bars(c):
    return [e["gap"] for e in c.events if e["k"] == "words" and e.get("gap") and not e.get("est")]


@pytest.mark.parametrize("final", ["The third of March, nineteen.", "The 3rd of March, 19."])
@pytest.mark.parametrize("relay,stop", [(5.0, 12.0), (2.0, 9.0), (3.0, 20.0)])
def test_the_stop_said_aloud_is_the_bar_on_the_trace(monkeypatch, final, relay, stop):
    """The recogniser may write the closed turn another way ("the 3rd" for "the third"). That is
    not the caller speaking again: the stop goes on, and Relay did close the turn in it."""
    c = pressed_zero(monkeypatch)
    c.says("The third of March, nineteen", relay=relay, final=final)
    c.says("Eighty five", after=stop - relay)
    c.quiet()
    (line,) = stop_said(c.says("Yes"))
    assert line.startswith(f"You stopped for {round(max(bars(c)))} seconds. After {round(relay)}, Twilio's Relay")
    assert round(max(bars(c))) == round(stop)


def test_the_line_s_own_talking_is_not_the_caller_s_stop(monkeypatch):
    """A date corrected at the read-back: between the last word and the next came the line's own
    read-back and question. The stop it reports is the one inside the date."""
    c = pressed_zero(monkeypatch)
    c.says("The third of March, nineteen", relay=5.0)
    c.says("Eighty five", after=2.0)                       # a stop of 7 seconds
    c.quiet()
    c.says("No", after=6.0)
    c.quiet()
    assert c.s.call.stage == "dob"
    c.says("The third of March 1986", after=8.0)
    c.quiet()
    (line,) = stop_said(c.says("Yes"))
    assert line.startswith("You stopped for 7 seconds.")


def test_a_missed_date_does_not_make_a_stop_of_the_line_s_question(monkeypatch):
    c = pressed_zero(monkeypatch)
    c.says("The weather is nice")
    c.quiet()
    c.says("The third of March 1985", after=9.0)
    c.quiet()
    (line,) = stop_said(c.says("Yes"))
    assert line.startswith("You said it in one go.")


def test_relay_closing_a_turn_already_answered_does_not_start_a_stop(monkeypatch):
    """The line answers 2.5 s after the last word; Relay's own end of that turn comes later, with
    the same words. The time from there to the caller's next words was called a stop."""
    c = pressed_zero(monkeypatch)
    c.do(p("The weather is nice.", last=False), 1)
    assert "missed part" in " ".join(said(c.wait(3)))
    c.do(p("The weather is nice.", last=True), 1)
    c.quiet()
    c.says("The third of March 1985", after=9.0)
    c.quiet()
    (line,) = stop_said(c.says("Yes"))
    assert line.startswith("You said it in one go.")


@pytest.mark.parametrize("relay", [2.0, 3.5, 4.5, 5.0])
def test_the_bar_runs_from_the_last_word_when_relay_closed_a_turn_the_line_still_waited_on(monkeypatch, relay):
    """"The third of March nineteen nineteen": the line waits for the rest of the year though Relay
    has closed the turn. The page counted that pause from the close, seconds short."""
    c = pressed_zero(monkeypatch)
    c.says("The third of March nineteen nineteen", relay=relay)       # and the line has not read 1919 back
    assert c.s.floor.buffer and c.s.call.stage == "dob"
    c.says("Eighty five", after=8.0 - relay)
    assert bars(c)[-1] == pytest.approx(8.0, abs=0.01)
    c.quiet()
    (line,) = stop_said(c.says("Yes"))
    assert line.startswith(f"You stopped for 8 seconds. After {max(1, round(relay))}, Twilio's Relay")


def test_a_wait_the_caller_asked_for_is_not_a_stop_inside_the_date(monkeypatch):
    c = pressed_zero(monkeypatch)
    c.says("Hold on a second", relay=3.0)
    c.says("The third of March, nineteen", after=12.0)
    c.says("Eighty five", after=4.0)                       # a stop of 6 seconds
    c.quiet()
    (line,) = stop_said(c.says("Yes"))
    assert line.startswith("You stopped for 6 seconds. After 2, Twilio's Relay")


# ---------------------------------------------------------------- the real call: one is one

def told_yes(memory, day):
    s = Session(today=TODAY + timedelta(days=day), memory=memory)
    s.handle({"type": "setup", "callSid": f"CA{day}", "from": NUM}, 0)
    return s, said(s.handle(key("1"), 30))[0]


def test_one_real_call_is_not_counted_twice():
    """Asked about the same practice on every call, a caller truly answers yes every time, and
    heard "That's the second real call you've told me about" of one call."""
    m = Memory(DictStore(), "s")
    m.keep(NUM, TODAY, "pharmacy", None, None, "better", 1, worry="impatient", sure=7, happened="no")
    s, line = told_yes(m, 1)
    assert line.startswith(mem.REAL_YES + " ") and "told me about" not in line
    s, line = told_yes(m, 3)                               # rings again; nothing was kept in between
    assert mem.REAL_ASK not in s.intro() and mem.FORGET_HINT in s.intro() and INTRO.partition(". ")[2] in s.intro()
    assert s.scenario_key == "pharmacy" and s.stage == "worry"          # one is the menu's one
    assert m.recall(NUM, TODAY)["reals"] == 1
    # a new practice, kept: now there may be a new real call to tell of
    m.keep(NUM, TODAY + timedelta(days=4), "pharmacy", None, None, "same", 2, worry="impatient", sure=5,
           happened="partly", reals=1)
    s, line = told_yes(m, 5)
    assert "That's the second real call you've told me about." in line
    assert m.recall(NUM, TODAY)["reals"] == 2


def test_not_yet_is_asked_again_and_a_record_from_before_still_reads():
    m = Memory(DictStore(), "s")
    m.keep(NUM, TODAY, "pharmacy", None, None, "better", 1, worry="name", sure=4, happened="no")
    s = Session(today=TODAY, memory=m)
    s.handle({"type": "setup", "callSid": "CA1", "from": NUM}, 0)
    s.handle(key("2"), 30)
    s = Session(today=TODAY, memory=m)
    s.handle({"type": "setup", "callSid": "CA2", "from": NUM}, 0)
    assert s.stage == "real_call"
    k = m.key(NUM)
    m.store.data[k]["reals"] = 1                           # as kept before today: a count and no mark
    assert mem.asks(m.recall(NUM, TODAY))
    m.store.data[k]["told"] = "yes"                        # not a mark the line writes
    assert m.recall(NUM, TODAY) is None


# ---------------------------------------------------------------- the debrief, the record and the next welcome

def practise(c, worry="1", sure="7", request=None, no_first=False, stay=True):
    c.do(key("1"), 1)
    c.do(key(worry), 6)
    if worry != "#":
        c.do(key(sure), 4)
        c.wait(2)
    if c.s.stage == "disclose_offer":
        c.quiet()
        c.wait(4)
    one_call(c, request, no_first, stay)


def one_call(c, request=None, no_first=False, stay=True):
    c.quiet()
    c.says("I'd like to order my repeat prescription")
    c.quiet()
    c.says("Sam Lee")
    c.quiet()
    c.says("The third of March 1985")
    c.quiet()
    if no_first:
        c.says("No, it's 1986")
        c.quiet()
    c.says("Yes")
    c.quiet()
    if request:
        c.says(request)
        c.quiet()
    c.says("No, that's all, thank you")
    if stay:
        c.quiet()


@pytest.mark.parametrize("worry", ["1", "2", "3"])
@pytest.mark.parametrize("happened,words", [("1", "it happened"), ("2", "it didn't happen"), ("3", "it partly happened")])
def test_the_next_welcome_says_what_this_debrief_said(monkeypatch, worry, happened, words):
    m = Memory(DictStore(), "s")
    c = Line(monkeypatch, memory=m)
    practise(c, worry=worry)
    fear = WORRIED[c.s.worry]
    assert f"You were 7 out of ten sure {fear}. {ASK_HAPPENED}" in " ".join(said(c.out))
    c.do(key(happened), 1)
    c.quiet()
    reflect = " ".join(said(c.do(key("1"), 1)))                         # yes, they said what they rang for
    assert words.replace("it ", "") in reflect
    c.quiet()
    c.says("No thanks")
    c.quiet()
    assert mem.KEPT in said(c.do(key("1"), 1))[0]
    nxt = Line(monkeypatch, sid="CAnext", memory=m).s.intro()
    assert f"Last time you were 7 sure {fear}, and {words}." in nxt


# ---------------------------------------------------------------- the log: the whole phone call, not its last part

def test_the_log_counts_both_practice_calls(monkeypatch):
    c = Line(monkeypatch)
    practise(c, request="Can it be delivered", no_first=True)
    c.do(key("2"), 1)
    c.quiet()
    c.do(key("1"), 1)
    c.quiet()
    first = c.s.counts()
    assert (first["requests"], first["readback_corrections"], first["levels_done"]) == (1, 1, 1)
    c.do(key("1"), 1)                                                   # the busier receptionist
    c.quiet()
    c.do(key("*"), 2)                                                   # stopped before a word of it
    done = c.s.counts()
    assert (done["requests"], done["readback_corrections"], done["levels_done"]) == (1, 1, 1)
    assert done["completed"] and done["ended"] == "star"


@pytest.mark.parametrize("worry", ["1", "#"])                          # with the worry's question, and with 0 to 10
@pytest.mark.parametrize("words", ["Actually, one more thing", "Wait, one other thing", "One last question"])
def test_a_goodbye_taken_back_takes_the_finished_call_back_everywhere(monkeypatch, words, worry):
    c = Line(monkeypatch)
    practise(c, worry=worry, stay=False)
    assert c.s.counts()["completed"] and c.s.counts()["levels_done"] == 1
    c.says(words, after=0.5)
    assert c.s.stage == "call"
    assert not c.s.counts()["completed"] and c.s.counts()["levels_done"] == 0


def test_a_call_the_line_ended_for_time_is_not_logged_as_hung_up(monkeypatch):
    c = Line(monkeypatch)
    (hung_up, _) = c.s.counts()["ended"], c.do(key("1"), 1)
    c.s.time_up(c.t)
    assert hung_up == "" and c.s.counts()["ended"] == "time" and c.s.handoff()["ended"] == "time"


# ---------------------------------------------------------------- any call at all

TURNS = ["I'd like to order my", "repeat prescription", "Sam Lee", "The third of March, nineteen", "eighty five", "Yes",
         "No, it's 1986", "Can it be delivered", "No, that's all, thank you", "Sorry, what was that?", "Hold on a second",
         "I can't do this", "Um", "partly", "it was fine", "about a three", "My name is", "the 3rd of March 1985", "No",
         "Has the gas man been in?", "Hello?", "That's it.", "Are you there?", "Is it far to walk to?", "I need an appointment for"]
KEYS = list("0123456789#*") + list("1112#")


def wander(monkeypatch, seed):
    rnd = random.Random(seed)
    c = Line(monkeypatch, sid=f"CA{seed}", number=rnd.choice([NUM, "+12125550100"]), memory=Memory(DictStore(), "s"))
    for _ in range(rnd.randint(8, 40)):
        if c.s.stage == "over":
            break
        if rnd.random() < 0.6:
            c.quiet()
        if c.s.stage in ("menu", "worry", "predict", "happened", "said_it", "remember", "offer_level") or rnd.random() < 0.15:
            keys = [k for k in KEYS if k != "*"] if rnd.random() < 0.9 else KEYS
            c.do(key(rnd.choice(keys)), rnd.uniform(0.3, 6))
        elif c.s.stage == "call" and rnd.random() < 0.7:                # a caller who is getting on with it
            words = {"reason": "I'd like to order my repeat prescription", "name": "Sam Lee",
                     "dob": rnd.choice(["The third of March 1985", "The third of March, nineteen"]),
                     "confirm_dob": rnd.choice(["Yes", "No, it's 1986"]),
                     "done": rnd.choice(["No, that's all, thank you", "Can it be delivered", "Has the gas man been in?"])}.get(c.s.call.stage, "Thursday")
            c.says(words, after=rnd.uniform(0.3, 9), relay=rnd.uniform(0.7, 5))
        else:
            c.says(rnd.choice(TURNS), after=rnd.uniform(0.3, 18), relay=rnd.uniform(0.7, 5))
    return c


@pytest.mark.parametrize("seed", range(60))
def test_four_accounts_of_a_wandering_call(monkeypatch, seed):
    c = wander(monkeypatch, seed)
    s, ev = c.s, c.events
    lines, log = said(c.out), s.counts()
    assert not c.w.failed
    # the page shows every line the caller heard, word for word, and no other
    shown = [e["text"] for e in ev if e["k"] == "said" and not e.get("welcome")]
    assert shown == [trace._clip(t) for t in lines]
    # held turns and quiet prompts: the page's rows and the log's number
    assert sum(e["k"] == "decide" and e["verdict"] == "held" for e in ev) == log["held_turns"]
    # requests noted, as heard (a line asked for again is the same request)
    noted = sum(t.startswith(("You asked: ", "Noted: ", "Of course. I've noted that")) for t in lines)      # the last: noted, and not said back
    repeated = any("what was that" in e.get("caller", "") or "Hello?" in e.get("caller", "") for e in s.transcript) or s.stepped_out or s._went_on_at
    assert noted == log["requests"] or (repeated and noted > log["requests"])
    # finished practice calls, as announced
    ends = sum(t.startswith("That's the end of the") for t in lines)
    assert log["completed"] == (s.calls_done >= 1) and s.calls_done <= ends
    # whatever is kept is what was answered here
    for rec in s.memory.store.data.values():
        assert rec["worry"] == s.worry and rec["felt"] == s.felts[-1] and mem.KEPT in " ".join(lines)
    assert (mem.KEPT in " ".join(lines)) == bool(s.memory.store.data)
    # the seconds said after key 0 are a bar on the page
    for t in stop_said(c.out):
        m = re.match(r"You stopped for (\d+) seconds", t)
        assert m is None or any(abs(b - int(m[1])) <= 0.51 for b in bars(c)), (t, bars(c))
    assert not any(check_wording(t) for t in lines)
