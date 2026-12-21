"""Dead air after the caller's turn: the receptionist's wording is asked for early.

Self-call of 20.12 (tests/fixtures/selfcall4_*): ten of eleven wording requests ran into the
2.5 s timeout, so 2.5 s of silence was added to every reply before the scripted line came
anyway. Off the Mac (selfcall5) a request takes 0.5-0.8 s, still added after the turn.
Three things are tested here, on the recorded events:
  1. the session can say what it will answer once the caller's words have stopped moving,
     seconds before Relay ends the turn (Session.foresee), without changing anything;
  2. the wording asked for then is the one spoken at the end of the turn, and a request that
     takes longer than the budget is replaced by the scripted line at once (voice.Ahead);
  3. the connection is opened before the first line needs it and kept between turns.
No request leaves the machine in these tests: the voice is a stand-in.
"""
import asyncio
import copy
import json
import os
import time
from datetime import date

os.environ["TYT_DEV"] = "1"

import pytest
from fastapi.testclient import TestClient

from tests import replay
from tyt import server
from tyt.server import app
from tyt.session import AHEAD_S, Session
from tyt.voice import Ahead, ClaudeVoice, Ctx

TODAY = date(2026, 12, 20)


def key(ctx: dict):
    return (ctx["line"], ctx["must_keep"], ctx["place"], ctx["manner"])


def foreseen(name: str, keep=None):
    """Replay a recorded call; at every tick ask the session what it would answer.
    -> [(seconds the wording was known before it was needed, the line)] per voiced reply,
       and the session. `keep` collects every (second, outbound message)."""
    evs = sorted(replay.inbound(name), key=lambda e: e["t"])
    s = Session(today=TODAY)
    asked, leads, now, i = [], [], 0.0, 0
    end = evs[-1]["t"] + 0.25

    def out(msgs, at):
        for m in msgs:
            if keep is not None:
                keep.append((at, copy.deepcopy(m)))
            if "_voice" in m:
                early = [t for t, c in asked if key(c) == key(m["_voice"])
                         and " ".join(c["caller"].lower().split()) == " ".join(m["_voice"]["caller"].lower().split())]
                leads.append((round(at - early[-1], 2) if early else None, m["_voice"]["line"]))
                asked.clear()

    while now <= end and s.stage != "over":
        while i < len(evs) and evs[i]["t"] <= now + 1e-9:
            out(s.handle(replay.to_message(evs[i]), evs[i]["t"]), evs[i]["t"])
            i += 1
        out(s.tick(now), now)
        ctx = s.foresee(now)
        if ctx:
            asked.append((now, ctx))
        now = round(now + 0.25, 2)
    return leads, s


# 1. the session knows its answer before the turn has ended --------------------

def test_the_answer_is_known_before_the_turn_ends_on_the_recorded_call():
    leads, _ = foreseen("selfcall5_ecaf12.jsonl")
    spoken = [l for l in leads if l[0] is not None]
    assert len(leads) >= 6
    # every reply to something the caller said was known ahead; only the pick-up after a key
    # or a one-word final without partials can come unannounced
    assert len(spoken) >= len(leads) - 1, leads
    # 0.5-0.8 s is what a request took on that call: the wording is ready when the turn ends
    assert min(l[0] for l in spoken) >= 1.0, leads


def test_the_answer_is_known_ahead_on_the_call_where_every_request_timed_out():
    for leg in ("selfcall4_59147e.jsonl", "selfcall4_07e51c.jsonl"):
        leads, _ = foreseen(leg)
        spoken = sorted(l[0] for l in leads if l[0] is not None)
        # only "house?", which reached us as one final with no partial before it, comes unannounced
        assert len(spoken) >= len(leads) - 1, leads
        # after "Is that right?" Relay waits 0.7 s, not 2: there the head start is 0.6 s,
        # so a 0.5-0.8 s request adds at most 0.2 s; everywhere else it is 1.2 s or more
        assert spoken[0] >= 0.5 and spoken[1] >= 1.2, leads


def state(s: Session) -> str:
    """Everything the session and its floor hold, except the functions they point to."""
    own = {k: v for k, v in vars(s).items() if k not in ("floor", "_foreseen")}
    floor = {k: v for k, v in vars(s.floor).items() if not callable(v)}
    return repr((own, floor))


def in_call(first="Hi, I'd like to order my repeat prescription, please."):
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1"}, 0.0)
    s.handle({"type": "dtmf", "digit": "1"}, 16.0)
    s.handle({"type": "dtmf", "digit": "1"}, 18.0)        # the worry: they'll get impatient
    s.handle({"type": "dtmf", "digit": "4"}, 20.0)        # how sure
    s.handle({"type": "prompt", "voicePrompt": first, "last": True}, 30.0)
    return s


def test_foresee_gives_the_line_the_turn_will_get():
    s = in_call()
    s.handle({"type": "prompt", "voicePrompt": "My name is Daniel Harper.", "last": False}, 40.0)
    assert s.foresee(40.0 + AHEAD_S / 2) is None           # the words may still be moving
    ctx = s.foresee(40.0 + AHEAD_S)
    out = s.handle({"type": "prompt", "voicePrompt": "My name is Daniel Harper.", "last": True}, 42.1)
    assert ctx == out[-1]["_voice"]
    assert ctx["caller"] == "My name is Daniel Harper."


def test_foresee_changes_nothing():
    s = in_call()
    s.handle({"type": "prompt", "voicePrompt": "My name is Daniel Harper.", "last": False}, 40.0)
    before = state(s)
    assert s.foresee(40.5)
    assert state(s) == before                                 # all it remembers is that it has answered
    assert s.summary() == copy.deepcopy(s).summary() and s.floor.aside.__self__ is s
    assert copy.deepcopy(s).floor.aside.__self__ is not s     # a copy asks itself, not the live call


def test_foresee_asks_once_for_words_that_stand_still():
    s = in_call()
    s.handle({"type": "prompt", "voicePrompt": "My name is Daniel Harper.", "last": False}, 40.0)
    assert s.foresee(40.5)
    assert s.foresee(40.75) is None and s.foresee(41.0) is None
    # the same words in a later turn are a new question to answer
    s.handle({"type": "prompt", "voicePrompt": "My name is Daniel Harper.", "last": True}, 42.0)
    s.handle({"type": "prompt", "voicePrompt": "My name is Daniel Harper.", "last": False}, 50.0)
    assert s.foresee(50.5)


def test_nothing_is_asked_for_a_block_in_the_middle_of_a_sentence():
    s = in_call()
    for t, words in ((40.0, "My name is"), (40.4, "My name is D"), (47.0, "I'd like it delivered to")):
        s.handle({"type": "prompt", "voicePrompt": words, "last": False}, t)
        assert s.foresee(t + 0.5) is None, words
        assert s.foresee(t + 3.0) is None, words


def test_words_that_moved_on_are_asked_again():
    s = in_call()
    s.handle({"type": "prompt", "voicePrompt": "Can it be delivered", "last": False}, 40.0)
    a = s.foresee(40.5)
    s.handle({"type": "prompt", "voicePrompt": "Can it be delivered to my house?", "last": False}, 43.0)
    b = s.foresee(43.5)
    assert a and b and a["caller"] != b["caller"]


def test_foresee_knows_the_answer_to_a_bare_no_that_is_still_waiting():
    s = in_call()
    s.handle({"type": "prompt", "voicePrompt": "My name is Daniel Harper.", "last": True}, 40.0)
    s.handle({"type": "prompt", "voicePrompt": "The 3rd of March 1985.", "last": True}, 50.0)
    s.handle({"type": "prompt", "voicePrompt": "Yes.", "last": True}, 56.0)
    s.handle({"type": "prompt", "voicePrompt": "No.", "last": False}, 70.0)
    early = s.foresee(70.5)                                   # the goodbye, if nothing follows
    assert early and early["line"].endswith("Have a good day.")
    assert s.handle({"type": "prompt", "voicePrompt": "No.", "last": True}, 70.7) == []   # still time for "actually..."
    assert s.floor.pending
    later, t = [], 70.75
    while not later and t < 80:
        later = s.tick(t)
        t += 0.25
    assert [m["_voice"] for m in later if "_voice" in m] == [early]


def test_foresee_follows_a_no_that_goes_on():
    s = in_call()
    s.handle({"type": "prompt", "voicePrompt": "My name is Daniel Harper.", "last": True}, 40.0)
    s.handle({"type": "prompt", "voicePrompt": "The 3rd of March 1985.", "last": True}, 50.0)
    s.handle({"type": "prompt", "voicePrompt": "Yes.", "last": True}, 56.0)
    s.handle({"type": "prompt", "voicePrompt": "No.", "last": False}, 70.0)
    bye = s.foresee(70.5)
    s.handle({"type": "prompt", "voicePrompt": "No. Actually, can it be delivered to my house?", "last": False}, 72.5)
    more = s.foresee(73.0)
    out = s.handle({"type": "prompt", "voicePrompt": "No. Actually, can it be delivered to my house?", "last": True}, 74.6)
    assert bye["line"] != more["line"] and out[-1]["_voice"] == more
    assert "Have a good day" not in out[-1]["token"]


def test_looking_ahead_changes_no_word_of_a_recorded_call():
    for leg in ("selfcall5_ecaf12.jsonl", "selfcall4_59147e.jsonl", "selfcall4_07e51c.jsonl"):
        evs = replay.inbound(leg)
        plain, out = replay.run(evs)
        looked, s = foreseen(leg, keep=(seen := []))
        assert [(t, m) for t, m in out] == seen, leg
        assert plain.summary() == s.summary() and plain.diagnostics() == s.diagnostics()


# 2. the early request is the one that is spoken; a late one never holds the line ----

class Slow:
    """A stand-in for the wording service: answers after `s` seconds, counts its calls."""
    def __init__(self, s=0.0, fail=None):
        self.s, self.fail, self.calls, self.cancelled = s, fail, [], 0

    async def say(self, ctx):
        self.calls.append(ctx.caller)
        try:
            await asyncio.sleep(self.s)
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        if self.fail:
            raise self.fail
        return f"Reworded: {ctx.line}"


C = Ctx(line="And your date of birth?", caller="My name is Daniel Harper.", place="Riverside Pharmacy")


def run(coro):
    return asyncio.run(coro)


def test_a_reply_asked_for_early_is_ready_when_the_turn_ends():
    async def go():
        v = Slow(0.05)
        a = Ahead(v, budget_s=0.5)
        assert a.start(C) is True
        assert a.start(C) is False                            # the same words: one request
        await asyncio.sleep(0.1)
        t0 = time.monotonic()
        said = await a.say(Ctx(**{**C.__dict__, "caller": "My name is Daniel Harper"}))   # Relay's final, punctuated differently
        return said, time.monotonic() - t0, v, a
    said, waited, v, a = run(go())
    assert said == "Reworded: And your date of birth?"
    assert waited < 0.05 and len(v.calls) == 1
    assert a.last == {"ahead": True, "late": False} and a.counts()["used"] == 1


def test_a_request_still_running_is_waited_for_only_to_its_budget():
    async def go():
        v = Slow(0.2)
        a = Ahead(v, budget_s=0.5)
        a.start(C)
        await asyncio.sleep(0.1)
        t0 = time.monotonic()
        said = await a.say(C)
        return said, time.monotonic() - t0, v
    said, waited, v = run(go())
    assert said.startswith("Reworded") and 0.05 < waited < 0.2 and len(v.calls) == 1


def test_a_late_request_gives_way_to_the_scripted_line_at_once():
    async def go():
        v = Slow(5.0)
        a = Ahead(v, budget_s=0.3)
        a.start(C)
        await asyncio.sleep(0.4)                              # already over its budget when the turn ends
        t0 = time.monotonic()
        said = await a.say(C)
        waited = time.monotonic() - t0
        await asyncio.sleep(0.01)
        return said, waited, v.cancelled, a
    said, waited, cancelled, a = run(go())
    assert said == C.line and waited < 0.05
    assert a.last == {"ahead": True, "late": True} and a.counts()["late"] == 1
    assert cancelled == 0          # left to finish: a cancelled request would close the connection


def test_without_an_early_request_the_caller_waits_no_longer_than_the_budget():
    async def go():
        v = Slow(5.0)
        a = Ahead(v, budget_s=0.2)
        t0 = time.monotonic()
        said = await a.say(C)
        return said, time.monotonic() - t0, a
    said, waited, a = run(go())
    assert said == C.line and 0.18 < waited < 0.35
    assert a.last == {"ahead": False, "late": True}


def test_a_quick_answer_is_used_without_an_early_request():
    async def go():
        a = Ahead(Slow(0.02), budget_s=0.5)
        return await a.say(C), a
    said, a = run(go())
    assert said.startswith("Reworded") and a.last == {"ahead": False, "late": False}


def test_an_early_request_for_other_words_is_dropped():
    async def go():
        v = Slow(0.05)
        a = Ahead(v, budget_s=0.5)
        a.start(Ctx(line="And your date of birth?", caller="My name is", place="Riverside Pharmacy"))
        await asyncio.sleep(0.01)
        a.start(C)                                            # the caller went on: new words, new request
        await asyncio.sleep(0)
        left = len(a._unwanted)
        other = Ctx(line="Sorry, what was the name?", caller="Mm", place="Riverside Pharmacy")
        said = await a.say(other)                             # the turn got a different line altogether
        await asyncio.sleep(0.1)
        return said, v, left, len(a._unwanted)
    said, v, left, after = run(go())
    assert said == "Reworded: Sorry, what was the name?"
    assert v.calls == ["My name is", "My name is Daniel Harper.", "Mm"]
    assert v.cancelled == 0 and left >= 1 and after == 0     # the unwanted ones finish and are forgotten


def test_nothing_is_left_running_when_the_call_ends():
    async def go():
        v = Slow(5.0)
        a = Ahead(v, budget_s=0.05)
        a.start(C)
        await asyncio.sleep(0.01)
        a.start(Ctx(line="L", caller="other words"))
        await a.say(Ctx(line="L", caller="other words"))      # late: left running
        a.start(C)
        await asyncio.sleep(0.01)
        a.close()
        await asyncio.sleep(0.01)
        return v
    v = run(go())
    assert len(v.calls) == 3 and v.cancelled == 3


def test_a_failing_voice_never_takes_the_line_down():
    async def go():
        a = Ahead(Slow(0.0, fail=RuntimeError("boom")), budget_s=0.5)
        a.start(C)
        await asyncio.sleep(0.01)
        one = await a.say(C)
        two = await a.say(C)
        return one, two
    assert run(go()) == (C.line, C.line)


def test_early_requests_per_call_have_a_ceiling():
    async def go():
        v = Slow(0.0)
        a = Ahead(v, budget_s=0.5, cap=3)
        started = [a.start(Ctx(line="L", caller=f"words {i}")) for i in range(6)]
        said = await a.say(Ctx(line="L", caller="words 5"))   # the turn itself is always asked
        a.close()
        return started, said, a.counts()
    started, said, counts = run(go())
    assert started == [True, True, True, False, False, False]
    assert said == "Reworded: L" and counts["asked_early"] == 3


# 3. the connection is opened before the first line and kept between turns ---------

class FakeModels:
    def __init__(self, fail=None):
        self.calls, self.fail = [], fail

    async def list(self, **kw):
        self.calls.append(kw)
        if self.fail:
            raise self.fail
        return []


def test_the_connection_is_kept_open_between_turns(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    v = ClaudeVoice(timeout_s=4.0)
    pool = v.client._client._transport._pool
    # the SDK's default drops an idle connection after 5 s; the turns of a call are further apart
    assert pool._keepalive_expiry >= 60
    assert v.client.timeout == 4.0 and v.client.max_retries == 0


def test_warm_up_is_a_free_request_and_never_raises(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    v = ClaudeVoice()

    class Client:
        models = FakeModels()
    v.client = Client()
    assert run(v.warm()) is True and Client.models.calls == [{"limit": 1}]
    Client.models = FakeModels(fail=RuntimeError("no network"))
    assert run(v.warm()) is False


# the server: one early request per standing turn, the budget in force, warm-up at setup ---

class LineVoice(Slow):
    def __init__(self, s=0.0):
        super().__init__(s)
        self.warmed = 0

    async def warm(self):
        self.warmed += 1
        return True


def start_call(ws):
    ws.send_text(json.dumps({"type": "setup", "callSid": "CA1"}))
    ws.send_text(json.dumps({"type": "dtmf", "digit": "1"}))
    ws.receive_text()                                     # the worry question
    ws.send_text(json.dumps({"type": "dtmf", "digit": "1"}))
    ws.receive_text()                                     # how sure
    ws.send_text(json.dumps({"type": "dtmf", "digit": "4"}))
    return [json.loads(ws.receive_text()) for _ in range(3)]


def test_server_asks_early_and_answers_the_moment_the_turn_ends(monkeypatch):
    v = LineVoice(0.2)
    monkeypatch.setattr(app.state, "voice", v, raising=False)
    monkeypatch.setenv("PUBLIC_HOST", "tyt.test")
    with TestClient(app).websocket_connect("/relay") as ws:
        first = start_call(ws)
        assert first[-1]["token"] == "Riverside Pharmacy, how can I help?" and v.warmed == 1
        said = "Hi, I'd like to order my repeat prescription, please."
        ws.send_text(json.dumps({"type": "prompt", "voicePrompt": said, "last": False}))
        time.sleep(1.2)                                       # the caller has stopped; Relay is still deciding
        assert v.calls == [said]                              # asked once, before the turn ended
        t0 = time.monotonic()
        ws.send_text(json.dumps({"type": "prompt", "voicePrompt": said, "last": True}))
        m = json.loads(ws.receive_text())
        waited = time.monotonic() - t0
        ws.send_text(json.dumps({"type": "dtmf", "digit": "*"}))
    assert m["token"] == "Reworded: Sure. Can I take your name, please?" and v.calls == [said]
    assert waited < 0.15, waited


def test_server_says_the_scripted_line_when_the_voice_is_late(monkeypatch):
    v = LineVoice(5.0)
    monkeypatch.setattr(app.state, "voice", v, raising=False)
    monkeypatch.setenv("TYT_VOICE_BUDGET_S", "0.3")
    with TestClient(app).websocket_connect("/relay") as ws:
        start_call(ws)
        t0 = time.monotonic()
        ws.send_text(json.dumps({"type": "prompt", "voicePrompt": "My repeat prescription, please.", "last": True}))
        m = json.loads(ws.receive_text())
        waited = time.monotonic() - t0
        ws.send_text(json.dumps({"type": "dtmf", "digit": "*"}))
    assert m["type"] == "text" and m["token"] == "Sure. Can I take your name, please?"
    assert 0.25 < waited < 0.6, waited


def test_the_budget_is_shorter_than_the_old_timeout_and_longer_than_a_measured_reply(monkeypatch):
    monkeypatch.delenv("TYT_VOICE_BUDGET_S", raising=False)
    # selfcall5: twelve requests, 478-773 ms
    assert 0.773 * 1.5 <= server.voice_budget() < 2.5
    monkeypatch.setenv("TYT_VOICE_BUDGET_S", "nonsense")
    assert server.voice_budget() == server.VOICE_BUDGET_S
    monkeypatch.setenv("TYT_VOICE_BUDGET_S", "0.5")
    assert server.voice_budget() == 0.5


def test_no_caller_words_in_the_early_request_log(monkeypatch, tmp_path):
    v = LineVoice(0.05)
    log = tmp_path / "bench.jsonl"
    monkeypatch.setattr(app.state, "voice", v, raising=False)
    monkeypatch.setattr(server, "BENCH_LOG", str(log))
    monkeypatch.setattr(server, "BENCH_TEXT", False)
    with TestClient(app).websocket_connect("/relay") as ws:
        start_call(ws)
        ws.send_text(json.dumps({"type": "prompt", "voicePrompt": "My name is Daniel Harper.", "last": False}))
        time.sleep(0.9)
        ws.send_text(json.dumps({"type": "prompt", "voicePrompt": "My name is Daniel Harper.", "last": True}))
        ws.receive_text()
        ws.send_text(json.dumps({"type": "dtmf", "digit": "*"}))
    text = log.read_text()
    rows = [json.loads(l) for l in text.splitlines()]
    assert "Daniel" not in text and "Harper" not in text
    assert any(r.get("ahead") == "asked" for r in rows)
    assert any(r.get("ahead") is True and r.get("late") is False for r in rows if "voiced" in r)
