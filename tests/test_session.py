import json
from datetime import date

from tyt.session import Session, INTRO, ASK_KEYPAD, ASK_PREDICT
from tyt.floor import NUDGE_1

TODAY = date(2026, 12, 11)


def p(text, last=True):
    return {"type": "prompt", "voicePrompt": text, "last": last, "lang": "en-US"}


def said(out):
    return [m["token"] for m in out if m["type"] == "text"]


def test_full_pharmacy_call_with_blocks():
    s = Session(today=TODAY)
    assert s.handle({"type": "setup", "callSid": "CA1", "from": "+15550001"}, 0) == []
    assert said(s.handle({"type": "dtmf", "digit": "1"}, 20)) == [ASK_KEYPAD]
    assert said(s.handle(p("say it"), 30)) == [ASK_PREDICT]
    out = said(s.handle(p("seven"), 40))
    assert "Riverside Pharmacy" in out[0]
    # caller blocks on the first word: Relay ends the turn after 5 s with a fragment
    assert s.handle(p("I I need a"), 50) == []
    # 15 s of silence after the fragment -> gentle nudge, not a hang-up
    nudges = [m for t in range(51, 66) for m in s.tick(float(t))]
    assert said(nudges) == [NUDGE_1]
    out = said(s.handle(p("repeat prescription please"), 70))
    assert out == ["Sure. Can I take your name, please?"]
    assert s.handle(p("my name is"), 80) == []
    assert "date of birth" in said(s.handle(p("Ja Ja James Okafor"), 92))[0]
    out = said(s.handle(p("the th third of March nineteen eighty five"), 110))
    assert out == ["Thank you. That's the 3rd of March, 1985?"]
    out = said(s.handle(p("yes"), 115))
    assert "ready to collect" in out[0]
    out = s.handle(p("no that's all thanks"), 120)
    msgs = said(out)
    assert "You did it: you ordered your repeat prescription" in msgs[-1]
    assert "7 out of ten" in msgs[-1]
    out = said(s.handle(p("better than I thought"), 130))
    assert "busier receptionist" in out[0]                  # harder level offered, not forced
    out = s.handle(p("no thanks"), 135)
    assert out[-1]["type"] == "end"
    summ = json.loads(out[-1]["handoffData"])
    assert summ == {"scenario": "pharmacy", "completed": True, "prediction": 7,
                    "keypad_id": False, "readback_corrections": 0, "held_turns": 2, "levels_done": 1}


def test_busier_level_only_on_consent_and_switches_voice(monkeypatch):
    monkeypatch.setenv("TYT_BUSY_VOICE", "voice-busy")
    s = Session(today=TODAY)
    s.handle({"type": "setup"}, 0)
    for d in "112":
        s.handle({"type": "dtmf", "digit": d}, 1)
    for t, line in enumerate(["repeat prescription", "Sam Lee", "the first of May 1990", "yes", "no thanks", "fine"]):
        s.handle(p(line), 10 + t * 10)
    assert s.stage == "offer_level"
    out = s.handle({"type": "dtmf", "digit": "1"}, 80)
    assert out[0] == {"type": "config", "language": {"voice": "voice-busy"}}
    assert "Riverside Pharmacy, yep" in out[1]["token"] and s.manner == "busy"
    # the busier receptionist still holds the floor through a block
    assert s.handle(p("I I need a"), 90) == []


def test_keypad_id_only_when_chosen_and_star_stops():
    s = Session(today=TODAY)
    s.handle({"type": "setup"}, 0)
    s.handle({"type": "dtmf", "digit": "2"}, 1)
    s.handle({"type": "dtmf", "digit": "2"}, 2)       # chooses keypad
    s.handle({"type": "dtmf", "digit": "5"}, 3)       # prediction
    s.handle(p("I'd like to book an appointment"), 10)
    out = said(s.handle(p("Sam Lee"), 20))
    assert "keypad" in out[0]
    for d in "21031990":
        s.handle({"type": "dtmf", "digit": d}, 25)
    out = said(s.handle({"type": "dtmf", "digit": "#"}, 26))
    assert out == ["Thank you. That's the 21st of March, 1990?"]
    out = s.handle({"type": "dtmf", "digit": "*"}, 30)
    assert out[-1]["type"] == "end"


def test_wrong_readback_offers_next_reading():
    s = Session(today=TODAY)
    s.handle({"type": "setup"}, 0)
    s.handle({"type": "dtmf", "digit": "3"}, 1)
    s.handle({"type": "dtmf", "digit": "1"}, 2)
    s.handle(p("three"), 3)
    s.handle(p("I lost my card"), 10)
    s.handle(p("Ana Silva"), 20)
    first = said(s.handle(p("one one one one ninety"), 30))[0]
    second = said(s.handle(p("no"), 40))[0]
    assert first != second and "repeat" not in (first + second).lower()
