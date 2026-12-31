"""The live turn trace: off without its key, 404 for anyone without it, and never in the call's way."""
import asyncio
import json
import logging
import os
import time

os.environ["TYT_DEV"] = "1"
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import tyt.server as srv  # noqa: E402
from tyt import trace  # noqa: E402

KEY = "k3y-for-tests"
NUMBER = "+15125550147"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(srv, "line_voices", lambda: [])
    # a test file that ran before this one may have loaded the server with a real voice and no key
    monkeypatch.setattr(srv.app.state, "voice", None, raising=False)
    trace.CALLS.clear()
    yield
    trace.CALLS.clear()


def _call(c, sid="CAtrace1"):
    """A pharmacy call: a stammered reason closed by Relay, a name Relay closes too early, then star.
    -> what the line sent, in order (type, token)."""
    out = []
    with c.websocket_connect("/relay") as ws:
        send = lambda m: ws.send_text(json.dumps(m))  # noqa: E731
        prompt = lambda t, last: send({"type": "prompt", "voicePrompt": t, "last": last})  # noqa: E731
        send({"type": "setup", "callSid": sid, "from": NUMBER})
        send({"type": "dtmf", "digit": "1"})
        send({"type": "dtmf", "digit": "1"})     # the worry: they'll get impatient
        send({"type": "dtmf", "digit": "4"})     # how sure
        time.sleep(0.2)
        prompt("I need", False)
        time.sleep(0.35)
        prompt("I need to book an appointment", False)
        time.sleep(0.2)
        prompt("I need to book an appointment.", True)
        time.sleep(0.1)
        prompt("My name is.", True)
        time.sleep(0.1)
        send({"type": "dtmf", "digit": "*"})
        while not out or out[-1][0] != "end":
            m = json.loads(ws.receive_text())
            out.append((m["type"], m.get("token")))
    return out                       # leaving the block waits for the relay to finish, trace included


def _events(c, sid):
    r = c.get(f"/trace/events?k={KEY}&call={sid}")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    return [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]


# ---------------------------------------------------------------- the key

def test_off_without_the_key_is_404(monkeypatch):
    monkeypatch.delenv("TYT_TRACE_KEY", raising=False)
    c = TestClient(srv.app)
    for url in ("/trace", "/trace?k=", "/trace?k=anything", "/trace/events?k=&call=latest"):
        assert c.get(url).status_code == 404


def test_wrong_key_is_404(monkeypatch):
    monkeypatch.setenv("TYT_TRACE_KEY", KEY)
    c = TestClient(srv.app)
    for url in ("/trace", "/trace?k=wrong", f"/trace?k={KEY}x", "/trace/events?k=wrong&call=latest",
                f"/trace/events?k={KEY[:-1]}"):
        r = c.get(url)
        assert r.status_code == 404 and "trace" not in r.text.lower()


def test_right_key_serves_the_page(monkeypatch):
    monkeypatch.setenv("TYT_TRACE_KEY", KEY)
    r = TestClient(srv.app).get(f"/trace?k={KEY}&call=latest")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    assert "turn trace" in r.text and "EventSource" in r.text
    assert r.headers["cache-control"] == "no-store" and r.headers["referrer-policy"] == "no-referrer"
    assert "http://" not in r.text and "https://" not in r.text      # nothing loaded from anywhere else


def test_unknown_call_is_404(monkeypatch):
    monkeypatch.setenv("TYT_TRACE_KEY", KEY)
    assert TestClient(srv.app).get(f"/trace/events?k={KEY}&call=CAnobody").status_code == 404


def test_key_comparison_is_constant_time_and_strict(monkeypatch):
    monkeypatch.setenv("TYT_TRACE_KEY", KEY)
    assert trace.allowed(KEY) and not trace.allowed("") and not trace.allowed(KEY.upper())
    monkeypatch.setenv("TYT_TRACE_KEY", "")
    assert not trace.allowed("")


def test_access_log_never_keeps_the_key():
    rec = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                            ("1.2.3.4", "GET", f"/trace/events?k={KEY}&call=latest", "1.1", 200), None)
    srv._NoKey().filter(rec)
    assert KEY not in rec.getMessage() and "call=latest" in rec.getMessage()


# ---------------------------------------------------------------- a call through the socket

def test_a_call_streams_words_pauses_and_reasons(monkeypatch):
    monkeypatch.setenv("TYT_TRACE_KEY", KEY)
    with TestClient(srv.app) as c:
        _call(c)
        ev = _events(c, "CAtrace1")
    head = ev[0]
    assert head["k"] == "call" and head["caller"] == "47" and head["over"] is True
    assert NUMBER not in json.dumps(ev) and "5125550147" not in json.dumps(ev)      # last two digits at most

    words = [e for e in ev if e["k"] == "words"]
    partials = [e for e in words if not e.get("final")]
    assert [e["text"] for e in partials] == ["I need", "I need to book an appointment"]
    assert 0.3 <= partials[1]["gap"] < 1.5                     # the pause between them, in seconds
    assert any(e.get("final") and e["text"] == "I need to book an appointment." for e in words)

    decide = [e for e in ev if e["k"] == "decide"]
    # on a busy machine the line may note "waiting" once before it answers
    turn = [e for e in decide if e.get("text") == "I need to book an appointment."]
    assert {e["verdict"] for e in turn} <= {"waiting", "answered"}
    answered = next(e for e in turn if e["verdict"] == "answered")
    assert 0.1 <= answered["wait"] < 1.5
    assert "Relay closed the turn after" in answered["reason"]
    held = next(e for e in decide if e["verdict"] == "held")
    assert held["reason"].endswith("Kept waiting.") and "\u201cis\u201d" in held["reason"]

    said = [e for e in ev if e["k"] == "said"]
    assert said[0]["who"] == "coach" and said[0].get("welcome")
    assert any(e["who"] == "receptionist" and "help" in e["text"].lower() for e in said)
    assert any(e["k"] == "now" and e.get("mode") == "over" for e in ev)
    assert [e["seq"] for e in ev[1:]] == sorted(e["seq"] for e in ev[1:])


def test_digits_typed_for_the_date_are_masked(monkeypatch):
    monkeypatch.setenv("TYT_TRACE_KEY", KEY)
    with TestClient(srv.app) as c:
        with c.websocket_connect("/relay") as ws:
            for m in ({"type": "setup", "callSid": "CAkeys", "from": NUMBER}, {"type": "dtmf", "digit": "1"},
                      {"type": "dtmf", "digit": "1"}, {"type": "dtmf", "digit": "4"},
                      {"type": "prompt", "voicePrompt": "I need a refill.", "last": True},
                      {"type": "prompt", "voicePrompt": "Sam Carter.", "last": True},
                      {"type": "dtmf", "digit": "0"}, {"type": "dtmf", "digit": "3"}, {"type": "dtmf", "digit": "*"}):
                ws.send_text(json.dumps(m))
                time.sleep(0.05)
        keys = [e["key"] for e in _events(c, "CAkeys") if e["k"] == "key"]
    assert keys[:3] == ["1", "1", "4"] and keys[3:5] == ["\u2022", "\u2022"]


# ---------------------------------------------------------------- never in the call's way

def test_a_broken_trace_changes_nothing_in_the_call(monkeypatch, caplog):
    monkeypatch.delenv("TYT_TRACE_KEY", raising=False)
    with TestClient(srv.app) as c:
        plain = _call(c, "CAplain")
    assert trace.CALLS == {}                                   # off: nothing kept at all

    def boom(self, ev):
        raise RuntimeError("viewer gone")
    monkeypatch.setenv("TYT_TRACE_KEY", KEY)
    monkeypatch.setattr(trace.CallTrace, "add", boom)
    monkeypatch.setattr(trace.Watcher, "_now", lambda *a: 1 / 0)
    caplog.set_level(logging.WARNING, logger="tyt.trace")
    with TestClient(srv.app) as c:
        broken = _call(c, "CAbroken")
    assert broken == plain and any(t == "text" for t, _ in broken)
    warn = [r.getMessage() for r in caplog.records if r.name == "tyt.trace"]
    assert len(warn) == 1 and "the call is not affected" in warn[0]
    assert "appointment" not in warn[0] and "viewer gone" not in warn[0]       # type only, never words


def test_a_stalled_viewer_never_holds_the_call_and_memory_stays_bounded(monkeypatch):
    monkeypatch.setenv("TYT_TRACE_KEY", KEY)

    async def main():
        stalled = trace.stream("latest", poll=0.01)
        assert (await stalled.__anext__()).startswith("retry")    # connected, then never reads again
        with TestClient(srv.app) as c:
            t0 = time.monotonic()
            out = _call(c, "CAstall")
            took = time.monotonic() - t0
        await stalled.aclose()
        return out, took
    out, took = asyncio.run(main())
    assert any(t == "text" for t, _ in out) and took < 5
    c = trace.CALLS["CAstall"]
    for i in range(trace.MAX_EVENTS + 50):
        c.add({"k": "note", "t": i})
    assert len(c.events) == trace.MAX_EVENTS


def test_only_the_last_few_calls_are_kept():
    for i in range(trace.KEEP_CALLS + 2):
        trace.CALLS[f"CA{i}"] = trace.CallTrace(f"CA{i}", "00")
        trace.prune()
    assert list(trace.CALLS) == [f"CA{i}" for i in range(2, trace.KEEP_CALLS + 2)]
    old = trace.CALLS["CA2"]
    old.ended_at = time.time() - trace.KEEP_S - 1
    trace.prune()
    assert "CA2" not in trace.CALLS


def test_a_stream_ends_when_the_viewer_goes():
    c = trace.CallTrace("CAgone", "12")
    trace.CALLS["CAgone"] = c

    async def gone():
        return True

    async def run():
        return [x async for x in trace.stream("CAgone", gone=gone, poll=0.01)]
    got = asyncio.run(run())
    assert got[0].startswith("retry") and '"k": "call"' in got[1] and len(got) == 2


def test_resume_after_a_dropped_connection_skips_what_was_seen():
    c = trace.CallTrace("CAre", "12")
    for i in range(5):
        c.add({"k": "note", "t": i})
    c.ended_at = time.time()
    trace.CALLS["CAre"] = c

    async def run():
        return [x async for x in trace.stream("CAre", last_id="CAre:3", poll=0.01)]
    got = asyncio.run(run())
    assert [json.loads(x.split("data: ")[1])["seq"] for x in got[1:]] == [4, 5]


# ---------------------------------------------------------------- the reasons, in plain words

class _S:
    stage, call, today, us, slower = "practice", None, None, True, False


def test_reasons_read_as_plain_words():
    s = _S()
    assert trace.held_why("um", s) == "only a filler sound so far"
    assert trace.held_why("my name is", s) == "it stops on \u201cis\u201d, so the sentence isn't over"
    assert trace.settle_why(trace.FINISHED_S, "I need a refill.", s) == "a whole sentence, closed with a full stop"
    assert trace.settle_why(trace.FINISHED_S, "Is it ready?", s) == "a question, finished"
    assert trace.settle_why(trace.UNMARKED_S, "I need a refill", s) == "reads finished, but has no full stop"
    assert trace.settle_why(trace.CLOSE_S, "no that's all", s) == "\u201cthat's all\u201d after \u201canything else?\u201d"
    assert trace.settle_why(trace.BARE_NO_S, "no", s) == "a bare \u201cno\u201d can still go on"


def test_saying_it_first_is_labelled_and_shown_like_any_turn(monkeypatch):
    monkeypatch.setenv("TYT_TRACE_KEY", KEY)
    monkeypatch.setenv("TYT_DISCLOSE", "1")
    with TestClient(srv.app) as c:
        with c.websocket_connect("/relay") as ws:
            for m in ({"type": "setup", "callSid": "CAsay", "from": NUMBER}, {"type": "dtmf", "digit": "1"},
                      {"type": "dtmf", "digit": "1"}, {"type": "dtmf", "digit": "4"}, {"type": "dtmf", "digit": "1"},
                      {"type": "prompt", "voicePrompt": "I have a stammer, so I may take a little longer.", "last": True},
                      {"type": "dtmf", "digit": "*"}):
                ws.send_text(json.dumps(m))
                time.sleep(0.05)
            while json.loads(ws.receive_text())["type"] != "end":
                pass
        ev = _events(c, "CAsay")
    labels = [e["label"] for e in ev if e["k"] == "stage"]
    assert labels == ["Offer: say it first", "Caller says it first"]
    said = [e["text"] for e in ev if e["k"] == "said"]
    assert any(t.startswith("Some people start by saying") for t in said)
    assert any(t.startswith("Of course. Take the time you need") for t in said)
    words = [e for e in ev if e["k"] == "words" and e.get("final")]
    assert words and words[0]["text"].startswith("I have a stammer")
    assert any(e["k"] == "decide" and e["verdict"] == "answered" and e.get("text", "").startswith("I have a stammer")
               and "count as saying it" in e["reason"] for e in ev)


def test_silence_after_the_offer_is_explained(monkeypatch):
    monkeypatch.setenv("TYT_TRACE_KEY", KEY)
    monkeypatch.setenv("TYT_DISCLOSE", "1")
    from tyt.session import Session
    s = Session()
    w = trace.Watcher(s)
    t = 0.0
    for m in ({"type": "setup", "callSid": "CAquiet", "from": NUMBER}, {"type": "dtmf", "digit": "1"},
              {"type": "dtmf", "digit": "1"}, {"type": "dtmf", "digit": "4"}):
        w.before(t); s.handle(m, t); w.after(t, m); t += 0.1
    assert s.stage == "disclose_offer"
    while s.stage == "disclose_offer" and t < 60:
        w.before(t); s.tick(t); w.after(t); t += 0.25
    ev = list(trace.CALLS["CAquiet"].events)
    assert any(e["k"] == "decide" and "goes through without it" in e["reason"] for e in ev)
    assert any(e["k"] == "now" and e.get("due") is not None and "Silence is a no" in e.get("rule", "") for e in ev)


def test_the_number_typed_for_the_real_call_is_not_in_the_trace(monkeypatch):
    """Keys typed for the bridge are someone's real phone number: dots, as for a date of birth."""
    monkeypatch.setenv("TYT_TRACE_KEY", KEY)
    from tyt.session import Session
    s = Session()
    w = trace.Watcher(s)
    m = {"type": "setup", "callSid": "CAbridge", "from": NUMBER}
    w.before(0.0); s.handle(m, 0.0); w.after(0.0, m)
    s.stage, s.bridge, s._typed = "bridge_number", "typing", ""
    t = 1.0
    for d in "2025550123#":
        m = {"type": "dtmf", "digit": d}
        w.before(t); s.handle(m, t); w.after(t, m); t += 0.3
    keys = [e["key"] for e in trace.CALLS["CAbridge"].events if e["k"] == "key"]
    assert keys == ["\u2022"] * 10 + ["#"]
    assert "2025550123" not in json.dumps(list(trace.CALLS["CAbridge"].events))
