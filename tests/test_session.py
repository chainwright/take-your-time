import json
from datetime import date

from tyt.session import (Session, INTRO, ASK_WORRY, ASK_SURE, PATIENCE, COACH_VOICE, RECEPTIONIST_VOICE,
                         ONE_WAIT_S)
from tyt.floor import NUDGE_1, NUDGE_2, NUDGE_2_TYPING, WORDS_PER_SECOND
from tyt.ring import RING_S

TODAY = date(2026, 12, 11)


def p(text, last=True):
    return {"type": "prompt", "voicePrompt": text, "last": last, "lang": "en-US"}


def said(out):
    return [m["token"] for m in out if m["type"] == "text"]


def test_full_pharmacy_call_with_blocks():
    s = Session(today=TODAY)
    assert s.handle({"type": "setup", "callSid": "CA1", "from": "+447700900011"}, 0) == []
    assert said(s.handle({"type": "dtmf", "digit": "1"}, 20)) == [ASK_WORRY]
    assert said(s.handle(p("That they'll get impatient."), 30)) == [ASK_SURE]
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
    assert msgs[-1] == ("That's the end of the practice call. You ordered your repeat prescription. "   # the task as a fact
                        "You were 7 out of ten sure they'd get impatient. Did that happen? Yes, no, or partly.")
    out = said(s.handle(p("No, they didn't."), 130))
    assert out == ["And did you say what you rang for? One yes, two no."]
    out = said(s.handle(p("Yes."), 132))
    assert out[0].startswith("So it didn't happen, and you ordered your repeat prescription. "
                             "That's worth remembering before the real call.")
    assert "busier receptionist" in out[0]                  # harder level offered, not forced
    out = s.handle(p("no thanks"), 135)
    assert out[-1]["type"] == "end"
    assert json.loads(out[-1]["handoffData"]) == {"ended": "done", "completed": True, "bridge": None}
    summ = s.summary()
    assert summ == {"scenario": "pharmacy", "completed": True, "worry": "impatient", "prediction": 7, "happened": "no",
                    "said_it": "yes", "real_call": None, "after": None, "felt": "better",
                    "requests": 0, "keypad_id": False, "readback_corrections": 0, "held_turns": 2, "slower": True, "halfway": 0, "levels_done": 1,
                    "stepped_out": 0, "ended": "done", "bridge": None}


def test_busier_level_only_on_consent_and_switches_voice(monkeypatch):
    monkeypatch.setenv("TYT_BUSY_VOICE", "voice-busy")
    s = Session(today=TODAY)
    s.handle({"type": "setup"}, 0)
    for d in "125":                                    # pharmacy, the worry "my name", 5 sure
        s.handle({"type": "dtmf", "digit": d}, 1)
    for t, line in enumerate(["repeat prescription", "Sam Lee", "the first of May 1991", "yes", "no thanks", "No.", "Yes."]):
        s.handle(p(line), 10 + t * 10)
    assert s.stage == "offer_level"
    out = s.handle({"type": "dtmf", "digit": "1"}, 90)
    assert "busier receptionist" in said(out)[0]                     # coach voice says it
    assert {"type": "config", "language": {"voice": "voice-busy"}} in out
    assert "Riverside Pharmacy, yep" in out[-1]["token"] and s.manner == "busy"
    assert out.index({"type": "config", "language": {"voice": "voice-busy"}}) < len(out) - 1
    # the busier receptionist still holds the floor through a block
    assert s.handle(p("I I need a"), 100) == []


def test_keypad_offered_at_the_dob_question_and_star_stops():
    s = Session(today=TODAY)
    s.handle({"type": "setup"}, 0)
    s.handle({"type": "dtmf", "digit": "2"}, 1)
    s.handle({"type": "dtmf", "digit": "#"}, 3)       # the worry question skipped: one key
    out = said(s.handle(p("I'd like to book an appointment"), 10))
    assert "keypad" not in out[0]                     # not before the question that needs it
    out = said(s.handle(p("Sam Lee"), 20))
    assert "date of birth" in out[0] and "keypad" in out[0]
    for d in "21031991":
        s.handle({"type": "dtmf", "digit": d}, 25)
    out = said(s.handle({"type": "dtmf", "digit": "#"}, 26))
    assert out == ["Thank you. That's the 21st of March, 1991?"]
    assert s.summary()["keypad_id"] is True
    out = s.handle({"type": "dtmf", "digit": "*"}, 30)
    assert out[-1]["type"] == "end"


def test_wrong_readback_offers_next_reading():
    s = Session(today=TODAY)
    s.handle({"type": "setup"}, 0)
    s.handle({"type": "dtmf", "digit": "3"}, 1)
    s.handle(p("Skip."), 3)
    s.handle(p("I lost my card"), 10)
    s.handle(p("Ana Silva"), 20)
    first = said(s.handle(p("one one one one ninety one"), 30))[0]
    second = said(s.handle(p("no"), 40))[0]
    assert first != second and "repeat" not in (first + second).lower()


# ---------------------------------------------------------------- opening

def _to_receptionist(s, scen="1", pred="4", t=0.0, worry="1"):
    s.handle({"type": "setup", "callSid": "CA1"}, t)
    s.handle({"type": "dtmf", "digit": scen}, t + 1)
    s.handle({"type": "dtmf", "digit": worry}, t + 1.5)
    return s.handle({"type": "dtmf", "digit": pred}, t + 2)


def test_opening_discloses_ai_names_the_caller_says_time_and_stop():
    low = INTRO.lower()
    assert "ai practice line" in low and "people who stammer" in low
    assert "take all the time you need" in low and "star" in low
    assert all(k in low for k in ("one", "two", "three"))


def test_receptionist_speaks_by_about_28_seconds_after_pickup_25_when_the_worry_is_skipped():
    """Pickup -> intro -> one key -> the worry, one key -> how sure, one key -> ring -> receptionist.
    Speech timed at the floor's own conservative 2.4 words/s, keys pressed as soon as each line
    ends. The worry and how sure cost 26 more words than "Zero to ten: how
    badly might it go?" (about 10 s at the coach's 2.6 words/s). Hash skips both, but only once
    the question has been heard (keys may cut it short; a first-time caller listens to it)."""
    def entry(keys):
        s = Session(today=TODAY, ring_url="https://h/ring.wav")
        t = len(INTRO.split()) / WORDS_PER_SECOND
        s.handle({"type": "setup"}, 0)
        out = s.handle({"type": "dtmf", "digit": "1"}, t)
        for k in keys:
            t += len(said(out)[-1].split()) / WORDS_PER_SECOND
            out = s.handle({"type": "dtmf", "digit": k}, t)
        assert "Riverside Pharmacy" in said(out)[0]
        return t + RING_S
    assert entry("26") <= 28.5            # the old one-key entry was 17.6 s
    assert entry("#") <= 25.5


def test_prediction_is_one_key_and_ten_is_one_then_zero():
    s = Session(today=TODAY)
    out = _to_receptionist(s, pred="7")
    assert s.worry == "impatient" and s.prediction == 7 and said(out)   # no wait after a single key
    s = Session(today=TODAY)
    _to_receptionist(s, pred="1")
    assert s.stage == "predict"                                 # "1" might be the start of "10"
    assert said(s.handle({"type": "dtmf", "digit": "0"}, 3)) and s.prediction == 10
    s = Session(today=TODAY)
    _to_receptionist(s, pred="1")
    assert s.tick(2 + ONE_WAIT_S - 0.5) == []
    out = s.tick(2 + ONE_WAIT_S)
    assert s.prediction == 1 and "Riverside Pharmacy" in said(out)[0]


def test_receptionist_has_its_own_voice_and_a_ring_by_default(monkeypatch):
    for k in ("TYT_COACH_VOICE", "TYT_RECEPTIONIST_VOICE", "TYT_BUSY_VOICE"):
        monkeypatch.delenv(k, raising=False)
    s = Session(today=TODAY, ring_url="https://h/ring.wav")
    out = _to_receptionist(s)
    kinds = [m["type"] for m in out]
    assert out[kinds.index("config")] == {"type": "config", "language": {"voice": RECEPTIONIST_VOICE}}
    assert out[kinds.index("play")] == {"type": "play", "source": "https://h/ring.wav"}
    # voice change before the ring, the ring before the receptionist's first word
    assert kinds.index("config") < kinds.index("play") < kinds.index("text")
    assert RECEPTIONIST_VOICE != COACH_VOICE
    # the floor counts silence from after the ring and the greeting, not from the key press
    greeting = said(out)[0]
    assert abs(s.floor.silence_started - (2 + RING_S + len(greeting.split()) / WORDS_PER_SECOND)) < 1e-6
    # back to the coach voice for the debrief, without a ring
    for t, line in enumerate(["repeat prescription", "Sam Lee", "the first of May 1991", "yes"]):
        s.handle(p(line), 10 + t * 10)
    out = s.handle(p("no thanks"), 60)
    coach = {"type": "config", "language": {"voice": COACH_VOICE}}
    assert coach in out and "play" not in [m["type"] for m in out]
    assert out.index(coach) < [i for i, m in enumerate(out) if "end of the practice call" in m.get("token", "")][0]
    assert "Have a good day" in out[0]["token"]                 # receptionist signs off in her voice first


def test_star_mid_call_says_goodbye_in_the_coach_voice():
    s = Session(today=TODAY)
    _to_receptionist(s)
    out = s.handle({"type": "dtmf", "digit": "*"}, 5)
    assert out[0] == {"type": "config", "language": {"voice": COACH_VOICE}} and out[-1]["type"] == "end"


def test_no_ring_without_a_public_host_and_one_voice_when_switched_off(monkeypatch):
    monkeypatch.setenv("TYT_RECEPTIONIST_VOICE", "off")
    s = Session(today=TODAY)
    out = _to_receptionist(s)
    assert [m["type"] for m in out] == ["text"]


def test_nudges_at_the_dob_question_never_mention_keys():
    """Silence after "your date of birth?": the STAMMA ladder, but no keypad and no
    "press two" (keys there are the date, and the keypad is never offered mid-block)."""
    s = Session(today=TODAY)
    _to_receptionist(s)
    s.handle(p("repeat prescription"), 10)
    s.handle(p("Sam Lee"), 20)
    nudges = said([m for t in range(21, 200) for m in s.tick(float(t))])
    assert nudges[:2] == [NUDGE_1, NUDGE_2_TYPING] and NUDGE_2 not in nudges
    assert not any(w in n.lower() for n in nudges for w in ("keypad", "type", "press"))


# ---------------------------------------------------------------- adaptive patience (fix 6)

def _patience(out):
    return [m["session"] for m in out if m["type"] == "config" and "session" in m]


def test_patience_is_short_for_yes_no_and_long_for_open_questions(monkeypatch):
    monkeypatch.delenv("TYT_RELAY_DEFAULTS", raising=False)
    s = Session(today=TODAY)
    assert _patience(_to_receptionist(s)) == []                 # reason: TwiML's long patience stays
    assert _patience(s.handle(p("repeat prescription"), 10)) == []   # name: long
    out = s.handle(p("Sam Lee"), 20)
    assert _patience(out) == []                                  # date of birth: long
    out = s.handle(p("the first of May 1991"), 30)               # read-back waits for yes/no
    assert _patience(out) == [PATIENCE["quick"]]
    assert out.index({"type": "config", "session": PATIENCE["quick"]}) < len(out) - 1   # before the question
    out = s.handle(p("Yes, it is."), 40)                         # "Anything else?" is open again
    assert _patience(out) == [PATIENCE["long"]]
    s.handle(p("no thanks"), 50)
    assert _patience(s.handle(p("Partly."), 55)) == []           # did you say what you rang for? long, as the debrief
    out = s.handle(p("Yes."), 60)                                # level offer: yes/no
    assert _patience(out) == [PATIENCE["quick"]]


def test_quick_patience_still_holds_a_cut_off_yes():
    s = Session(today=TODAY)
    _to_receptionist(s)
    for t, line in enumerate(["repeat prescription", "Sam Lee", "the first of May 1991"]):
        s.handle(p(line), 10 + t * 10)
    assert s.patience == "quick"
    assert s.handle(p("y"), 45) == []                            # Relay ended the turn early: we hold
    out = said(s.handle(p("yes"), 52))
    assert "ready to collect" in out[0]


def test_patience_values_are_inside_twilio_documented_ranges():
    for v in PATIENCE.values():
        assert 100 <= v["turnMinSilence"] <= 2000
        assert 600 <= v["speechTimeout"] <= 5000
        assert v["speechTimeout"] >= v["turnMinSilence"] + 300
        assert 0.5 <= v["eotThreshold"] <= 0.9
    assert PATIENCE["quick"]["speechTimeout"] < PATIENCE["long"]["speechTimeout"]


def test_bench_baseline_sends_no_patience_changes(monkeypatch):
    monkeypatch.setenv("TYT_RELAY_DEFAULTS", "1")
    s = Session(today=TODAY)
    _to_receptionist(s)
    outs = []
    for t, line in enumerate(["repeat prescription", "Sam Lee", "the first of May 1991", "yes"]):
        outs += s.handle(p(line), 10 + t * 10)
    assert _patience(outs) == []


# ---------------------------------------------------------------- "Anything else?" (fix 8)

def test_anything_else_keeps_going_until_no_and_says_back_the_request():
    s = Session(today=TODAY)
    _to_receptionist(s)
    for t, line in enumerate(["repeat prescription", "Sam Lee", "the first of May 1991"]):
        s.handle(p(line), 10 + t * 10)
    assert "Anything else?" in said(s.handle(p("yes"), 40))[0]
    out = said(s.handle(p("can I have it de de delivered to my new flat"), 50))
    assert out == ["You asked: can you have it delivered to your new flat. "
                   "I've noted that, and it'll be checked for you. Anything else?"]
    assert s.stage == "call"                                     # the call did not end on the question
    out = said(s.handle(p("yes"), 60))
    assert "what else" in out[0].lower() and s.stage == "call"
    out = said(s.handle(p("and is it open on Sunday"), 70))
    assert out[0].startswith("You asked: is it open on sunday.")
    out = said(s.handle(p("no that's all thanks"), 80))
    assert out[0] == "No problem. Have a good day." and "You ordered your repeat prescription." in out[-1]
    assert s.summary()["requests"] == 2


def test_a_spelled_name_is_taken_at_once_and_the_call_moves_on():
    s = Session(today=TODAY)
    _to_receptionist(s)

    def caller(words, t):
        out = s.handle({"type": "prompt", "voicePrompt": words, "last": True}, t)
        for k in range(1, 5):
            out += s.tick(t + k * 0.5)
        return out

    caller("I'd like to pick up my prescription.", 20.0)
    assert s.call.stage == "name"
    out = caller("Harper. H, A, R, P, E, R.", 35.0)
    assert s.call.name == "Harper" and s.call.stage == "dob"
    assert "date of birth" in said(out)[0]


def test_press_two_is_offered_only_where_two_means_more_time():
    """At the menu two is the doctor's call and in the prediction it is a number, so the
    second nudge offers no key there. During the practice call one two asks for more time."""
    s = Session(today=TODAY)
    s.handle({"type": "setup"}, 0)
    out = []
    for t in range(1, 200):
        out += s.tick(float(t))
    assert NUDGE_2 not in said(out) and NUDGE_2_TYPING in said(out) and s.stage == "menu"
    assert "press two" in NUDGE_2 and "twice" not in NUDGE_2 and "two" not in NUDGE_2_TYPING


def test_the_receptionist_may_not_say_no_rush_or_take_your_time_but_the_coach_says_take_the_time_you_need():
    from tyt.receptionist import check_wording
    from tyt.session import DISCLOSE_ACK, OWN_ASK
    for bad in ("No rush at all.", "Take your time.", "In your own time, then."):
        assert check_wording(bad), bad
    assert not check_wording(DISCLOSE_ACK) and not check_wording(OWN_ASK) and not check_wording(INTRO)
    assert "Press star at any time to stop." in INTRO
