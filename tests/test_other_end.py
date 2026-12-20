import json
from datetime import date

from tyt.other_end import (ASK_AGAIN, FLIP, FLIP_OPEN, GREETING, NEXT_CALLER, ROLE, Listener, OtherEnd, Voice,
                           load_voices, reveal)
from tyt.receptionist import check_wording
from tyt.session import INTRO, Session

TODAY = date(2026, 12, 20)
J, P = Voice("j", "Jamie", 9.0), Voice("p", "Priya", 6.0, thanks=True)


class Call:
    """Relay with a fake clock: every play and text is 'heard' and its end reported."""
    def __init__(self, voices=(J, P), **kw):
        self.s = OtherEnd(list(voices), "https://h", Session(today=TODAY), today=TODAY, **kw)
        self.now, self.out = 0.0, []
        self.put({"type": "setup", "callSid": "CA1"})
        self.info("agentSpeaking", "off")

    def put(self, m):
        self.take(self.s.handle(m, self.now))

    def info(self, name, value):
        self.put({"type": "info", "name": name, "value": value})

    def take(self, msgs):
        for m in msgs:
            self.out.append((round(self.now, 2), m))
            if m["type"] == "play":
                self.now += 0.14
                self.info("mediaPlaying", "on")
                self.now += 1.0
                self.info("mediaPlaying", "off")
        if any(m["type"] == "text" for m in msgs):
            self.info("agentSpeaking", "off")

    def wait(self, s):
        end = self.now + s
        while self.now < end - 1e-9:
            self.now += 0.05
            self.take(self.s.tick(self.now))

    def say(self, t):
        self.info("clientSpeaking", "on")
        self.put({"type": "prompt", "voicePrompt": t, "last": False})
        self.info("clientSpeaking", "off")
        self.put({"type": "prompt", "voicePrompt": t, "last": True})

    def texts(self):
        return [m["token"] for _, m in self.out if m["type"] == "text"]

    def played(self):
        return [(t, m["source"].rsplit("/", 1)[1]) for t, m in self.out if m["type"] == "play"]


def test_hello_into_the_silence_does_not_end_it_and_both_numbers_are_told():
    c = Call()
    c.wait(3)
    assert c.texts() == [ROLE]
    c.say("Can I take your name, please?")
    assert c.played()[-1][1] == "j-a.wav"
    silence = c.now
    c.wait(4.7)                    # a Hello begun at 4.0 is reported 0.7 s later
    c.say("Hello?")
    assert c.played()[-1][1] == "j-a.wav"          # the recording does not react
    c.wait(8)
    t, name = c.played()[-2]
    assert name == "j-b.wav" and abs(t + 0.14 - silence - 9.0) < 0.1      # heard after their nine seconds
    assert ("You spoke at four seconds. Jamie needed nine. On the phone, silence sounds like the line went dead. "
            "It hadn't.") in c.texts()
    assert NEXT_CALLER in c.texts()


def test_waiting_is_thanked_by_the_same_person_and_the_line_then_waits_for_you():
    c = Call(waited_count=lambda v: 11)
    c.wait(3); c.say("What's your name?"); c.wait(4.7); c.say("Hello?"); c.wait(9)
    c.say("Can I take your name?")
    c.wait(11)
    assert [n for _, n in c.played()][-3:] == ["p-a.wav", "p-b.wav", "p-thanks.wav"]
    assert "Six seconds. You waited. 11 people have waited for Priya now." in c.texts()
    assert c.texts()[-1] == FLIP
    said = len(c.texts())
    c.wait(2); c.say("It's the twentieth of")
    c.wait(10)
    assert len(c.texts()) == said                   # ten seconds and not a word from the line
    c.say("December."); c.wait(3)
    assert c.texts()[-1].startswith("The 20th of December. You stopped for ten seconds. I didn't say a word.")


def test_one_is_practice_at_any_moment_and_the_old_call_is_unchanged():
    c = Call()
    c.put({"type": "dtmf", "digit": "1"})
    assert c.texts() == [INTRO] and c.s.stage == "practice"
    c.put({"type": "dtmf", "digit": "1"})
    assert c.s.inner.stage == "predict"
    c.put({"type": "dtmf", "digit": "*"})
    assert c.s.stage == "over" and c.out[-1][1]["type"] == "end"


def test_saying_nothing_to_the_phone_gets_one_plain_instruction():
    c = Call()
    c.wait(15)
    assert c.texts() == [ROLE, ASK_AGAIN]


def test_a_greeting_that_goes_on_is_not_cut_by_the_caller():
    c = Call()
    c.wait(3)
    c.say("Hello, pharmacy.")
    c.wait(1)
    assert not [n for _, n in c.played() if n.endswith("-a.wav")]
    c.wait(1)
    assert c.played()[-1][1] == "j-a.wav"           # they ask nothing more: the caller speaks


def test_take_your_time_once_is_waiting_not_a_mistake():
    l = Listener(J); l.start(0.0); l.sound(3.7); l.words("Take your time, I'm listening.", False, 3.7)
    assert l.kind == "encouraged" and "you did the waiting" in reveal(l)


def test_second_silence_is_set_beside_the_first():
    a, b = Listener(J), Listener(J)
    for l, t in ((a, 4.7), (b, 7.7)):
        l.start(0.0); l.sound(t); l.words("Hello?", False, t)
    assert reveal(b, a) == "Four the first time. Seven this time. Jamie needed nine."


def test_a_day_without_its_month_is_never_called_wrong():
    c = Call(); c.s.stage, c.s.due = "flip", None
    c.say("The twentieth."); c.wait(44)
    assert not [t for t in c.texts() if t != ROLE]
    c.wait(2)
    assert c.texts()[-1].startswith(FLIP_OPEN)


def test_every_line_passes_the_wording_rules_and_the_log_keeps_no_words():
    for t in (GREETING, ROLE, ASK_AGAIN, NEXT_CALLER, FLIP, FLIP_OPEN):
        assert not check_wording(t)
    c = Call()
    c.wait(3); c.say("Name please?"); c.wait(4.7); c.say("My secret"); c.wait(8)
    assert "secret" not in json.dumps(c.s.summary())
    assert c.s.summary()["waits"] == [{"voice": "j", "needed": 9.0, "kind": "spoke", "spoke_at": 4.0}]


def test_only_voices_somebody_listened_to_are_used(tmp_path):
    for n in ("j-a", "j-b", "x-a", "x-b"):
        (tmp_path / f"{n}.wav").write_bytes(b"RIFF")
    (tmp_path / "voices.json").write_text(json.dumps([
        {"id": "j", "name": "Jamie", "gap_s": 9, "ok": True}, {"id": "x", "name": "X", "gap_s": 5},
        {"id": "gone", "name": "G", "gap_s": 5, "ok": True}]))
    assert [v.id for v in load_voices(str(tmp_path))] == ["j"]
    assert load_voices("") == []


def test_speaking_over_the_ring_does_not_start_the_silence_early():
    s = OtherEnd([J], "https://h", Session(today=TODAY), today=TODAY)
    s.handle({"type": "setup"}, 0.0)
    s.handle({"type": "info", "name": "agentSpeaking", "value": "off"}, 1.0)
    assert s.tick(3.0)
    assert s.handle({"type": "prompt", "voicePrompt": "Can I take your name?", "last": True}, 3.5) == []
    assert s.tick(4.0) == []
    s.handle({"type": "info", "name": "mediaPlaying", "value": "off"}, 5.2)
    assert s.tick(5.3)[0]["source"].endswith("j-a.wav") and s.stage == "first"


def test_the_greeting_pausing_between_sentences_does_not_start_the_ring():
    s = OtherEnd([J], "https://h", Session(today=TODAY), today=TODAY)
    s.handle({"type": "setup"}, 0.0)
    for v, t in (("off", 3.0), ("on", 3.4)):
        s.handle({"type": "info", "name": "agentSpeaking", "value": v}, t)
    assert s.tick(6.0) == [] and s.stage == "greeting"


def test_with_voices_the_line_opens_on_the_other_end_and_serves_only_their_clips(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from tyt import server
    for n in ("j-a", "j-b"):
        (tmp_path / f"{n}.wav").write_bytes(b"RIFF")
    (tmp_path / "voices.json").write_text(json.dumps([{"id": "j", "name": "Jamie", "gap_s": 9, "ok": True}]))
    monkeypatch.setattr(server, "VOICES_DIR", str(tmp_path))
    c = TestClient(server.app)
    t = c.post("/voice", headers={"host": "tyt.test"}).text
    assert "The callers you" in t and 'events="speaker-events config-updated"' in t
    assert c.get("/voices/j-a.wav").content == b"RIFF"
    assert c.get("/voices/voices.json").status_code == 404
    assert c.get("/ring-us.wav").content[:4] == b"RIFF"


def test_a_hello_that_came_only_as_a_finished_turn_is_dated_back_to_when_it_was_said():
    l = Listener(P); l.start(0.0)                 # call 81af, 20.12.2026: said at 3.58, reported at 5.30
    l.sound(5.30); l.words("Hello?", True, 5.30)
    assert abs(l.first_sound - 3.58) < 0.2


def test_the_flip_counts_the_stop_the_caller_really_made():
    s = OtherEnd([J], "https://h", Session(today=TODAY), today=TODAY)
    s.stage = "flip"                              # call 81af: stopped for 7.94 s
    on = {"type": "info", "name": "clientSpeaking", "value": "on"}
    s.handle(on, 10.6); s.handle({"type": "prompt", "voicePrompt": "It's the 20th of", "last": False}, 11.7)
    s.handle({"type": "prompt", "voicePrompt": "It's the 20th of.", "last": True}, 12.5)
    s.handle(on, 20.7); s.handle({"type": "prompt", "voicePrompt": "December.", "last": True}, 20.7)
    assert "You stopped for eight seconds." in s.tick(22.4)[0]["token"]
