from tyt.voice import Ctx, vet


def test_vet_keeps_good_rewrite():
    c = Ctx(line="Thank you. That's the 3rd of March, 1985?", must_keep="the 3rd of March, 1985")
    assert vet("Lovely, so that's the 3rd of March, 1985?", c) == "Lovely, so that's the 3rd of March, 1985?"


def test_vet_falls_back_on_rails():
    c = Ctx(line="Thank you. That's the 3rd of March, 1985?", must_keep="the 3rd of March, 1985")
    assert vet("So March third, eighty-five?", c) == c.line          # date not kept
    assert vet("Great job! That's the 3rd of March, 1985?", c) == c.line  # praise
    assert vet("", c) == c.line
    assert vet("word " * 40, c) == c.line
    d = Ctx(line="And your date of birth?")
    assert vet("No rush, just relax. Date of birth?", d) == d.line


def test_date_in_slashes_beside_the_read_back_falls_back_to_the_line():
    c = Ctx(line="Thank you. That's the 3rd of March, 1985?", must_keep="the 3rd of March, 1985")
    assert vet("Thank you, Daniel. That's the 03/03/1985, the 3rd of March, 1985, is it?", c) == c.line


def test_answer_to_the_open_question_is_never_said_back():
    """Call ...5f60ae (21.12): the dentist's "Which day would suit you instead?", the caller's
    "Any morning next week. I don't mind.", and the rewording said it back."""
    caller = "Any morning next week. I don't mind."
    line = "Thanks, I have noted that down. That's sorted, your appointment has been moved. Anything else?"
    c = Ctx(line=line, caller=caller, place="Dental surgery", no_echo=True)
    voiced = ("Thanks, I've noted that down, and I'm glad any morning next week suits you. "
              "Your appointment has been moved, so is there anything else I can help with?")
    assert vet(voiced, c) == line
    assert vet("thanks, i've noted that. ANY MORNING, next week then! Anything else?", c) == line  # case, commas
    # a rewording that leaves the caller's words alone passes
    fine = "Thanks, I've noted that down. Your appointment has been moved. Anything else?"
    assert vet(fine, c) == fine
    # two of their words in a row are not an echo
    two = "Thanks, noted for next week. Your appointment has been moved. Anything else?"
    assert vet(two, c) == two
    # words the line itself already says are not the caller's
    d = Ctx(line="Thanks, I have noted that down. Anything else?", caller="I have noted that", no_echo=True)
    assert vet("Thanks, I have noted that down. Anything else?", d) == d.line
    assert vet("Thank you, I have noted that down. Anything else?", d) == "Thank you, I have noted that down. Anything else?"


def test_echo_rail_only_where_the_answer_must_not_come_back():
    """Elsewhere a few of the caller's words are how an off-script question is answered."""
    c = Ctx(line="Can I take your name, please?", caller="can I pick it up tomorrow")
    t = "I'll check whether you can pick it up tomorrow. Can I take your name, please?"
    assert vet(t, c) == t


def test_the_open_questions_answer_is_marked_no_echo():
    from tyt import own
    from tyt.receptionist import Call
    from tyt.session import Session
    scn = own.scenario_from({
        "ok": True, "place": "Smile Dental", "needs_dob": False,
        "greeting": "Good morning, Smile Dental. How can I help?",
        "ask_name": "I can help with that. What's your name, please?",
        "ask_dob": "Thanks. And your date of birth?",
        "ask_detail": "No problem. What day would suit you instead?",
        "detail_ack": "Thanks, I have noted that down.",
        "done": "That's sorted, your appointment has been moved.",
        "task": "You moved your dentist appointment.",
        "busy": {"greeting": "Smile Dental, go ahead.", "ask_name": "Name, please?", "ask_dob": "Date of birth?",
                 "ask_detail": "Which day instead?", "detail_ack": "Okay.", "done": "Moved."}})
    assert scn is not None
    s = Session(today="2027-01-10")
    s.scenario_key, s.own, s.stage = "own", scn, "call"
    s.call = Call(scn)
    s.call.stage = "detail"
    out = s._call_turn("Any morning next week. I don't mind.", 10.0, ring=False)
    ctx = next(m["_voice"] for m in out if "_voice" in m)
    assert ctx["no_echo"] is True and "Anything else?" in ctx["line"]
    out = s._call_turn("Can I pay by card?", 20.0, ring=False)
    ctx = next(m["_voice"] for m in out if "_voice" in m)
    assert ctx["no_echo"] is False


def test_no_echo_request_says_so():
    import asyncio
    from tyt import voice as V
    seen = {}

    class R:
        stop_reason = "end_turn"
        content = []

    class M:
        async def create(self, **kw):
            seen["user"] = kw["messages"][0]["content"]
            return R()

    cv = V.ClaudeVoice.__new__(V.ClaudeVoice)
    cv.client = type("C", (), {"beta": type("B", (), {"messages": M()})()})()
    cv.model = "m"
    asyncio.run(cv._ask(Ctx(line="Thanks. Anything else?", caller="Tuesday", no_echo=True)))
    assert V.NO_ECHO in seen["user"]
    asyncio.run(cv._ask(Ctx(line="Thanks. Anything else?", caller="Tuesday")))
    assert V.NO_ECHO not in seen["user"]


def test_the_read_back_date_is_kept_word_for_word_for_british_and_american_callers():
    from datetime import date
    from tyt.normalize import _readback, said_date
    for us in (False, True):
        for d in (date(1985, 3, 3), date(1990, 5, 1), date(2001, 12, 22)):
            said = _readback(d, us)
            line = f"Thank you. That's {said}?"
            assert said_date(line, full=True) == said
            c = Ctx(line=line, must_keep=said_date(line))
            assert vet(f"Lovely. So that's {said}?", c) == f"Lovely. So that's {said}?"
            assert vet(f"Lovely. So that's {_readback(date(1986, 4, 3), us)}?", c) == line
    assert said_date("I have March 3rd. And the year?") == "March 3rd"
    assert said_date("I have March 3rd. And the year?", full=True) is None
    assert said_date("Which day would suit you?") is None


def test_an_american_callers_date_reaches_the_rail():
    from tyt.receptionist import Call, scenario_for
    from tyt.normalize import said_date
    from datetime import date
    c = Call(scenario_for("pharmacy", True), today=date(2026, 12, 21), us=True)
    c.hear("I'd like to order my repeat prescription, please.")
    c.hear("Daniel Harper.")
    assert said_date(c.hear("March the third nineteen eighty five")) == "March 3rd, 1985"
