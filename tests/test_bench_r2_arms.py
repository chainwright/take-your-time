"""Bench R v2 arms and bench server: each arm differs from the shipped line only where it says it does."""
import json
import os
import xml.etree.ElementTree as ET

os.environ["TYT_DEV"] = "1"
from fastapi.testclient import TestClient  # noqa: E402

from bench.r2.arms import ARMS, ArmCall, echo_mismatch, production_attrs, relay_attrs, shipped_tick_s, twiml  # noqa: E402
from bench.r2.server import Bench, make_app  # noqa: E402

SETUP = {"type": "setup", "callSid": "CA1", "customParameters": {"run": "r1"}}
UNFINISHED = "I need to pick up my"          # ends on "my": the floor holder reads it as a block
FINISHED = "I need to pick up my prescription"


def test_arm_d_is_the_shipped_line_without_the_menu():
    prod, d = production_attrs("b.test"), relay_attrs(ARMS["D"], "b.test")
    assert d.pop("url") == "wss://b.test/r2/relay" and prod.pop("url") == "wss://b.test/relay"
    assert prod.pop("welcomeGreeting") and prod.pop("welcomeGreetingInterruptible") == "dtmf"
    assert d == prod                                   # nothing else differs from production


def test_arms_differ_only_in_turn_settings(monkeypatch):
    monkeypatch.setenv("TYT_RELAY_DEFAULTS", "1")      # v1's switch must not change any arm
    a, b, c, d = (relay_attrs(ARMS[k], "b.test") for k in "ABCD")
    assert c == d
    turn = {"turnDetection", "eotThreshold", "turnMinSilence", "speechTimeout"}
    assert not turn & set(a)
    assert b["turnDetection"] == "true" and not (turn - {"turnDetection"}) & set(b)   # Twilio's defaults
    assert (c["eotThreshold"], c["turnMinSilence"], c["speechTimeout"]) == ("0.9", "2000", "5000")
    strip = lambda x: {k: v for k, v in x.items() if k not in turn}
    assert strip(a) == strip(b) == strip(c)
    assert a["partialPrompts"] == "true" and a["events"] == "config-updated"


def test_twiml_carries_the_run_to_the_socket():
    root = ET.fromstring(twiml(ARMS["B"], "b.test", "r-17"))
    relay = root.find("./Connect/ConversationRelay")
    assert relay.attrib["turnDetection"] == "true" and "welcomeGreeting" not in relay.attrib
    assert relay.find("Parameter").attrib == {"name": "run", "value": "r-17"}


def test_call_opens_at_the_receptionist_in_every_arm():
    for key in "ABCD":
        log = []
        call = ArmCall(ARMS[key], run="r1", sink=log.append, clock=lambda: 0.0)
        out = call.on_message(dict(SETUP), 0.0)
        assert call.session.stage == "call" and call.started_in_call
        assert [m["type"] for m in out] == ["config", "text"]          # voice switch, greeting; no ring
        assert "Riverside Pharmacy" in out[-1]["token"]
        assert log[0]["in"] == "setup" and log[0]["stage"] == "call" and log[0]["started_in_call"]


def test_only_arm_d_holds_an_unfinished_turn():
    held = {}
    for key in "ABCD":
        log = []
        call = ArmCall(ARMS[key], run="r1", sink=log.append, clock=lambda: 0.0)
        call.on_message(dict(SETUP), 0.0)
        out = call.on_message({"type": "prompt", "voicePrompt": UNFINISHED, "last": True}, 9.0)
        held[key] = [e for e in log if e.get("in") == "prompt"][0]["held"]
        if key == "D":
            assert out == []                                           # held: nothing is said
            out = call.on_message({"type": "prompt", "voicePrompt": "prescription", "last": True}, 16.0)
            assert out[-1]["type"] == "text" and "_voice" not in out[-1]
            assert [e["turn"] for e in log if "turn" in e] == [FINISHED]   # answered once, with the whole turn
        else:
            assert out[-1]["type"] == "text" and "name" in out[-1]["token"].lower()
            assert [e["turn"] for e in log if "turn" in e] == [UNFINISHED]
    assert held == {"A": 0, "B": 0, "C": 0, "D": 1}


def test_plain_arms_still_answer_a_finished_turn_like_d():
    replies = []
    for key in "CD":
        call = ArmCall(ARMS[key], run="r1")
        call.on_message(dict(SETUP), 0.0)
        out = call.on_message({"type": "prompt", "voicePrompt": FINISHED, "last": True}, 9.0)
        replies.append([m.get("token") for m in out])
    assert replies[0] == replies[1] and replies[0][-1]


def test_without_the_key_presses_the_call_sits_in_the_menu_like_v1():
    log = []
    call = ArmCall(ARMS["D"], run="r1", fast_forward=False, sink=log.append)
    assert call.on_message(dict(SETUP), 0.0) == []
    assert call.session.stage == "menu" and not call.started_in_call
    call.on_message({"type": "prompt", "voicePrompt": UNFINISHED, "last": True}, 12.0)
    assert [e for e in log if e.get("in") == "prompt"][0]["stage"] == "menu"
    # since 26.12 the menu waits for an unfinished sentence too: the row is dropped for its stage, not for "held"


def test_nudge_is_logged_as_a_tick_not_a_reply():
    log = []
    call = ArmCall(ARMS["D"], run="r1", sink=log.append)
    call.on_message(dict(SETUP), 0.0)
    call.on_message({"type": "prompt", "voicePrompt": UNFINISHED, "last": True}, 9.0)
    said = [m for t in range(10, 30) for m in call.tick(float(t))]
    assert len(said) == 1 and "still here" in said[0]["token"].lower()
    ev = [e for e in log if e.get("out") == "text"][-1]
    assert ev["tick"] is True and ev["reply"] is False


STILL = "I have a prescription to collect"    # reads finished, no full stop: the shipped line answers it at 4 s
HUSH = "https://b.test/r2/hush.wav"


def _stand_still(key, monkeypatch=None, env=None):
    if env is not None:
        monkeypatch.setenv("TYT_EARLY_CLOSE", env)
    log = []
    call = ArmCall(ARMS[key], run="r1", sink=log.append, clock=lambda: 0.0, hush_url=HUSH)
    call.on_message(dict(SETUP), 0.0)
    call.on_message({"type": "prompt", "voicePrompt": STILL, "last": False}, 9.0)
    said = [(9.0 + i * 0.25, m) for i in range(1, 25) for m in call.tick(9.0 + i * 0.25)]
    return call, log, said


def test_plain_arms_wait_for_relay_to_end_the_turn(monkeypatch):
    # main's session answers a still partial itself (early close); a plain Relay app does not,
    # whatever the bench machine's environment says
    for key in "ABC":
        for env in ("1", "0"):
            _, log, said = _stand_still(key, monkeypatch, env)
            assert said == [] and not [e for e in log if "turn" in e], (key, env)


def test_arm_d_answers_a_still_partial_as_shipped_and_the_log_calls_it_a_reply(monkeypatch):
    for env in ("1", "0"):                             # pinned on: the shipped default, not the machine's
        call, log, said = _stand_still("D", monkeypatch, env)
        (t, m), = said
        assert t == 13.0 and "name" in m["token"].lower()
        assert m["interruptible"] is False and m["preemptible"] is True     # guarded: Relay still counts the turn open
        ev = [e for e in log if e.get("out") == "text"][-1]
        assert ev["tick"] is True and ev["reply"] is True                   # a tick that took a turn: not a nudge
        # the caller goes on under it: the session stops it with the bench's hush
        out = call.on_message({"type": "prompt", "voicePrompt": STILL + " under the name", "last": False}, 15.0)
        assert out == [{"type": "play", "source": HUSH, "interruptible": False}]


def test_plain_arms_answer_a_hollow_turn():
    replies = {}
    for key in "CD":
        call = ArmCall(ARMS[key], run="r1")
        call.on_message(dict(SETUP), 0.0)
        replies[key] = call.on_message({"type": "prompt", "voicePrompt": "Hi.", "last": True}, 9.0)
    assert replies["D"] == [] and "name" in replies["C"][-1]["token"].lower()


def test_echo_check_reads_relay_strings():
    ok = {"turnDetection": "true", "eotThreshold": "0.9", "turnMinSilence": "2000", "speechTimeout": "5000"}
    assert echo_mismatch(ARMS["C"], ok) == [] and echo_mismatch(ARMS["D"], ok) == []
    assert echo_mismatch(ARMS["B"], {"turnDetection": "true", "turnMinSilence": "300"}) == []
    assert echo_mismatch(ARMS["A"], {"turnDetection": "false"}) == []
    assert echo_mismatch(ARMS["A"], ok) and echo_mismatch(ARMS["B"], {"turnDetection": "false"})
    assert echo_mismatch(ARMS["C"], {**ok, "turnMinSilence": "300"}) == ["turnMinSilence: wanted 2000, Relay says 300"]
    assert echo_mismatch(ARMS["C"], {}) != []                          # no echo, no row


# ------------------------------------------------------------------ bench server
def bench(tmp_path):
    (tmp_path / "clips").mkdir()
    (tmp_path / "clips" / "s01.wav").write_bytes(b"RIFFdata")
    return Bench(host="b.test", token="tok", clips=tmp_path / "clips", log_path=tmp_path / "events.jsonl",
                 runs={"r1": {"arm": "D"}, "r2": {"arm": "A"}})


def events(b):
    return [json.loads(x) for x in b.log_path.read_text().splitlines()]


def test_voice_serves_the_arm_of_the_run_being_called(tmp_path):
    b = bench(tmp_path)
    c = TestClient(make_app(b))
    assert "<Reject" in c.post("/r2/voice", data={"To": "+447700900100"}).text     # nothing is being dialled
    b.current = "r2"
    r = c.post("/r2/voice", data={"To": "+447700900100", "CallSid": "CAx"})
    assert "turnDetection" not in r.text and 'value="r2"' in r.text
    r = c.post("/r2/voice", data={"To": "sip:r1@bench.sip.twilio.com"})          # a SIP address names its run
    assert 'turnMinSilence="2000"' in r.text and 'value="r1"' in r.text


def test_voice_checks_the_twilio_signature_when_it_has_the_token(tmp_path):
    from twilio.request_validator import RequestValidator
    b = bench(tmp_path)
    b.auth_token, b.current = "t0ken", "r1"
    c = TestClient(make_app(b))
    form = {"To": "+447700900100", "CallSid": "CAx"}
    assert c.post("/r2/voice", data=form).status_code == 403
    sig = RequestValidator("t0ken").compute_signature("https://b.test/r2/voice", form)
    assert c.post("/r2/voice", data=form, headers={"X-Twilio-Signature": sig}).status_code == 200


def test_clip_needs_the_token_and_a_plain_name(tmp_path):
    c = TestClient(make_app(bench(tmp_path)))
    ok = c.get("/r2/clip/s01.wav?k=tok")
    assert ok.status_code == 200 and ok.content == b"RIFFdata" and "max-age" in ok.headers["cache-control"]
    assert c.get("/r2/clip/s01.wav").status_code == 404
    assert c.get("/r2/clip/s01.wav?k=no").status_code == 404
    assert c.get("/r2/clip/nope.wav?k=tok").status_code == 404
    assert c.get("/r2/clip/..%2Fevents.jsonl?k=tok").status_code == 404


def test_socket_runs_the_arm_and_logs_the_stage(tmp_path):
    b = bench(tmp_path)
    c = TestClient(make_app(b))
    with c.websocket_connect("/r2/relay") as ws:
        ws.send_text(json.dumps(SETUP))
        first = [json.loads(ws.receive_text()) for _ in range(2)]
        assert [m["type"] for m in first] == ["config", "text"] and "Riverside" in first[1]["token"]
        ws.send_text(json.dumps({"type": "info", "name": "configUpdated", "value": {"turnDetection": "true"}}))
        ws.send_text(json.dumps({"type": "prompt", "voicePrompt": UNFINISHED, "last": True}))
        ws.send_text(json.dumps({"type": "prompt", "voicePrompt": "prescription", "last": True}))
        reply = json.loads(ws.receive_text())
        assert reply["type"] == "text" and "name" in reply["token"].lower() and "_voice" not in reply
    ev = events(b)
    prompts = [e for e in ev if e.get("in") == "prompt"]
    assert [e["stage"] for e in prompts] == ["call", "call"] and [e["held"] for e in prompts] == [1, 1]
    assert all("ms" in e and e["run"] == "r1" and e["arm"] == "D" for e in prompts)
    assert [e["turn"] for e in ev if "turn" in e] == [FINISHED]
    assert [e["info"] for e in ev if e.get("in") == "info"] == [{"turnDetection": "true"}]


def test_bench_serves_the_hush_and_ticks_like_the_shipped_line(tmp_path):
    from tyt import server
    c = TestClient(make_app(bench(tmp_path)))
    r = c.get("/r2/hush.wav")
    assert r.status_code == 200 and r.content[:4] == b"RIFF"
    assert shipped_tick_s() == server.TICK_S


def test_socket_refuses_a_call_it_was_not_told_about(tmp_path):
    b = bench(tmp_path)
    c = TestClient(make_app(b))
    with c.websocket_connect("/r2/relay") as ws:
        ws.send_text(json.dumps({"type": "setup", "callSid": "CA9", "customParameters": {"run": "zz"}}))
        try:
            ws.receive_text()
            raised = False
        except Exception:
            raised = True
    assert raised and not b.log_path.exists()


def test_live_relay_nests_the_settings_echo_under_session():
    """Live Relay (21 Dec 2026) sends {"session": {...}}; the gate must read inside it."""
    from bench.r2.analyse import settings_echo
    from bench.r2.arms import ARMS, echo_mismatch
    live = [{"in": "info", "t": 1.0, "info": {"session": {"turnDetection": "true", "eotThreshold": "0.9",
                                                          "turnMinSilence": "2000", "speechTimeout": "5000"}}},
            {"in": "info", "t": 1.1, "info": {"language": [{"code": "en-US"}]}}]
    arm = next(a for a in ARMS.values() if a.name == "smart_turn_max") if isinstance(ARMS, dict) else \
        next(a for a in ARMS if a.name == "smart_turn_max")
    assert echo_mismatch(arm, settings_echo(live, 2.0)) == []
    assert echo_mismatch(arm, settings_echo(live, 0.5))          # after the first prompt: not counted
