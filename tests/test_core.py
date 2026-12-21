from datetime import date

from tyt.floor import Floor, NUDGE_1, NUDGE_2, NUDGE_REPEAT, HOLD_ACK
from tyt.normalize import collapse, looks_unfinished, digit_candidates, parse_date

TODAY = date(2026, 12, 11)


def test_collapse_repetitions_and_fillers():
    assert collapse("M m my my name is um Ja Ja James") == "my name is james"
    assert collapse("I I need a a repeat prescription") == "i need a repeat prescription"


def test_unfinished_turns():
    assert looks_unfinished("my date of birth is")
    assert looks_unfinished("I'd like to book an")
    assert looks_unfinished("um")
    assert looks_unfinished("p")
    assert not looks_unfinished("I need a repeat prescription")
    assert looks_unfinished("Hi. I I need to move.")          # Roma's call 21.12: the object was still to come
    assert looks_unfinished("I'd like to change")
    assert not looks_unfinished("I need to move my check-up on Thursday.")
    assert not looks_unfinished("I need to change it.")
    assert looks_unfinished("Any.") and looks_unfinished("Next")
    assert not looks_unfinished("Any morning next week.") and not looks_unfinished("I don't have any.")
    assert not looks_unfinished("My name's Sarah Collins and I have a prescription to collect.")
    assert not looks_unfinished("no")


def test_digit_candidates_keep_real_repeats():
    c = digit_candidates("one one one nine", length=4)
    assert c == ["1119"]
    c = digit_candidates("four four five", length=2)
    assert c == ["45"]
    assert "445" in digit_candidates("four four five")


def test_parse_date_words():
    r = parse_date("my date of birth is the th third of March nineteen eighty five", TODAY)
    assert r and r[0].value == date(1985, 3, 3)
    assert r[0].text == "the 3rd of March, 1985"


def test_parse_date_month_first_and_numeric():
    assert parse_date("March 21st 1990", TODAY)[0].value == date(1990, 3, 21)
    vals = [x.value for x in parse_date("three three eighty five", TODAY)]
    assert date(1985, 3, 3) in vals


def test_parse_date_none_when_partial():
    assert parse_date("the third of", TODAY) == []


def test_floor_holds_unfinished_then_replies_whole():
    f = Floor()
    f.agent_said("Can I take your date of birth?", now=0)
    assert f.on_prompt("my date of birth is", last=True, now=5) == []
    acts = f.on_prompt("the third of March 1985", last=True, now=17)
    assert acts[0].kind == "reply"
    assert acts[0].text == "my date of birth is the third of March 1985"


def test_silence_ladder_never_hangs_up():
    f = Floor()
    f.agent_said("What can I help with?", now=0)   # ~2 s of speech
    said = []
    for t in range(1, 400):
        for a in f.tick(float(t)):
            assert a.kind == "say"
            said.append((t, a.text))
    texts = [s for _, s in said]
    assert texts[0] == NUDGE_1 and texts[1] == NUDGE_2 and NUDGE_REPEAT in texts
    first_t = said[0][0]
    assert first_t >= 15 + 2        # at least 15 s after we stopped talking
    assert said[1][0] - 2 >= 45      # second offer after 45 s of silence
    assert all(a.kind != "end" for t in range(400, 2000) for a in f.tick(float(t)))


def test_caller_sound_resets_silence():
    f = Floor()
    f.agent_said("Hello", now=0)
    assert f.tick(14) == []
    f.on_prompt("I", last=False, now=14)
    assert f.tick(20) == []
    assert f.tick(29.5)[0].text == NUDGE_1


def test_two_holds_silence_and_the_old_two_two_is_not_answered_twice():
    f = Floor()
    f.agent_said("Hello", now=0)
    assert f.on_dtmf("2", now=3)[0].text == HOLD_ACK
    assert f.on_dtmf("2", now=4) == []           # "2 2", the old way: one "I'll wait"
    assert all(f.tick(float(t)) == [] for t in range(5, 120))
    assert f.on_dtmf("2", now=200)[0].text == HOLD_ACK   # asked again later: answered again


def test_star_ends_and_keypad_only_while_dob_is_asked():
    f = Floor()
    assert f.on_dtmf("*", now=1)[0].kind == "end"
    g = Floor()
    for d in "0303":
        assert g.on_dtmf(d, now=1) == []
    assert g.on_dtmf("#", now=2) == []          # no date-of-birth question open: ignored
    h = Floor(collecting_digits=True)
    for d in "03031985":
        h.on_dtmf(d, now=1)
    assert h.on_dtmf("#", now=2)[0].text == "[keypad] 03031985"


def test_unfinished_on_real_asr_fragments():
    # Live call 14.12 (ConversationRelay + Deepgram): "It's the th" + 9 s block came
    # back as "the t h." and the line answered into the block.
    for frag in ["the t h.", "the th", "It's the th", "the third of m",
                 "nineteen eighty f", "Daniel pr"]:
        assert looks_unfinished(frag), frag
    for whole in ["Yes.", "Ok.", "No.", "Pharmacy, please.", "5.", "Harper.", "I'll say it.",
                  "Yes, that's right.", "March 3. 1985.", "Go.", "That's me.", "My name is Li.", "Wu.", "Bo Smith."]:
        assert not looks_unfinished(whole), whole


def test_short_answers_and_ellipsis_are_finished():
    # judges r1 (20.12): these held the floor forever and stalled the call
    for done in ["Yes, it is.", "Yes I can", "That is all I need", "yes it is", "No, I can't", "Yeah it was", "I think it is"]:
        assert not looks_unfinished(done), done
    # still a block: the slot itself has not been said yet
    for cut in ["my name is", "My date of birth is", "I need", "I would", "It's", "my number is"]:
        assert looks_unfinished(cut), cut


def test_a_question_that_ends_on_that_is_a_whole_turn():
    from tyt.normalize import looks_unfinished
    for whole in ["Sorry, what was that?", "can you repeat that", "I didn't catch that", "what is that"]:
        assert not looks_unfinished(whole), whole
    for cut in ["I was told that", "it's just that", "I think that"]:
        assert looks_unfinished(cut), cut


def test_a_name_spelled_out_is_a_finished_turn_and_the_letters_are_the_name():
    # A receptionist asks callers to spell names, and spelling is a way round a block on the
    # whole word. "H, A, R, P, E, R." ends on a letter like the stammer "the t h." does, but
    # three or more different letters in a row are a spelling: held, the caller would sit
    # through 15 s of silence and a nudge after saying their name clearly.
    from tyt.normalize import spelled_span
    from tyt.receptionist import _name_from, given_name
    for done in ["Harper. H, A, R, P, E, R.", "P E A R S O N.", "Daniel Pearson. P-E-A-R-S-O-N.",
                 "Lloyd, L L O Y D."]:
        assert not looks_unfinished(done), done
    for block in ["the t h.", "p p p", "s s s", "My name is D d d", "It's the th"]:
        assert looks_unfinished(block), block
    assert spelled_span("p p p pearson".split()) is None
    assert collapse("Lloyd, L L O Y D.") == "lloyd l l o y d"       # the double letter stays
    assert collapse("M m my name") == "my name"                     # a stammer still collapses
    assert _name_from(collapse("Harper. H, A, R, P, E, R.")) == "Harper"
    assert _name_from(collapse("It's Daniel Pearsen, P E A R S O N.")) == "Daniel Pearson"
    assert _name_from(collapse("Daniel. P E A R S O N.")) == "Daniel Pearson"
    assert _name_from(collapse("Lloyd, L L O Y D.")) == "Lloyd"
    assert given_name(collapse("My name is John S M I T H and my date of birth is")) == "John Smith"
