import time
import json
import os

os.environ["TYT_DEV"] = "1"
from fastapi.testclient import TestClient  # noqa: E402

from tyt.server import app  # noqa: E402
from tyt.session import ASK_WORRY  # noqa: E402


def test_twiml_connects_relay():
    c = TestClient(app)
    r = c.post("/voice", headers={"host": "tyt.test"})
    assert r.status_code == 200
    assert 'url="wss://tyt.test/relay"' in r.text
    assert 'interruptible="any"' in r.text and 'dtmfDetection="true"' in r.text
    assert 'turnDetection="true"' in r.text and 'turnMinSilence="2000"' in r.text
    # coach voice set explicitly; Relay echoes config changes so the log proves the switches
    assert 'voice="UgBBYS2sOqTuMpoF3BR0"' in r.text and 'events="config-updated"' in r.text
    assert "AI practice line for people who stammer" in r.text


def test_ring_is_a_short_valid_wav():
    import io
    import wave
    from tyt.ring import RING_S
    c = TestClient(app)
    r = c.get("/ring.wav")
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav"
    w = wave.open(io.BytesIO(r.content))
    assert w.getframerate() == 8000 and abs(w.getnframes() / 8000 - RING_S) < 0.01
    assert max(r.content[44:]) > 0                    # not silence


def test_websocket_sends_ring_and_voice_switch(monkeypatch):
    monkeypatch.setenv("PUBLIC_HOST", "tyt.test")
    monkeypatch.delenv("TYT_RECEPTIONIST_VOICE", raising=False)
    c = TestClient(app)
    with c.websocket_connect("/relay") as ws:
        ws.send_text(json.dumps({"type": "setup", "callSid": "CA1"}))
        ws.send_text(json.dumps({"type": "dtmf", "digit": "1"}))
        ws.receive_text()                                 # the worry question
        ws.send_text(json.dumps({"type": "dtmf", "digit": "1"}))
        ws.receive_text()                                 # how sure
        ws.send_text(json.dumps({"type": "dtmf", "digit": "4"}))
        msgs = [json.loads(ws.receive_text()) for _ in range(3)]
        assert [m["type"] for m in msgs] == ["config", "play", "text"]
        assert msgs[1]["source"] == "https://tyt.test/ring.wav"
        ws.send_text(json.dumps({"type": "dtmf", "digit": "*"}))


def test_websocket_round_trip():
    c = TestClient(app)
    with c.websocket_connect("/relay") as ws:
        ws.send_text(json.dumps({"type": "setup", "callSid": "CA1"}))
        ws.send_text(json.dumps({"type": "dtmf", "digit": "1"}))
        m = json.loads(ws.receive_text())
        assert m["type"] == "text" and m["token"] == ASK_WORRY
        ws.send_text(json.dumps({"type": "dtmf", "digit": "*"}))
        msgs = [json.loads(ws.receive_text()), json.loads(ws.receive_text())]
        assert msgs[-1]["type"] == "end"


def test_baseline_twiml_drops_patience_settings(monkeypatch):
    from tyt.server import twiml
    monkeypatch.setenv("TYT_RELAY_DEFAULTS", "1")
    x = twiml("h")
    assert "turnMinSilence" not in x and "speechTimeout" not in x and 'url="wss://h/relay"' in x


def test_signature_checked_against_public_https_url(monkeypatch):
    """Behind a tunnel or proxy the app sees http://localhost; Twilio signs
    https://PUBLIC_HOST/voice. A real signed form post must pass, a bad one 403."""
    from twilio.request_validator import RequestValidator
    monkeypatch.setenv("TYT_DEV", "0")
    monkeypatch.setenv("PUBLIC_HOST", "tyt.test")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "t0ken")
    form = {"CallSid": "CA1", "From": "client:tester"}
    sig = RequestValidator("t0ken").compute_signature("https://tyt.test/voice", form)
    c = TestClient(app)
    ok = c.post("/voice", data=form, headers={"X-Twilio-Signature": sig})
    assert ok.status_code == 200 and "<ConversationRelay" in ok.text
    bad = c.post("/voice", data=form, headers={"X-Twilio-Signature": "nope"})
    assert bad.status_code == 403


def test_webphone_off_without_key(monkeypatch):
    monkeypatch.delenv("TYT_WEBPHONE_KEY", raising=False)
    c = TestClient(app)
    assert c.get("/phone").status_code == 404
    assert c.get("/phone/token?k=x").status_code == 404


def test_bench_log_keeps_no_caller_words(tmp_path, monkeypatch):
    import json as _json
    from tyt import server
    log = tmp_path / "ev.jsonl"
    monkeypatch.setattr(server, "BENCH_LOG", str(log))
    monkeypatch.setattr(server, "BENCH_TEXT", False)
    server.bench({"call": "CA1", "in": "prompt", "text": "Maya Lee, third of March 1985", "token": "Thanks Maya", "voiced": "Thanks Maya"})
    row = _json.loads(log.read_text())
    assert "Maya" not in log.read_text() and "1985" not in log.read_text()
    assert row["text"] == len("Maya Lee, third of March 1985") and "CA1" not in log.read_text()


def test_the_timing_log_keeps_a_call_together_without_its_id(tmp_path, monkeypatch):
    """The id leads to the caller's number in the Twilio console, and the page says nothing about you is kept."""
    import json as _json
    from tyt import server
    log = tmp_path / "ev.jsonl"
    monkeypatch.setattr(server, "BENCH_LOG", str(log))
    monkeypatch.setattr(server, "BENCH_TEXT", False)
    for sid in ("CA1", "CA1", "CA2", ""):
        server.bench({"call": sid, "in": "dtmf"})
    a, b, c, none = [_json.loads(x)["call"] for x in log.read_text().splitlines()]
    assert a == b != c and none == "" and len(a) == 10 and "CA" not in log.read_text()
    monkeypatch.setattr(server, "BENCH_TEXT", True)             # our own bench runs match their rows by it
    server.bench({"call": "CA1", "in": "dtmf"})
    assert _json.loads(log.read_text().splitlines()[-1])["call"] == "CA1"


def _sign(url: str, token: str) -> str:
    from twilio.request_validator import RequestValidator
    return RequestValidator(token).compute_signature(url, {})


def test_ws_signature_enforced(monkeypatch):
    import pytest
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect
    import tyt.server as srv
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "t0ken")
    monkeypatch.setenv("PUBLIC_HOST", "line.example")
    monkeypatch.delenv("TYT_DEV", raising=False)
    monkeypatch.setattr(srv, "WS_SIGNATURE", "enforce")
    c = TestClient(srv.app)
    for path in ("/relay", "/ear"):
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect(path) as ws:
                ws.receive_text()
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect(path, headers={"X-Twilio-Signature": "bad"}) as ws:
                ws.receive_text()
    good = _sign("wss://line.example/ear", "t0ken")
    with c.websocket_connect("/ear", headers={"X-Twilio-Signature": good}) as ws:
        ws.send_text('{"event": "stop"}')


def test_ws_signature_check_mode_lets_in(monkeypatch):
    from fastapi.testclient import TestClient
    import tyt.server as srv
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "t0ken")
    monkeypatch.setenv("PUBLIC_HOST", "line.example")
    monkeypatch.delenv("TYT_DEV", raising=False)
    monkeypatch.setattr(srv, "WS_SIGNATURE", "check")
    with TestClient(srv.app).websocket_connect("/ear") as ws:
        ws.send_text('{"event": "stop"}')


def test_ws_signature_default_refuses_unsigned_relay_and_only_logs_ear(monkeypatch):
    import pytest
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect
    import tyt.server as srv
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "t0ken")
    monkeypatch.setenv("PUBLIC_HOST", "line.example")
    monkeypatch.delenv("TYT_DEV", raising=False)
    monkeypatch.setattr(srv, "WS_SIGNATURE", "")
    c = TestClient(srv.app)
    with pytest.raises(WebSocketDisconnect):
        with c.websocket_connect("/relay") as ws:
            ws.receive_text()
    with c.websocket_connect("/ear") as ws:
        ws.send_text('{"event": "stop"}')


def test_daily_cap_counts_a_hash_not_the_number(monkeypatch):
    import tyt.server as srv
    monkeypatch.setattr(srv, "CALLS_PER_DAY", 3)
    monkeypatch.setattr(srv, "_CALLS", {})
    n = "+447700900100"
    assert [srv.over_daily_cap(n, "2027-01-10") for _ in range(4)] == [False, False, False, True]
    assert not srv.over_daily_cap("+447700900199", "2027-01-10")          # another number
    assert not srv.over_daily_cap(n, "2027-01-11")                    # a new day; yesterday forgotten
    assert all(k[0] == "2027-01-11" for k in srv._CALLS)
    assert n not in repr(srv._CALLS)


def test_withheld_numbers_share_one_daily_count(monkeypatch):
    import tyt.server as srv
    monkeypatch.setattr(srv, "CALLS_PER_DAY", 3)
    monkeypatch.setattr(srv, "_CALLS", {})
    day = "2027-01-10"
    got = [srv.over_daily_cap(n, day) for n in ("", "anonymous", "Restricted", "unknown", "+266696687")]
    assert got == [False, False, False, True, True]          # five withheld calls, one count
    assert not srv.over_daily_cap("+447700900100", day)      # a shown number has its own


def _call(srv, c, sid, sig_for):
    form = {"From": f"+4477009001{sid[-2:]}", "CallSid": sid}
    return c.post("/voice", data=form, headers={"X-Twilio-Signature": sig_for(form)}).text


def _signed(monkeypatch):
    from twilio.request_validator import RequestValidator
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "t0ken")
    monkeypatch.setenv("PUBLIC_HOST", "line.example")
    monkeypatch.delenv("TYT_DEV", raising=False)
    return lambda form: RequestValidator("t0ken").compute_signature("https://line.example/voice", form)


def test_calls_at_once_are_capped_and_a_slot_frees_when_a_call_ends(monkeypatch):
    from fastapi.testclient import TestClient
    import tyt.server as srv
    sig = _signed(monkeypatch)
    monkeypatch.setattr(srv, "_CALLS", {})
    monkeypatch.setattr(srv, "_LIVE", {})
    monkeypatch.setattr(srv, "_USED", {})
    monkeypatch.setattr(srv, "MAX_CONCURRENT", 2)
    c = TestClient(srv.app)
    assert "ConversationRelay" in _call(srv, c, "CA01", sig)
    assert "ConversationRelay" in _call(srv, c, "CA02", sig)
    busy = _call(srv, c, "CA03", sig)
    assert "ConversationRelay" not in busy and "<Hangup/>" in busy and "in use" in busy
    srv.call_ended("CA01")
    assert "ConversationRelay" in _call(srv, c, "CA04", sig)


def test_a_call_whose_socket_never_opened_gives_its_place_back(monkeypatch):
    import tyt.server as srv
    monkeypatch.setattr(srv, "_OPENED", {"CA2"})              # CA2 is talking, CA1 hung up before the socket opened
    monkeypatch.setattr(srv, "MAX_CONCURRENT", 2)
    assert srv.admit_call("CA1", 0.0) is None and srv.admit_call("CA2", 0.0) is None
    assert srv.admit_call("CA3", 80.0) == srv.BUSY_TWIML
    assert srv.admit_call("CA3", 91.0) is None                # CA1's place, not CA2's
    assert srv.admit_call("CA4", 92.0) == srv.BUSY_TWIML and "CA2" in srv._LIVE


def test_the_relay_socket_marks_its_call_as_opened(monkeypatch):
    from fastapi.testclient import TestClient
    import tyt.server as srv
    monkeypatch.setenv("TYT_DEV", "1")
    monkeypatch.setattr(srv, "_OPENED", set())
    srv.admit_call("CA9")
    with TestClient(srv.app).websocket_connect("/relay") as ws:
        ws.send_json({"type": "setup", "callSid": "CA9", "from": "+12025550123"})
        for _ in range(100):
            if "CA9" in srv._OPENED:
                break
            time.sleep(0.02)
        assert "CA9" in srv._OPENED
    assert "CA9" not in srv._LIVE and "CA9" not in srv._OPENED


def test_the_whole_line_has_a_daily_minute_cap(monkeypatch):
    import tyt.server as srv
    monkeypatch.setattr(srv, "_LIVE", {})
    monkeypatch.setattr(srv, "_USED", {})
    monkeypatch.setattr(srv, "MAX_CONCURRENT", 0)
    monkeypatch.setattr(srv, "GLOBAL_MIN_PER_DAY", 10)
    day = "2027-01-10"
    assert srv.admit_call("CA1", 0.0, day) is None
    srv.call_ended("CA1", 540.0, day)                         # 9 minutes used
    assert srv.admit_call("CA2", 600.0, day) is None          # 9 < 10
    assert srv.admit_call("CA3", 661.0, day) == srv.LINE_DAY_CAP_TWIML   # 9 + CA2's running minute
    assert "tomorrow" in srv.LINE_DAY_CAP_TWIML and "<Hangup/>" in srv.LINE_DAY_CAP_TWIML
    assert srv.admit_call("CA4", 700.0, "2027-01-11") is None  # a new day starts from nothing


def test_daily_cap_twiml_ends_kindly(monkeypatch):
    from fastapi.testclient import TestClient
    import tyt.server as srv
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "t0ken")
    monkeypatch.setenv("PUBLIC_HOST", "line.example")
    monkeypatch.delenv("TYT_DEV", raising=False)
    monkeypatch.setattr(srv, "_CALLS", {})
    monkeypatch.setattr(srv, "CALLS_PER_DAY", 1)
    from twilio.request_validator import RequestValidator
    form = {"From": "+447700900100", "CallSid": "CA1"}
    sig = RequestValidator("t0ken").compute_signature("https://line.example/voice", form)
    c = TestClient(srv.app)
    first = c.post("/voice", data=form, headers={"X-Twilio-Signature": sig}).text
    second = c.post("/voice", data=form, headers={"X-Twilio-Signature": sig}).text
    assert "ConversationRelay" in first
    assert "<Hangup/>" in second and "real call" in second and "ConversationRelay" not in second


def test_call_cap_ends_the_call_with_the_real_call_line(monkeypatch):
    from fastapi.testclient import TestClient
    import json as _json
    import tyt.server as srv
    monkeypatch.setenv("TYT_DEV", "1")
    monkeypatch.setattr(srv, "CALL_CAP_S", 0.3)
    monkeypatch.setattr(srv, "line_voices", lambda: [])
    with TestClient(srv.app).websocket_connect("/relay") as ws:
        ws.send_text(_json.dumps({"type": "setup", "callSid": "CAcap"}))
        got = []
        for _ in range(40):
            m = _json.loads(ws.receive_text())
            got.append(m)
            if m.get("type") == "end":
                break
    said = " ".join(m.get("token", "") for m in got if m.get("type") == "text")
    assert got[-1]["type"] == "end"
    assert "real call" in said and "end this call" in said


def test_daily_cap_keeps_no_reversible_hash():
    """The count's keys are an HMAC under a key the process never writes down."""
    import tyt.server as srv
    import hashlib
    n, day = "+447700900123", "2027-01-12"
    srv.over_daily_cap(n, day)
    plain = hashlib.sha256(f"{day}:{n}".encode()).hexdigest()
    assert all(k[1] != plain and n not in k[1] for k in srv._CALLS)


def test_the_one_line_per_call_reaches_the_log():
    import logging
    assert logging.getLogger("tyt").isEnabledFor(logging.INFO) and logging.getLogger("tyt").handlers
