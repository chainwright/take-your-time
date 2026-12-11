import json
import os

os.environ["TYT_DEV"] = "1"
from fastapi.testclient import TestClient  # noqa: E402

from tyt.server import app  # noqa: E402


def test_twiml_connects_relay():
    c = TestClient(app)
    r = c.post("/voice", headers={"host": "tyt.test"})
    assert r.status_code == 200
    assert 'url="wss://tyt.test/relay"' in r.text
    assert 'interruptible="any"' in r.text and 'dtmfDetection="true"' in r.text
    assert 'turnDetection="true"' in r.text and 'turnMinSilence="2000"' in r.text


def test_websocket_round_trip():
    c = TestClient(app)
    with c.websocket_connect("/relay") as ws:
        ws.send_text(json.dumps({"type": "setup", "callSid": "CA1"}))
        ws.send_text(json.dumps({"type": "dtmf", "digit": "1"}))
        m = json.loads(ws.receive_text())
        assert m["type"] == "text" and "keypad" in m["token"]
        ws.send_text(json.dumps({"type": "dtmf", "digit": "*"}))
        msgs = [json.loads(ws.receive_text()), json.loads(ws.receive_text())]
        assert msgs[-1]["type"] == "end"


def test_baseline_twiml_drops_patience_settings(monkeypatch):
    from tyt.server import twiml
    monkeypatch.setenv("TYT_RELAY_DEFAULTS", "1")
    x = twiml("h")
    assert "turnMinSilence" not in x and "speechTimeout" not in x and 'url="wss://h/relay"' in x
