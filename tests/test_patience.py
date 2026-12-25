"""Patience that learns inside the call, and Claude's one question about a sentence that stops halfway.

Both only ever add quiet before an answer, and both have a ceiling: a wrong guess costs seconds.
"""
import asyncio
import json
import os
import time

os.environ["TYT_DEV"] = "1"

import pytest
from fastapi.testclient import TestClient

from tyt.normalize import looks_unfinished, stammered
from tyt.server import app
from tyt.session import (FINISHED_S, HALFWAY_S, LEARNED_FINISHED_S, LEARNED_UNMARKED_S, UNMARKED_S, Session)
from tyt.voice import ClaudeVoice

from replay import STEP, run, spoken
from test_answer_time import in_call, partials
from test_loop import TODAY, key, p, said

ASK_NAME = "Can I take your name"


def answered_at(s, evs, t):
    s, out = run(evs, until=t + 20, session=s)
    return next(at for at, line in spoken(out, since=t) if ASK_NAME in line)


def slow_caller():
    """Blocked after "I'd like to", and then said the rest."""
    s, t = in_call()
    s.handle(p("I'd like to"), t)
    s.handle(p("order my repeat prescription."), t + 7)
    assert s.call.stage == "name" and s.slower
    return s, t + 15


# ---------------------------------------------------------------- the words alone
@pytest.mark.parametrize("words", ["And then I have.", "04:30. And then I have", "I'm calling about", "I'd like to know if", "My daughter has",
                                   "There's", "They said they'd", "I was wondering if you", "Could you tell me when"])
def test_a_sentence_cut_inside_is_held(words):
    assert looks_unfinished(words)


@pytest.mark.parametrize("words", ["That's all I have.", "Yes, I have.", "At ten a.m.", "whenever I can.", "There's been a mistake on my account.",
                                   "What is it about?", "Any day.", "I don't know when.", "As soon as you can.", "I'd like to come in before that."])
def test_a_finished_answer_is_not(words):
    assert not looks_unfinished(words)


@pytest.mark.parametrize("words,yes", [("I I need to move it", True), ("m my name", True), ("th the third", True), ("it's it's Sam", True),
                                       ("one one two", False), ("No no", False), ("very very late", False), ("H A R P E R", False),
                                       ("Lloyd L L O Y D", False), ("a table at eight", False), ("I'd like to today", False)])
def test_what_counts_as_a_repeated_sound(words, yes):
    assert stammered(words) is yes


# ------------------------------------------------------------ patience that learns
def test_a_fluent_caller_waits_what_they_waited_before():
    s, t = in_call()
    at = answered_at(s, partials(t, "I need my repeat prescription."), t)
    assert at - t <= FINISHED_S + STEP and not s.slower


def test_after_one_block_the_next_answers_get_longer():
    s, t = slow_caller()
    assert s._settle("It's Sam.") == s._linger("It's Sam.") == LEARNED_FINISHED_S
    assert s._settle("It's Sam") == s._linger("It's Sam") == LEARNED_UNMARKED_S


def test_relay_ending_the_turn_early_does_not_cut_it_short():
    s, t = slow_caller()
    s.handle(p("It's Sam.", last=False), t)
    assert said(s.handle(p("It's Sam."), t + 2.0)) == []            # Relay was sure after 2 s
    assert said(s.tick(t + LEARNED_FINISHED_S - 0.1)) == []
    s.handle(p("Lee.", last=False), t + LEARNED_FINISHED_S - 0.05)  # and the caller went on
    assert said(s.tick(t + LEARNED_FINISHED_S + 1)) == []
    s.handle(p("Lee."), t + 6)
    out = s.tick(t + 12)
    assert "sam lee" in (s.call.name or "").lower() or "date of birth" in " ".join(said(out)).lower()


def test_a_repeated_sound_is_enough():
    s, t = in_call()
    s.handle(p("I I need my prescription", last=False), t)
    assert s.slower and s._settle("I I need my prescription") == LEARNED_UNMARKED_S > UNMARKED_S


def test_yes_no_a_whole_date_and_the_goodbye_stay_quick():
    s, t = slow_caller()
    s.handle(p("Sam Lee."), t)
    assert s.call.stage == "dob" and s._settle("The 3rd of March 1985.") == FINISHED_S and s._linger("The 3rd of March 1985.") == 0
    out = s.handle(p("The 3rd of March 1985."), t + 10)
    assert s.call.stage == "confirm_dob" and said(out)
    assert s._linger("Yes.") == 0 and s._settle("Yes.") is None
    s.handle(p("Yes."), t + 20)
    if s.call.stage == "done":
        assert s._linger("No, that's all, thank you.") == 0


# ------------------------------------------------------- Claude: does it stop halfway?
WORDS = "My back tooth has been throbbing since last night and painkillers"


def test_the_question_is_asked_once_when_the_words_stand_still():
    s, t = in_call()
    s.handle(p(WORDS, last=False), t)
    assert s.ask_halfway(t + 0.1) is None
    question, words = s.ask_halfway(t + 0.5)
    assert words == WORDS and question
    assert s.ask_halfway(t + 0.75) is None


def test_a_yes_holds_the_answer_and_has_a_ceiling():
    s, t = in_call()
    s.handle(p(WORDS, last=False), t)
    s.judged(s.ask_halfway(t + 0.5)[1], True)
    s.handle(p(WORDS + "."), t + 5)                                 # Relay closes the turn
    assert said(s.tick(t + HALFWAY_S - 0.2)) == []
    assert ASK_NAME in " ".join(said(s.tick(t + HALFWAY_S + 0.1)))  # nothing came: answered, before any nudge


def test_a_yes_that_comes_after_relay_has_closed_the_turn_still_counts():
    s, t = in_call()
    s.slower = True
    s.handle(p(WORDS, last=False), t)
    ask = s.ask_halfway(t + 0.5)
    s.handle(p(WORDS + "."), t + 2)
    s.judged(ask[1], True)
    assert said(s.tick(t + LEARNED_UNMARKED_S + 1)) == []


def test_the_rest_of_the_sentence_is_one_turn_with_its_start():
    s, t = in_call()
    s.handle(p(WORDS, last=False), t)
    s.judged(s.ask_halfway(t + 0.5)[1], True)
    s.handle(p(WORDS + "."), t + 5)
    s.handle(p("aren't touching it.", last=False), t + 10)
    out = s.handle(p("aren't touching it."), t + 12) + s.tick(t + 20)
    assert sum(ASK_NAME in x for x in said(out)) == 1
    assert any("painkillers" in r and "touching" in r for r in s.call.requests + [e.get("caller", "") for e in s.floor.log]) or s.call.stage == "name"


def test_a_block_that_only_claude_saw_is_remembered():
    """Phone call of 23.12: 9 s of quiet after "…and the doctor", held on Claude's word. Then "Daniel." was
    answered 2 s in, and "Harper." came too late: the block had not counted as one."""
    s, t = in_call()
    s.handle(p(WORDS, last=False), t)
    s.judged(s.ask_halfway(t + 0.5)[1], True)
    s.handle(p(WORDS + "."), t + 1.3)
    s.handle(p("aren't touching it.", last=False), t + 9.3)
    assert s.slower
    s.handle(p("aren't touching it."), t + 11)
    s.tick(t + 14)
    assert s.call.stage == "name"
    s.handle(p("Daniel.", last=False), t + 20)
    assert said(s.handle(p("Daniel."), t + 22)) == [] and said(s.tick(t + 23)) == []
    s.handle(p("Harper.", last=False), t + 23.5)
    s.handle(p("Harper."), t + 25)
    s.tick(t + 28)
    assert s.call.stage == "dob" and "Daniel Harper" in str(s.call.name)


def test_a_breath_is_not_a_block():
    s, t = in_call()
    s.handle(p(WORDS, last=False), t)
    s.judged(s.ask_halfway(t + 0.5)[1], True)
    s.handle(p(WORDS + "."), t + 1.3)
    s.handle(p("aren't touching it.", last=False), t + 2)
    assert not s.slower


def test_relay_ending_the_turn_before_claude_has_answered():
    """Phone call of 23.12: Relay closed the turn 0.18 s before Claude said "open", and the line spoke into the block."""
    s, t = in_call()
    s.checks_halfway = True
    s.handle(p(WORDS, last=False), t)
    ask = s.ask_halfway(t + 0.5)
    assert said(s.handle(p(WORDS + "."), t + 1.24)) == []
    s.judged(ask[1], True)
    assert said(s.tick(t + HALFWAY_S - 0.2)) == [] and said(s.tick(t + HALFWAY_S + 0.1))


def test_a_no_releases_the_turn_at_once_and_silence_from_claude_never_costs_more_than_the_lines_own_wait():
    for answer in (False, None):
        s, t = in_call()
        s.checks_halfway = True
        s.handle(p("I need my repeat prescription.", last=False), t)
        ask = s.ask_halfway(t + 0.5)
        assert said(s.handle(p("I need my repeat prescription."), t + 1.24)) == []
        if answer is False:
            s.judged(ask[1], False)
            assert ASK_NAME in " ".join(said(s.tick(t + 1.4)))
        else:
            assert said(s.tick(t + FINISHED_S - 0.1)) == [] and ASK_NAME in " ".join(said(s.tick(t + FINISHED_S)))


def test_relay_closing_before_the_question_was_even_asked():
    s, t = in_call()
    s.checks_halfway = True
    s.handle(p(WORDS, last=False), t)
    assert said(s.handle(p(WORDS + "."), t + 0.2)) == []
    s.judged(s.ask_halfway(t + 0.5)[1], True)
    assert said(s.tick(t + 9)) == []


def test_with_nobody_to_ask_relay_is_answered_as_before():
    s, t = in_call()
    s.handle(p("I need my repeat prescription.", last=False), t)
    assert ASK_NAME in " ".join(said(s.handle(p("I need my repeat prescription."), t + 1.24)))


def test_an_old_yes_says_nothing_about_new_words():
    s, t = in_call()
    s.judged("I have a", True)
    assert s._settle("I need my prescription.") == FINISHED_S


def test_what_the_line_already_knows_is_not_asked():
    s, t = in_call()
    for words in ("I'd like to", "Hold on.", "Hi.", "I can't"):
        s.handle(p(words, last=False), t)
        assert s.ask_halfway(t + 1) is None, words
        t += 3
    fresh = Session(today=TODAY)
    fresh.handle({"type": "setup", "callSid": "CA1"}, 0)
    fresh.handle(p("the pharmacy please", last=False), 5)
    assert fresh.ask_halfway(6) is None                             # the coach's menu is not the receptionist


GRAVE = ["I've got chest pains.", "I've got chest pains", "Someone's collapsed.", "I need an ambulance.", "I wish I was dead.", "I want to kill myself"]


@pytest.mark.parametrize("words", GRAVE)
def test_words_that_need_help_are_never_sent_or_kept_waiting(words):
    """The numbers come as fast for a caller who has stopped before, and no model sees these words."""
    fluent, t = in_call()
    slow, t2 = slow_caller()
    for s, at in ((fluent, t), (slow, t2)):
        s.handle(p(words, last=False), at)
        assert s.ask_halfway(at + 1) is None, words
        assert s._linger(words) == 0
        s.checks_halfway = True
        assert s._linger(words) == 0
    fast, slowed = (next(i for i in range(1, 80) if said(s.tick(at + i * 0.25))) for s, at in ((fluent, t), (slow, t2)))
    assert slowed <= fast


# --------------------------------------------------------------- the model and the server
class Fake:
    """Anthropic's client, as far as stops_halfway uses it."""
    def __init__(self, reply):
        self.reply, self.messages = reply, self

    async def create(self, **kw):
        self.sent = kw
        if isinstance(self.reply, Exception):
            raise self.reply
        if self.reply is None:
            await asyncio.sleep(5)
        return type("R", (), {"content": [type("B", (), {"type": "text", "text": self.reply})()]})()


def claude(reply, timeout=0.2):
    import anthropic
    v = ClaudeVoice.__new__(ClaudeVoice)
    v.anthropic, v.client, v.model, v.timeout_s = anthropic, Fake(reply), "m", timeout
    return v


@pytest.mark.parametrize("reply,yes", [("open", True), ("Open.", True), ("whole", False), ("", False), ("open or whole", False), (None, False)])
def test_only_a_plain_open_counts(reply, yes):
    assert asyncio.run(claude(reply).stops_halfway("How can I help?", "I have a.")) is yes


def test_an_api_error_is_a_no():
    import anthropic, httpx
    err = anthropic.APIConnectionError(request=httpx.Request("POST", "https://x"))
    assert asyncio.run(claude(err).stops_halfway("q", "w w")) is False


class Voice:
    """The server's voice: says the scripted line; every sentence stops halfway."""
    def __init__(self, takes):
        self.asked, self.takes = [], takes

    async def say(self, ctx):
        return ctx.line

    async def stops_halfway(self, question, words):
        self.asked.append(words)
        await asyncio.sleep(self.takes)
        return True


@pytest.mark.parametrize("takes,closes", [(0.0, 1.2), (0.9, 0.5)])      # Claude first; Relay first, as on the phone
def test_the_server_asks_and_the_line_waits(monkeypatch, takes, closes):
    voice = Voice(takes)
    monkeypatch.setattr(app.state, "voice", voice, raising=False)
    monkeypatch.setenv("TYT_DISCLOSE", "0")
    with TestClient(app).websocket_connect("/relay") as ws:
        ws.send_text(json.dumps({"type": "setup", "callSid": "CAhalf"}))
        for k in "1#":
            ws.send_text(json.dumps({"type": "dtmf", "digit": k}))
        while "how can I help" not in json.loads(ws.receive_text()).get("token", ""):
            pass
        ws.send_text(json.dumps({"type": "prompt", "voicePrompt": WORDS, "last": False}))
        time.sleep(closes)
        ws.send_text(json.dumps({"type": "prompt", "voicePrompt": WORDS + ".", "last": True}))
        time.sleep(2.6)                                             # past the line's own 2.5 s
        ws.send_text(json.dumps({"type": "dtmf", "digit": "*"}))    # nothing has been said until this key is answered
        assert ASK_NAME not in json.loads(ws.receive_text()).get("token", "")
    # asked once; the question goes out 0.30 to 0.55 s after the words, so at 0.5 the full stop may already be in it
    assert [w.rstrip(".") for w in voice.asked] == [WORDS]
