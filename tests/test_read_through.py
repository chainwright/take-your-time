"""What reading six whole conversations as the caller turned up.

Each test is a moment from those conversations where the line said something a person
who stammers would wince at, or missed what they said.
"""
import pytest

from tyt import care
from tyt.floor import HOLD_ACK, NUDGE_1
from tyt.receptionist import _as_request
from tyt.session import (ASK_AFTER, ASK_SURE, ASK_WORRY, HAPPENED_KEYS, OFFER_BUSIER, OFFER_KEYS, OFFER_SAME,
                         Session)

from test_loop import TODAY, key, p, said, to_debrief


def at(stage, scen="1"):
    """A call that has reached `stage` of the receptionist's questions. Returns (session, clock)."""
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1"}, 0.0)
    s.handle(key(scen), 16.0)
    s.handle(key("1"), 18.0)                        # the worry
    s.handle(key("6"), 20.0)
    t = 30.0
    for name, line in [("name", "I'd like to order my repeat prescription, please."), ("dob", "Daniel Harper."),
                       ("confirm_dob", "The third of March nineteen eighty five."), ("done", "Yes.")]:
        if s.call.stage == stage:
            break
        s.handle(p(line), t)
        t += 10.0
    assert s.call.stage == stage
    return s, t


# ---------------------------------------------------------------- the caller's own words
# They are no longer said back ("Now you say it went okay" is gone with the worry question):
# what they still decide is the felt, and with it which call is offered next.
OKAY = ["It was okay.", "Okay, I guess.", "It was fine.", "Pretty good.", "It went well.", "Alright."]
HARD = ["It was hard.", "Quite difficult.", "That was tough.", "It was awful.", "Pretty bad.", "Not great.",
        "It didn't go well."]


@pytest.mark.parametrize("answer", OKAY)
def test_okay_after_a_skipped_worry_is_okay_and_not_better_than_expected(answer):
    s, _, t = to_debrief(worry="#")
    out = said(s.handle(p(answer), t))
    assert out == ["Thanks for telling me. " + OFFER_BUSIER]   # a call that went okay may be tried a step up
    assert s.summary()["felt"] == "okay"


@pytest.mark.parametrize("answer", OKAY + ["Better than I thought.", "About what I expected."])
def test_how_it_went_is_not_an_answer_to_did_that_happen(answer):
    s, _, t = to_debrief(worry="1", sure="5")
    assert said(s.handle(p(answer), t)) == [HAPPENED_KEYS]
    assert s.stage == "happened" and s.happeneds == [] and s.summary()["felt"] is None


@pytest.mark.parametrize("answer", HARD)
def test_hard_after_a_skipped_worry_is_hard_and_never_steps_up(answer):
    s, _, t = to_debrief(worry="#")
    out = said(s.handle(p(answer), t))
    # never a harder call after a hard one; and the same words as on the worry path (21.12)
    assert out == ["Thanks for telling me. One hard practice is not a forecast for the real call. " + OFFER_SAME]
    assert s.summary()["felt"] == "hard"


@pytest.mark.parametrize("answer", HARD)
def test_hard_said_to_did_that_happen_is_hard(answer):
    s, _, t = to_debrief(worry="1", sure="5")
    out = said(s.handle(p(answer), t))
    assert out == ["Thanks for telling me. One hard practice is not a forecast for the real call. " + OFFER_SAME]
    assert s.summary()["felt"] == "hard"


@pytest.mark.parametrize("answer, felt, offer", [("Better than I thought.", "better", OFFER_BUSIER),
                                                 ("Not as bad as I expected.", "better", OFFER_BUSIER),
                                                 ("It was worse than I thought.", "worse", OFFER_SAME),
                                                 ("Harder than I expected.", "worse", OFFER_SAME),
                                                 ("About what I expected.", "same", OFFER_SAME)])
def test_a_comparison_still_sets_the_felt_and_the_offer(answer, felt, offer):
    s, _, t = to_debrief(worry="#")
    hard = " One hard practice is not a forecast for the real call." if felt == "worse" else ""
    assert said(s.handle(p(answer), t)) == ["Thanks for telling me." + hard + " " + offer]
    assert s.summary()["felt"] == felt


def test_after_a_hard_call_the_goodbye_leaves_the_real_call_to_the_caller():
    s, _, t = to_debrief(worry="#")
    s.handle(p("It was hard."), t)
    out = said(s.handle(p("No thanks."), t + 30))
    assert out == ["Okay. The real call can wait until you choose. You can call back any time. Bye for now."]


# ------------------------------------------------------------ the last thing the line says
def second_call_done(worry="#"):
    s, _, t = to_debrief(worry=worry)
    if worry == "#":
        s.handle(p("about a three"), t)
    else:
        s.handle(p("No."), t)                         # it did not happen
        s.handle(p("Yes."), t + 10)                   # and they said what they rang for
    assert s.stage == "offer_level"
    s.handle(key("1"), t + 30)
    for i, line in enumerate(["repeat prescription", "Sam Lee", "the first of May 1991", "yes"]):
        s.handle(p(line), t + 40 + 10 * i)
    s.handle(p("no that's all"), t + 80)
    assert s.stage == ("debrief" if worry == "#" else "happened") and s.calls_done == 2
    return s, t + 100


@pytest.mark.parametrize("worry, answer", [
    ("#", "It went better than I thought."), ("#", "about a two"), ("#", "It was okay."), ("#", "The same."),
    ("#", "It was hard."), ("#", "Worse than I thought. A nine."), ("#", "I don't know."), ("#", "[key] 4"),
    ("1", "No."), ("1", "Partly."), ("1", "Yes."), ("1", "It was hard."), ("1", "[key] 1"), ("1", "[key] 3")])
def test_the_last_words_name_the_real_call_once_and_still_point_at_it(worry, answer):
    s, t = second_call_done(worry)
    msg = key(answer[-1]) if answer.startswith("[key]") else p(answer)
    out = said(s.handle(msg, t))
    assert len(out) == 1 and s.stage == "over"
    assert out[0].count("real call") == 1, out[0]
    assert out[0].endswith("Bye for now.")


def test_after_the_second_call_better_ends_on_trying_it():
    s, t = second_call_done("#")
    out = said(s.handle(p("It went better than I thought."), t))[0]
    assert out == "Thanks for telling me. If you can, make the real call today, while this one is fresh. Bye for now."
    s, t = second_call_done("1")
    out = said(s.handle(p("No."), t))[0]
    assert out == ("This time it didn't happen. That's worth remembering before the real call. "
                   "If you can, try it today. Bye for now.")
    s, t = second_call_done("1")
    out = said(s.handle(p("Partly."), t))[0]
    assert out == ("The first time it didn't happen. This time it partly happened. You still got it done. "
                   "That's the part to take into the real call. If you can, try it today. Bye for now.")


# ------------------------------------------------- a stammered "I can't" is still "I can't"
@pytest.mark.parametrize("words, kind", [
    ("I I can't do this. Sorry.", "stop"), ("I, I can't do this, sorry.", "stop"), ("I c can't do this", "stop"),
    ("I I I can't do this", "stop"), ("S s stop.", "stop"), ("I can't do this. Sorry. Sorry.", "stop"),
    ("St stop please. Sorry.", "stop"), ("I want want to stop", "stop"), ("It's too too much. Sorry.", "stop"),
    ("I I need help.", "help?"), ("I, I need help.", "help?"), ("H help me. Sorry.", "help?"),
    ("I I don't know what to say.", "help"), ("I don't know what to to say, sorry", "help"),
    ("C can I have a minute?", "pause"), ("Hold hold on.", "pause"), ("W wait. Sorry.", "pause"),
])
def test_repeated_sounds_and_a_trailing_sorry_do_not_hide_what_was_asked(words, kind):
    assert care.signal(words) == kind


@pytest.mark.parametrize("words", ["I can't do Thursday. Sorry.", "My name is Sam Sam Lee.", "Sorry.", "Sorry, sorry.",
                                   "Help with with my prescription, please.", "I I need a repeat prescription.",
                                   "the the third of March", "No no, that's all.", "S Sam Lee"])
def test_ordinary_stammered_answers_are_still_answers(words):
    assert care.signal(words) is None


def test_a_stammered_i_cant_stops_the_role_in_the_middle_of_the_call():
    s, t = at("name", "3")
    out = said(s.handle(p("I I can't do this. Sorry."), t))
    assert out == [care.STEP_OUT] and s.stage == "stepped_out"
    assert s.call.stage == "name" and s.call.name is None        # it was not taken as the name


def test_a_stammered_request_for_help_stops_the_role():
    s, t = at("name", "2")
    out = said(s.handle(p("I I need help."), t))
    assert len(out) == 1 and "I've stopped the practice call for a moment." in out[0]
    assert said(s.handle(p("Finish."), t + 20))[-1].startswith("Okay, stopping here.")


# ------------------------------------------------- "Hi." and "Sorry." are not the answer
@pytest.mark.parametrize("hello", ["Hi.", "Hello.", "Hi there.", "Good morning.", "Oh, hello. Hi.", "Hi, sorry."])
def test_a_greeting_alone_is_not_the_reason_for_calling(hello):
    s, t = at("reason")
    assert s.handle(p(hello), t) == [] and s.call.stage == "reason"
    out = said(s.handle(p("I'd like to order my repeat prescription."), t + 8))
    assert out == ["Sure. Can I take your name, please?"]


def test_a_greeting_that_stands_as_a_partial_is_waited_on_like_a_block():
    s, t = at("reason")
    s.handle(p("Hi.", last=False), t)
    for i in range(1, 14 * 4):                      # 14 s: nothing from the line
        assert s.tick(t + i * 0.25) == []
    assert s.call.stage == "reason"
    assert said(s.tick(t + 15.25)) == [NUDGE_1]


@pytest.mark.parametrize("stage", ["reason", "name", "dob", "confirm_dob", "done"])
@pytest.mark.parametrize("sorry", ["Sorry.", "Sorry", "I'm sorry.", "Sorry, sorry.", "Sorry about that.", "Excuse me."])
def test_an_apology_alone_is_not_an_answer_at_any_question(stage, sorry):
    s, t = at(stage)
    assert s.handle(p(sorry), t) == [] and s.call.stage == stage


def test_the_name_that_follows_an_apology_is_only_the_name():
    s, t = at("name")
    s.handle(p("Sorry."), t)
    s.handle(p("D Daniel Harper."), t + 6)
    assert s.call.name == "Daniel Harper" and s.call.stage == "dob"


def test_sorry_over_a_question_that_was_cut_off_still_gets_the_question_again():
    s, t = at("name")                               # the line is asking for the date of birth
    s.handle(p("Daniel Harper."), t)
    s.handle({"type": "interrupt", "utteranceUntilInterrupt": "Thanks. And"}, t + 0.8)
    s.handle(p("Sorry", last=False), t + 0.9)
    assert s.handle(p("Sorry"), t + 3.0) == []
    out = []
    for i in range(1, 40):
        out += said(s.tick(t + 3.0 + i * 0.25))
    assert len(out) == 1 and out[0].startswith("I'm still here. I was asking for your date of birth.")
    assert s.call.stage == "dob"


# --------------------------------------------------------- "Sorry, what was that?"
@pytest.mark.parametrize("words", ["Sorry, what was that?", "Sorry?", "Pardon?", "What?", "Can you repeat that?",
                                   "Could you say that again, please?", "Say that again?", "I didn't catch that.",
                                   "W what was that?", "Sorry, I didn't hear you."])
def test_asked_to_say_it_again_the_receptionist_says_the_question_again(words):
    s, t = at("name")
    out = s.handle(p(words), t)
    assert said(out) == ["Sure. Can I take your name, please?"]
    assert s.call.stage == "name" and s.call.name is None
    assert "_voice" not in out[-1]           # word for word as scripted: no model, no wait


def test_asked_again_at_the_date_of_birth_the_whole_question_comes_back_with_the_keypad():
    s, t = at("dob")
    out = said(s.handle(p("Sorry, what was that?"), t))
    assert out == ["Thanks. And your date of birth? Say it, or type it on the keypad: day, month, year, then hash."]
    assert "[keypad]" not in str(s.transcript)
    assert said(s.handle(p("The third of March 1985."), t + 9)) == ["Thank you. That's the 3rd of March, 1985?"]


def test_asked_again_at_the_read_back_the_date_is_read_again_and_not_confirmed():
    s, t = at("confirm_dob")
    out = said(s.handle(p("Sorry?"), t))
    assert out == ["Thank you. That's the 3rd of March, 1985?"] and s.call.stage == "confirm_dob"


def test_asked_again_before_the_call_the_coach_asks_the_worry_and_then_the_number_again():
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1"}, 0.0)
    s.handle(key("1"), 16.0)
    out = said(s.handle(p("Sorry, what was that?"), 24.0))
    assert out == [ASK_WORRY] and s.stage == "worry" and s.worry is None
    s.handle(key("1"), 30.0)
    out = said(s.handle(p("Sorry, what was that?"), 34.0))
    assert out == [ASK_SURE] and s.stage == "predict" and s.prediction is None


def test_asked_again_after_the_call_the_coach_asks_the_short_question_again():
    s, _, t = to_debrief(worry="#")
    out = said(s.handle(p("Sorry, what was the question?"), t))
    assert out == [ASK_AFTER] and s.stage == "debrief" and s.afters == []
    s, _, t = to_debrief(worry="1")
    out = said(s.handle(p("Sorry, what was the question?"), t))
    assert out == ["You were 7 out of ten sure they'd get impatient. Did that happen? Yes, no, or partly."]
    assert s.stage == "happened" and s.happeneds == []
    s.handle(p("No."), t + 10)
    out = said(s.handle(p("Sorry, what was the question?"), t + 20))
    assert out == ["And did you say what you rang for? One yes, two no."] and s.stage == "said_it"


def test_hello_with_a_question_mark_gets_the_greeting_again():
    s, t = at("reason")
    assert said(s.handle(p("Hello?"), t)) == ["Riverside Pharmacy, how can I help?"]
    assert s.call.stage == "reason"


def test_asked_again_at_the_offer_the_whole_offer_comes_back():
    s, _, t = to_debrief(worry="#")
    s.handle(p("about a three"), t)
    assert said(s.handle(p("Sorry, what was that?"), t + 30)) == [OFFER_BUSIER] and s.stage == "offer_level"


def test_asked_again_is_answered_without_waiting_for_relay_to_end_the_turn():
    s, t = at("name")
    s.handle(p("Sorry, what was that?", last=False), t)
    out = []
    for i in range(1, 12):
        out += said(s.tick(t + i * 0.25))
    assert out == ["Sure. Can I take your name, please?"]


def test_a_request_that_only_sounds_like_asking_again_is_still_a_request():
    s, t = at("done")
    out = said(s.handle(p("What time do you close?"), t))
    assert out[0].startswith("You asked: what time do you close.")


# --------------------------------------------------------------- "I don't know" is not no
@pytest.mark.parametrize("words", ["Um, I don't know.", "I don't know.", "I'm not sure.", "Maybe."])
def test_not_sure_at_the_offer_gets_the_two_keys_not_a_goodbye(words):
    s, _, t = to_debrief(worry="#")
    s.handle(p("about a three"), t)
    out = said(s.handle(p(words), t + 30))
    assert out == [OFFER_KEYS] and s.stage == "offer_level"


@pytest.mark.parametrize("words", ["I don't think so.", "No thanks.", "I don't want to.", "Not now.",
                                   "Okay, I'd like to stop.", "Yeah, no more today.", "I'd rather not."])
def test_no_at_the_offer_is_still_no(words):
    s, _, t = to_debrief(worry="#")
    s.handle(p("about a three"), t)
    out = s.handle(p(words), t + 30)
    if words == "I don't want to.":            # "...be here any more" may follow: the goodbye waits six seconds
        assert out == [] and s.stage == "offer_level"
        out = s.tick(t + 36.5)
    assert out[-1]["type"] == "end"


@pytest.mark.parametrize("words", ["I think so.", "I'd like to.", "Go on then.", "Yes please.", "Okay."])
def test_yes_at_the_offer_in_words_that_end_like_a_block_is_still_yes(words):
    s, _, t = to_debrief(worry="#")
    s.handle(p("about a three"), t)
    out = said(s.handle(p(words), t + 30))
    assert out[0] == "Okay. Same call, busier receptionist." and s.stage == "call" and s.level == 2


def test_a_cut_off_start_at_the_offer_is_still_held():
    s, _, t = to_debrief(worry="#")
    s.handle(p("about a three"), t)
    assert s.handle(p("I'd like"), t + 30) == [] and s.stage == "offer_level"


# ----------------------------------------------------------- the request, said back cleanly
@pytest.mark.parametrize("words, req", [
    ("actually one more thing can it be in the morning", "can it be in the morning"),
    ("one more thing can it be delivered to my house", "can it be delivered to your house"),
    ("oh and also could i get a text when it's ready", "could you get a text when it's ready"),
    ("yes one other thing do you open on sundays", "do you open on sundays"),
    ("one more thing", ""), ("actually one more thing", ""),
])
def test_the_lead_in_is_not_part_of_the_request(words, req):
    assert _as_request(words) == req


# ---------------------------------------------------- two-two while the date is being typed
def test_two_two_and_then_nothing_at_the_date_of_birth_is_the_request_for_more_time():
    s, t = at("dob")
    s.handle(key("2"), t)
    assert s.handle(key("2"), t + 0.4) == []
    out = []
    for i in range(1, 30 * 4):
        out += said(s.tick(t + 0.4 + i * 0.25))
    assert out == [HOLD_ACK]                         # and no "I'm still here" for the two minutes asked for
    for d in "01051991":
        s.handle(key(d), t + 40)
    assert said(s.handle(key("#"), t + 41)) == ["Thank you. That's the 1st of May, 1991?"]


def test_a_date_that_starts_with_twenty_two_typed_slowly_is_still_that_date():
    s, t = at("dob")
    for i, d in enumerate("22"):
        s.handle(key(d), t + 0.4 * i)
    for i in range(1, 5 * 4):
        s.tick(t + 0.4 + i * 0.25)
    for d in "051991":
        s.handle(key(d), t + 6)
    assert said(s.handle(key("#"), t + 7)) == ["Thank you. That's the 22nd of May, 1991?"]


def test_two_two_typed_straight_into_a_date_gets_no_wait_message():
    s, t = at("dob")
    out = []
    for i, d in enumerate("22051991"):
        out += said(s.handle(key(d), t + 0.5 * i))
        out += said(s.tick(t + 0.5 * i + 0.25))
    assert out == []


def test_a_stray_key_before_the_typed_date_does_not_spoil_it():
    s, t = at("dob")
    s.handle(key("5"), t)
    for d in "03031985":
        s.handle(key(d), t + 20)
    assert said(s.handle(key("#"), t + 21)) == ["Thank you. That's the 3rd of March, 1985?"]
    assert s.summary()["keypad_id"] is True


# ------------------------------------------------- went on after the line had answered
# A block after a sentence that sounded finished: the line replies 2.5 s after "…my repeat
# prescription, please." The caller goes on and stops the next question before it is asked.
# Those words belong to the answer before. They used to become the caller's name, or got
# "I missed part of that".
def cut(s, t, played):
    """The caller's sound stops the line after `played`."""
    return s.handle({"type": "interrupt", "utteranceUntilInterrupt": played, "durationUntilInterruptMs": 900}, t)


@pytest.mark.parametrize("more", ["And could it be delivered?", "Um, and the inhaler too.", "Please.", "Thank you.",
                                  "For my mother.", "Is that okay?"])
def test_going_on_with_the_request_over_the_name_question_is_not_the_name(more):
    s, t = at("name")                                     # "Sure. Can I take your name, please?" asked at t - 10
    s2, _ = at("reason")
    asked = said(s2.handle(p("I'd like to order my repeat prescription, please."), 30.0))
    assert asked == ["Sure. Can I take your name, please?"]
    cut(s2, 31.0, "Sure. Can I")
    out = s2.handle(p(more), 33.5)
    assert said(out) == ["Sure. Can I take your name, please?"] and "_voice" not in out[-1]
    assert s2.call.stage == "name" and s2.call.name is None
    assert said(s2.handle(p("Daniel Harper."), 45.0))[0].startswith("Thanks. And your date of birth?")
    assert s2.call.name == "Daniel Harper"


def test_the_name_said_over_the_question_by_someone_who_knew_it_was_coming_is_the_name():
    s, _ = at("reason")
    s.handle(p("I'd like to order my repeat prescription, please."), 30.0)
    cut(s, 31.0, "Sure. Can I")
    assert said(s.handle(p("Daniel Harper."), 33.5))[0].startswith("Thanks. And your date of birth?")
    assert s.call.name == "Daniel Harper"                 # never asked for twice


@pytest.mark.parametrize("name", ["Will Smith.", "Can Yilmaz.", "So Yeon Kim.", "It's Daniel Harper.", "My name is S Sam Lee."])
def test_names_that_begin_like_ordinary_words_are_still_names(name):
    s, _ = at("reason")
    s.handle(p("I'd like to order my repeat prescription, please."), 30.0)
    cut(s, 31.0, "Sure. Can I")
    assert said(s.handle(p(name), 33.5))[0].startswith("Thanks. And your date of birth?")


def test_on_the_second_call_the_question_can_be_said_again_too():
    s, _, t = to_debrief(worry="#")
    s.handle(p("about a three"), t)
    s.handle(key("1"), t + 30)                              # the busier receptionist
    assert s.stage == "call" and s.level == 2 and s.call.stage == "reason"
    s._went_on_at = (0, "name")                             # as the first call would have left it
    asked = said(s.handle(p("Repeat prescription, please."), t + 40))
    cut(s, t + 41, asked[0].split()[0])
    assert said(s.handle(p("And the inhaler."), t + 43)) == asked and s.call.stage == "name"


def test_the_question_is_said_again_once_not_in_a_loop():
    s, _ = at("reason")
    s.handle(p("I'd like to order my repeat prescription, please."), 30.0)
    cut(s, 31.0, "Sure. Can I")
    assert said(s.handle(p("And the inhaler."), 33.5)) == ["Sure. Can I take your name, please?"]
    cut(s, 34.5, "Sure. Can I")
    assert said(s.handle(p("And the cream."), 37.0)) == ["Sure. Can I take your name, please?"]      # not the name "The Cream"
    cut(s, 38.0, "Sure. Can I")
    assert said(s.handle(p("And the tablets."), 40.5))[0].startswith("Thanks. And your date of birth?")


def test_the_rest_of_the_name_over_the_date_question_is_the_rest_of_the_name():
    s, _ = at("name")
    asked = said(s.handle(p("My name is Daniel."), 40.0))
    assert asked[0].startswith("Thanks. And your date of birth?")
    cut(s, 41.0, "Thanks. And your")
    out = s.handle(p("Harper."), 43.5)
    assert said(out) == [asked[0]] and "_voice" not in out[-1]         # the question, not "I missed part of that"
    assert s.call.stage == "dob" and s.call.name == "Daniel Harper"
    assert said(s.handle(p("The third of March nineteen eighty five."), 60.0)) == ["Thank you. That's the 3rd of March, 1985?"]


def test_a_date_said_over_the_date_question_is_the_date():
    s, _ = at("name")
    s.handle(p("Daniel Harper."), 40.0)
    cut(s, 41.0, "Thanks. And your")
    assert said(s.handle(p("The third of March nineteen eighty five."), 46.0)) == ["Thank you. That's the 3rd of March, 1985?"]


def test_the_surname_after_the_whole_date_question_is_not_a_missed_date():
    """Until 26.12 both got "Sorry, I missed part of that": a block on the surname outlasts the question."""
    s, _ = at("name")
    asked = said(s.handle(p("Daniel Harper."), 40.0))
    assert said(s.handle(p("Harper."), 55.0)) == asked and s.call.name == "Daniel Harper"
    assert said(s.handle(p("Harper."), 70.0)) == ["Sorry, I missed part of that. Could you give me the day, month and year again?"]
    s, _ = at("name")
    s.handle(p("Daniel Harper."), 40.0)
    cut(s, 43.0, "Thanks. And your date of birth? Say it, or")        # the question was out, the keypad offer was not
    assert said(s.handle(p("Harper."), 45.0)) == asked and s.call.name == "Daniel Harper"
