"""An answer sent while Relay still counts the caller's turn as open.

Measured on live calls (20.12, early_probe/): Relay sends `interrupt` 10 ms after such a message
and the caller hears nothing (3 of 3). Marked not interruptible it is heard in full, and then the
caller's own voice no longer stops it, so the line has to: a moment of silence, itself not
interruptible, replaces a preemptible message at once (2 of 2; an interruptible one does not, 2 of 2).
"""
from test_loop import TODAY, key, p, said
from tyt.session import FINISHED_S, Session

HUSH = "https://h/hush.wav"


def part(text):
    return {"type": "prompt", "voicePrompt": text, "last": False}


def at_request():
    s = Session(today=TODAY, hush_url=HUSH)
    s.handle({"type": "setup", "callSid": "CA1"}, 0.0)
    s.handle(key("1"), 1.0)
    s.handle(key("1"), 1.5)                    # the worry: they'll get impatient
    s.handle(key("7"), 2.0)
    assert s.stage == "call" and s.call.stage == "reason"
    return s, 30.0


def early(text="I'd like my repeat prescription, please."):
    s, t = at_request()
    assert s.handle(part(text), t) == []
    out = s.tick(t + FINISHED_S + 0.1)
    assert len(said(out)) == 1 and s.call.stage == "name"
    return s, t + FINISHED_S + 0.1, out


def test_early_answer_is_not_interruptible_and_can_be_replaced():
    _, _, out = early()
    m = [m for m in out if m["type"] == "text"][-1]
    assert m["interruptible"] is False and m["preemptible"] is True


def test_answer_after_relay_has_ended_the_turn_is_left_to_relay():
    s, t = at_request()
    out = s.handle(p("I'd like my repeat prescription, please."), t)
    assert said(out) and all("interruptible" not in m for m in out)
    assert s.handle(part("Sorry, and"), t + 1) == []      # Relay stops that one itself


def test_caller_who_goes_on_stops_the_guarded_answer_once():
    s, t, _ = early()
    out = s.handle(part("I'd like my repeat prescription, please. And some"), t + 1.0)
    assert out == [{"type": "play", "source": HUSH, "interruptible": False}]
    assert s.floor.agent_speaking_until == t + 1.0
    assert s.handle(part("I'd like my repeat prescription, please. And some cough"), t + 1.3) == []
    assert (s.guarded, s.hushed) == (1, 1)


def test_relays_final_of_the_answered_words_does_not_stop_the_answer():
    s, t, _ = early()
    assert s.handle(p("I'd like my repeat prescription, please."), t + 1.0) == []
    assert s.hushed == 0


def test_the_recogniser_rewording_the_same_words_does_not_stop_the_answer():
    s, t, _ = early("I'd like my repeat press, please.")
    assert [m for m in s.handle(part("I'd like my repeat prescription, please."), t + 0.5) if m["type"] == "play"] == []
    assert s.hushed == 0


def test_after_the_final_a_new_word_still_stops_it():
    s, t, _ = early()
    s.handle(p("I'd like my repeat prescription, please."), t + 0.8)
    assert s.handle(part("Actually"), t + 1.4)[0]["source"] == HUSH


def test_the_lines_own_words_coming_back_do_not_stop_it():
    s, t, out = early()
    heard = " ".join(said(out)[0].split()[:5])
    assert s.handle(part("I'd like my repeat prescription, please. "), t + 0.5) == []
    s.handle(p("I'd like my repeat prescription, please."), t + 0.8)
    assert s.handle(part(heard), t + 1.0) == [] and s.hushed == 0


def test_a_key_stops_it_too():
    s, t, _ = early()
    assert s.handle(key("2"), t + 1.0)[0] == {"type": "play", "source": HUSH, "interruptible": False}


def test_words_said_after_the_answer_has_ended_bring_no_hush():
    s, t, _ = early()
    s.handle(p("I'd like my repeat prescription, please."), t + 0.8)
    assert s.handle(part("My name is"), t + 30) == [] and s.hushed == 0
