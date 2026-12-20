import base64
import json
import random

from fastapi.testclient import TestClient

from tyt import server
from tyt.ear import Ear


def ulaw(v):
    s = 0 if v >= 0 else 0x80
    v = min(abs(int(v)), 32635) + 0x84
    e = v.bit_length() - 8
    return ~(s | e << 4 | (v >> (e + 3) & 15)) & 0xFF


def audio(total, words, noise=0, seed=1):
    r, out = random.Random(seed), bytearray()
    for i in range(int(total * 8000)):
        t = i / 8000
        v = r.uniform(-noise, noise)
        if any(a <= t < b for a, b in words):
            v += 4000 if i // 20 % 2 else -4000
        out.append(ulaw(v))
    return bytes(out)


def listen(data, late=0.1):
    e = Ear()
    for i in range(0, len(data), 160):
        ts = i / 8
        e.feed(data[i:i + 160], ts, 100 + ts / 1000 + late + (0.2 if i // 160 % 7 == 3 else 0))   # jitter
    return e


def test_words_are_timed_on_a_quiet_and_on_a_noisy_line():
    for noise in (0, 600):
        e = listen(audio(12, [(1, 2), (6, 6.4)], noise))
        assert len(e.spans) == 2, (noise, e.spans)
        assert abs(e.longest_gap(100, 120) - 4.0) < 0.1
        assert abs(e.spoke(102.5, 109.0) - 106.1) < 0.1


def test_a_click_is_not_a_word_and_steady_noise_is_not_speech():
    assert listen(audio(4, [(1, 1.04)])).spans == []
    e = listen(audio(8, [], 1500))                     # a fan: at most its first moment counts
    assert e.between(101, 110) == []


def test_the_stream_is_tied_to_its_call_and_forgotten_with_it():
    c = TestClient(server.app)
    pay = base64.b64encode(audio(1, [(0.2, 0.8)])).decode()
    with c.websocket_connect("/ear") as ws:
        ws.send_text(json.dumps({"event": "connected"}))
        ws.send_text(json.dumps({"event": "media", "media": {"payload": pay, "timestamp": "0"}}))   # before start: ignored
        ws.send_text(json.dumps({"event": "start", "start": {"callSid": "CAear"}}))
        ws.send_text(json.dumps({"event": "media", "media": {"payload": pay, "timestamp": "0"}}))
        ws.send_text(json.dumps({"event": "stop"}))
    assert "CAear" not in server.EARS
    server.EARS["CAx"] = e = Ear()
    server.forget_ear("CAx")
    assert e.done and "CAx" not in server.EARS
