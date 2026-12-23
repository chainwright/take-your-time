"""Remembering the caller, only if they ask (tyt/memory.py, the end and the start of Session)."""
import json
from datetime import date, timedelta

import pytest

from tyt import memory as mem
from tyt.memory import DictStore, FileStore, Memory, welcome_back
from tyt.other_end import OtherEnd
from tyt.receptionist import check_wording
from tyt.session import ASK_WORRY, INTRO, MENU_PROMPT, OWN_ASK, REAL_WAIT_S, REMEMBER_WAIT_S, Session

TODAY = date(2026, 12, 11)
NUM = "+447700900123"
OTHER = "+447700900456"
SECRET = "test-secret"


def p(text, last=True):
    return {"type": "prompt", "voicePrompt": text, "last": last, "lang": "en-US"}


def said(out):
    return [m["token"] for m in out if m["type"] == "text"]


def key(d):
    return {"type": "dtmf", "digit": d}


REST = mem.after_answer(INTRO)      # the intro after "Did you make the real call?" is answered
OLD = {"scenario": "pharmacy", "before": 7, "after": 3, "felt": "better", "day": "2026-12-11", "practices": 1}


def practice(s, number=NUM, worry="1", guess="seven", happened="Partly.", said_it="Yes.", after="three"):
    """One pharmacy call to the end of the debrief; returns what the caller hears after "no thanks".
    worry "#" skips the worry, and then `after` answers the old after question."""
    s.handle({"type": "setup", "callSid": "CA1", "from": number}, 0)
    if s.stage == "real_call":
        s.handle(key("2"), 15)          # once "Did you make the real call?" is out
    s.handle(key("1"), 20)
    s.handle(key(worry), 22)
    if s.stage == "predict":
        s.handle(p(guess), 40)
    s.handle(p("repeat prescription please"), 50)
    s.handle(p("Ja Ja James Okafor"), 60)
    s.handle(p("the third of March nineteen eighty five"), 70)
    s.handle(p("yes"), 75)
    s.handle(p("no that's all thanks"), 80)
    if worry == "#":
        s.handle(p(after), 90)
    else:
        s.handle(p(happened), 90)
        s.handle(p(said_it), 95)
    return s.handle(p("no thanks"), 100)


def remembered(memory, rec=None, number=NUM, today=TODAY):
    """A session for a caller whose record is `rec` (default: one kept by a practice call)."""
    if rec is None:
        s = Session(today=today, memory=memory)
        practice(s, number=number)
        s.handle(key("1"), 110)
    else:
        memory.store.put(memory.key(number), rec)
    s = Session(today=today, memory=memory)
    s.handle({"type": "setup", "callSid": "CA2", "from": number}, 0)
    return s


@pytest.fixture
def memory():
    return Memory(DictStore(), SECRET)


def test_no_key_no_offer(monkeypatch):
    monkeypatch.delenv("TYT_MEMORY_KEY", raising=False)
    s = Session(today=TODAY)
    assert s.memory is None
    out = practice(s)
    assert out[-1]["type"] == "end"
    assert not any("remember" in t for t in said(out))
    assert s.intro() == INTRO


def test_key_from_env_turns_it_on(monkeypatch):
    monkeypatch.setenv("TYT_MEMORY_KEY", SECRET)
    monkeypatch.delenv("TYT_MEMORY_DIR", raising=False)
    monkeypatch.setattr(mem, "_STORE", None)
    s = Session(today=TODAY)
    assert isinstance(s.memory, Memory) and isinstance(s.memory.store, DictStore)
    assert mem.OFFER in said(practice(s))[-1]


def test_offer_once_after_the_rating_then_press_1_keeps_only_the_fields(memory):
    s = Session(today=TODAY, memory=memory)
    out = practice(s)
    line = said(out)[-1]
    assert line.endswith(mem.OFFER) and "Bye for now" not in line     # the goodbye waits for the answer
    assert "make the real call" in line                                 # the pointer to the real call stays
    assert not any(m["type"] == "end" for m in out) and s.stage == "remember"
    assert len(mem.OFFER.split()) <= 20
    out = s.handle(key("1"), 110)
    assert said(out) == [mem.KEPT] and out[-1]["type"] == "end"
    (k, rec), = memory.store.data.items()
    assert rec == {"scenario": "pharmacy", "before": None, "after": None, "felt": "same",
                   "day": "2026-12-11", "practices": 1, "worry": "impatient", "sure": 7, "happened": "partly"}
    blob = k + json.dumps(rec)
    for word in ("James", "Okafor", "prescription", "March", "1985", "three", "seven"):
        assert word.lower() not in blob.lower()
    assert NUM not in blob and NUM[1:] not in blob and "900123" not in blob


def test_the_offer_says_who_will_hear_it_before_the_caller_agrees(memory):
    """A shared phone: the worry and how it went are said aloud to whoever rings from it next. A yes given
    before that has been said is not a yes to it."""
    question = mem.OFFER.split("?")[0]
    assert "this phone" in question and "say it" in question
    s = Session(today=TODAY, memory=memory)
    practice(s)
    f = s.floor
    early = f.asked_at + (len(f.asked.split(" and say it")[0].split()) - 1) / 2.4      # over "how this went"
    s.handle({"type": "interrupt", "utteranceUntilInterrupt": ""}, early)
    assert said(s.handle(p("Yes."), early + 0.5)) != [mem.KEPT] and memory.store.data == {}


def test_spoken_yes_also_keeps_and_no_keeps_nothing(memory):
    s = Session(today=TODAY, memory=memory)
    practice(s)
    assert said(s.handle(p("Yes please."), 130)) == [mem.KEPT]
    other = Memory(DictStore(), SECRET)
    s = Session(today=TODAY, memory=other)
    practice(s)
    out = s.handle(p("No, it's fine."), 130)
    assert said(out) == [mem.NOT_KEPT] and out[-1]["type"] == "end"
    assert other.store.data == {}


def test_silence_or_star_at_the_offer_keeps_nothing(memory):
    s = Session(today=TODAY, memory=memory)
    practice(s)
    assert s.tick(105) == []                       # no "I'm still here" over a goodbye
    out = s.tick(100 + 60)
    assert said(out) == [mem.NOT_KEPT] and out[-1]["type"] == "end"
    s = Session(today=TODAY, memory=memory)
    practice(s)
    out = s.handle(key("*"), 105)
    assert said(out) == [mem.NOT_KEPT] and out[-1]["type"] == "end"
    assert memory.store.data == {}


def test_star_after_the_call_still_gets_the_offer(memory):
    """"Press one to try it, or star to stop." Star stops the practising; hanging up stays the way out."""
    s = Session(today=TODAY, memory=memory)
    s.handle({"type": "setup", "from": NUM}, 0)
    for t, step in [(20, key("1")), (22, key("1")), (40, p("seven")), (50, p("repeat prescription please")),
                    (60, p("Sam Lee")), (70, p("the third of March nineteen eighty five")), (75, p("yes")),
                    (80, p("no that's all thanks")), (90, p("No.")), (95, p("Yes."))]:
        s.handle(step, t)
    out = s.handle(key("*"), 100)
    assert said(out)[-1].endswith(mem.OFFER) and s.stage == "remember"


def test_no_offer_before_anything_was_rated(memory):
    s = Session(today=TODAY, memory=memory)
    s.handle({"type": "setup", "from": NUM}, 0)
    s.handle(key("1"), 20)
    s.handle(key("1"), 22)
    s.handle(p("seven"), 40)
    assert s.stage == "call"
    out = s.handle(key("*"), 50)                   # stopped in the middle of the first call
    assert out[-1]["type"] == "end" and not any(mem.OFFER in t for t in said(out))


@pytest.mark.parametrize("number", ["", "anonymous", "+266696687", "client:tester", "12345"])
def test_no_offer_without_a_real_number(memory, number):
    s = Session(today=TODAY, memory=memory)
    out = practice(s, number=number)
    assert out[-1]["type"] == "end" and not any(mem.OFFER in t for t in said(out))
    assert memory.store.data == {}


def test_welcome_back_on_the_next_call_from_the_same_number_only(memory):
    again = remembered(memory, today=TODAY + timedelta(days=3))
    intro = again.intro()
    assert intro == ("An AI practice line for people who stammer. Welcome back. Last time you were 7 sure they'd "
                     "get impatient, and it partly happened. Press 9 and I'll forget it. "
                     "Did you make the real call? One yes, two not yet.")
    assert check_wording(intro) == [] and again.stage == "real_call"
    stranger = Session(today=TODAY, memory=memory)
    stranger.handle({"type": "setup", "from": OTHER}, 0)
    assert stranger.intro() == INTRO and stranger.recalled is None and stranger.stage == "menu"
    # the answer, then the rest of the intro, then the menu as before
    assert said(again.handle(key("2"), 20)) == [f"That's fine. {REST}"] and again.stage == "menu"
    assert REST.startswith("Take all the time you need.") and REST.endswith("Four: your own call.")
    assert said(again.handle(key("2"), 30)) == [ASK_WORRY]
    assert again.summary()["real_call"] == "not_yet"


@pytest.mark.parametrize("answer, real, lead", [
    (key("1"), "yes", "Good to hear. "), (p("Yes, I did."), "yes", "Good to hear. "), (key("2"), "not_yet", "That's fine. "),
    (p("Not yet."), "not_yet", "That's fine. "), (p("No."), "not_yet", "That's fine. ")])
def test_did_you_make_the_real_call_is_answered_by_key_or_word(memory, answer, real, lead):
    s = remembered(memory)
    assert said(s.handle(answer, 20)) == [lead + REST]
    assert s.real_call == real and s.stage == "menu"
    assert s.summary()["real_call"] == real and len(memory.store.data) == 1   # the record stays as it was


def test_silence_after_the_real_call_question_goes_on_to_the_menu(memory):
    s = remembered(memory)
    end = s.floor.agent_speaking_until
    assert s.tick(end + REAL_WAIT_S - 0.5) == []
    assert said(s.tick(end + REAL_WAIT_S)) == [REST] and s.stage == "menu" and s.real_call is None


def test_a_call_chosen_at_the_real_call_question_goes_straight_to_it(memory):
    s = remembered(memory)
    assert said(s.handle(key("4"), 20)) == [OWN_ASK] and s.stage == "describe" and s.real_call is None
    s = remembered(memory)
    assert said(s.handle(p("The pharmacy, please."), 20)) == [ASK_WORRY] and s.scenario_key == "pharmacy"


def test_a_one_or_two_before_the_real_call_question_is_the_menu_they_know(memory):
    """Agent review 21.12: a returning caller pressing 1 for the pharmacy out of habit, during
    "Welcome back. Last time…", was taken as "yes, I made the real call"."""
    s = remembered(memory)
    assert said(s.handle(key("1"), 1.0)) == [ASK_WORRY] and s.scenario_key == "pharmacy" and s.real_call is None
    s = remembered(memory)
    assert said(s.handle(key("2"), 1.0)) == [ASK_WORRY] and s.scenario_key == "doctor" and s.real_call is None
    s = remembered(memory)
    assert s._real_asked > 1.0
    assert said(s.handle(key("1"), s._real_asked + 0.1)) == ["Good to hear. " + REST] and s.real_call == "yes"


def test_star_at_the_real_call_question_stops(memory):
    s = remembered(memory)
    out = s.handle(key("*"), 20)
    assert out[-1]["type"] == "end" and said(out) == ["Okay, stopping here. You can call back any time."]


def test_an_old_record_from_before_the_worry_still_recalls_as_it_did(memory):
    s = remembered(memory, rec=dict(OLD))
    intro = s.intro()
    assert intro == ("An AI practice line for people who stammer. Welcome back. Last time, on the pharmacy call, "
                     "you said 7 before and 3 after. Press 9 and I'll forget it. " + REST)
    assert s.stage == "menu" and s.recalled == OLD
    assert said(s.handle(key("2"), 30)) == [ASK_WORRY]          # no real-call question for an old record
    hard = remembered(Memory(DictStore(), SECRET), rec={**OLD, "felt": "worse", "before": 3, "after": 9})
    assert "One hard practice is not a forecast." in hard.intro() and "9 after" not in hard.intro()


def test_a_new_record_after_an_old_one_has_the_new_shape(memory):
    s = remembered(memory, rec=dict(OLD))
    practice_from_menu = [(20, key("1")), (22, key("3")), (40, p("eight")), (50, p("repeat prescription please")),
                          (60, p("Sam Lee")), (70, p("the third of March nineteen eighty five")), (75, p("yes")),
                          (80, p("no that's all thanks")), (90, p("No.")), (95, p("Yes.")), (100, p("no thanks")),
                          (110, key("1"))]
    for t, step in practice_from_menu:
        s.handle(step, t)
    (rec,) = memory.store.data.values()
    assert rec == {"scenario": "pharmacy", "before": None, "after": None, "felt": "better", "day": "2026-12-11",
                   "practices": 2, "worry": "hang_up", "sure": 8, "happened": "no"}


def test_press_9_forgets_and_the_next_call_is_a_first_call(memory):
    s = remembered(memory)
    out = s.handle(key("9"), 5)                    # pressed over the welcome
    assert said(out) == [f"{mem.FORGOTTEN} {REST}"]
    assert memory.store.data == {} and s.stage == "menu"
    s = Session(today=TODAY, memory=memory)
    s.handle({"type": "setup", "from": NUM}, 0)
    assert s.intro() == INTRO
    s = remembered(memory, rec=dict(OLD))          # an old record: the menu has been said, so it follows
    assert said(s.handle(key("9"), 5)) == [f"{mem.FORGOTTEN} {MENU_PROMPT}"] and memory.store.data == {}


def test_saying_forget_works_too_and_9_without_a_memory_is_just_the_menu(memory):
    s = remembered(memory)
    assert said(s.handle(p("Forget me, please."), 30)) == [f"{mem.FORGOTTEN} {REST}"]
    s = Session(today=TODAY, memory=memory)
    s.handle({"type": "setup", "from": NUM}, 0)
    assert said(s.handle(key("9"), 30)) == [MENU_PROMPT]


def test_practices_count_up_and_the_latest_call_wins(memory):
    s = Session(today=TODAY, memory=memory)
    practice(s)
    s.handle(key("1"), 110)
    s = Session(today=TODAY + timedelta(days=7), memory=memory)
    practice(s, worry="2", guess="six", happened="No.")
    s.handle(key("1"), 110)
    (rec,) = memory.store.data.values()
    assert rec == {"scenario": "pharmacy", "before": None, "after": None, "felt": "better",
                   "day": "2026-12-18", "practices": 2, "worry": "name", "sure": 6, "happened": "no"}


def test_a_skipped_worry_keeps_the_rating_and_still_asks_about_the_real_call(memory):
    s = Session(today=TODAY, memory=memory)
    practice(s, worry="#", after="three")
    s.handle(key("1"), 110)
    (rec,) = memory.store.data.values()
    assert rec == {"scenario": "pharmacy", "before": None, "after": 3, "felt": None, "day": "2026-12-11",
                   "practices": 1, "worry": None, "sure": None, "happened": None}
    assert welcome_back(rec) == ("Welcome back. Last time, on the pharmacy call, you said 3 out of ten after. "
                                 "Press 9 and I'll forget it. Did you make the real call? One yes, two not yet.")


def test_records_expire(memory):
    memory.keep(NUM, TODAY, "bank", 8, 4, "better", 1)
    assert memory.recall(NUM, TODAY + timedelta(days=90)) is not None
    assert memory.recall(NUM, TODAY + timedelta(days=91)) is None
    assert memory.store.data == {}                 # dropped, not just hidden
    memory.keep(OTHER, TODAY, "bank", 8, 4, "better", 1)
    memory.keep(NUM, TODAY + timedelta(days=200), "doctor", 5, 5, "same", 1)   # anyone saving sweeps
    assert len(memory.store.data) == 1


def test_a_hard_or_worse_last_time_is_not_told_as_a_failure(memory):
    s = Session(today=TODAY, memory=memory)
    practice(s, guess="three", happened="Yes.", said_it="No.")     # it happened, and the request did not get out
    s.handle(key("1"), 110)
    (rec,) = memory.store.data.values()
    assert rec["felt"] == "hard" and rec["happened"] == "yes"
    line = welcome_back(rec)
    assert line == ("Welcome back. Last time you practised the pharmacy call. One hard practice is not a forecast. "
                    "Press 9 and I'll forget it. Did you make the real call? One yes, two not yet.")
    worse = welcome_back({**OLD, "before": 3, "after": 9, "felt": "worse"})   # a record from before the worry
    assert worse == ("Welcome back. Last time you practised the pharmacy call. "
                     "One hard practice is not a forecast. Press 9 and I'll forget it.")
    for l in (line, worse):
        assert not any(w in l.lower() for w in ("worse", "harder", "than you", "9 after", "failed", "badly",
                                                "impatient", "it happened"))


@pytest.mark.parametrize("before,after,felt", [
    (7, 3, "better"), (5, 5, "same"), (3, 8, "worse"), (None, 4, None), (None, None, "better"),
    (None, None, "same"), (None, None, "okay"), (None, None, "hard"), (6, None, None)])
def test_every_welcome_back_passes_the_wording_check(before, after, felt):
    for scenario in ("pharmacy", "doctor", "bank"):
        line = welcome_back({"scenario": scenario, "before": before, "after": after, "felt": felt,
                             "day": "2026-12-11", "practices": 1})
        assert check_wording(line) == [] and line.startswith("Welcome back.") and line.endswith(mem.FORGET_HINT)
        assert len(line.split()) <= 25
    for line in (mem.OFFER, mem.OFFER_KEYS, mem.KEPT, mem.NOT_KEPT, mem.FORGOTTEN, mem.REAL_ASK, mem.REAL_YES,
                 mem.REAL_NOT_YET):
        assert check_wording(line) == []


@pytest.mark.parametrize("worry", ["impatient", "name", "hang_up", "other"])
@pytest.mark.parametrize("sure, happened", [(7, "partly"), (0, "no"), (10, "yes"), (None, "no"), (4, None),
                                            (None, None)])
def test_every_worry_welcome_back_passes_the_wording_check_and_says_no_caller_words(worry, sure, happened):
    rec = {"scenario": "own", "before": None, "after": None, "felt": "same", "day": "2026-12-11", "practices": 1,
           "worry": worry, "sure": sure, "happened": happened}
    line = welcome_back(rec)
    assert check_wording(line) == [] and line.startswith("Welcome back. Last time ")
    assert line.endswith(f"{mem.FORGET_HINT} {mem.REAL_ASK}") and len(line.split()) <= 36
    if sure is not None:
        assert f"you were {sure} sure" in line
    if worry == "other":
        assert "what you feared" in line or "you named a worry" in line
    assert {"partly": "it partly happened", "no": "it didn't happen", "yes": "it happened", None: "."}[happened] in line


def test_the_number_is_never_stored_on_disk(tmp_path):
    commits = []
    m = Memory(FileStore(str(tmp_path / "mem"), after_write=lambda: commits.append(1)), SECRET)
    s = Session(today=TODAY, memory=m)
    practice(s)
    s.handle(key("1"), 110)
    files = list((tmp_path / "mem").iterdir())
    assert len(files) == 1 and commits == [1]
    raw = files[0].name + files[0].read_text()
    assert "900123" not in raw and "447700" not in raw and "Okafor" not in raw
    assert json.loads(files[0].read_text())["sure"] == 7
    assert m.recall(NUM, TODAY)["happened"] == "partly"
    assert Memory(m.store, "another-secret").recall(NUM, TODAY) is None     # the key needs the secret
    m.forget(NUM)
    assert list((tmp_path / "mem").iterdir()) == [] and commits == [1, 1]


def test_a_record_with_anything_extra_is_not_trusted(memory):
    k = memory.key(NUM)
    memory.store.put(k, {"scenario": "pharmacy", "before": 7, "after": 3, "felt": "better",
                         "day": "2026-12-11", "practices": 1, "said": "my name is"})
    assert memory.recall(NUM, TODAY) is None and memory.store.data == {}
    new = {**OLD, "worry": "impatient", "sure": 7, "happened": "partly"}
    for bad in ({**new, "said": "my name is"}, {**new, "worry": "that I'll go red"}, {**new, "worry": ["name"]},
                {**new, "happened": "sort of"}, {**new, "sure": 11}, {k: v for k, v in new.items() if k != "sure"}):
        memory.store.put(memory.key(NUM), bad)
        assert memory.recall(NUM, TODAY) is None and memory.store.data == {}, bad
    memory.store.put(memory.key(NUM), new)
    assert memory.recall(NUM, TODAY) == new


def test_the_twiml_welcome_carries_the_welcome_back(monkeypatch):
    from tyt import server
    monkeypatch.setenv("TYT_MEMORY_KEY", SECRET)
    monkeypatch.delenv("TYT_MEMORY_DIR", raising=False)
    monkeypatch.setattr(mem, "_STORE", None)
    mem.line_memory().keep(NUM, date.today(), "doctor", None, None, "better", 1, worry="name", sure=8, happened="no")
    import xml.etree.ElementTree as ET
    greeting = ET.fromstring(server.twiml("h.example", NUM)).find(".//ConversationRelay").get("welcomeGreeting")
    assert greeting == ("An AI practice line for people who stammer. Welcome back. Last time you were 8 sure you "
                        "wouldn't get your name out, and it didn't happen. Press 9 and I'll forget it. "
                        "Did you make the real call? One yes, two not yet.")
    assert "Welcome back" not in server.twiml("h.example", OTHER)
    assert "Welcome back" not in server.twiml("h.example")


def test_the_other_end_hands_over_with_the_welcome_back(memory):
    memory.keep(NUM, TODAY, "bank", 6, 2, "better", 1)
    inner = Session(today=TODAY, memory=memory)
    o = OtherEnd([], "https://h.example", inner, today=TODAY)
    o.handle({"type": "setup", "callSid": "CA1", "from": NUM}, 0)
    out = said(o.handle(key("1"), 3))
    assert out and out[0].endswith("Welcome back. Last time, on the bank call, you said 6 before and 2 after. "
                                   "Press 9 and I'll forget it. Did you make the real call? One yes, two not yet.")
    assert inner.stage == "real_call"
    assert said(o.handle(key("9"), 8)) == [f"{mem.FORGOTTEN} {REST}"]


def test_a_guess_ahead_never_saves_or_forgets(tmp_path):
    """foresee() works on a copy of the session while the caller's words settle. With records on
    disk a copy shares them, so a half-said "yes" must not save and a half-said "forget" not delete."""
    m = Memory(FileStore(str(tmp_path / "mem")), SECRET)
    s = Session(today=TODAY, memory=m)
    practice(s)
    s.handle(p("Yes", last=False), 120)
    assert s.foresee(121) is None and list((tmp_path / "mem").glob("*.json")) == []
    s.handle(p("No, it's fine."), 125)
    assert list((tmp_path / "mem").glob("*.json")) == []
    m.keep(NUM, TODAY, "bank", 6, 2, "better", 1)
    s = Session(today=TODAY, memory=m)
    s.handle({"type": "setup", "from": NUM}, 0)
    s.handle(p("forget", last=False), 30)
    s.foresee(31)
    assert m.recall(NUM, TODAY) is not None and s.recalled is not None


def test_your_own_call_is_remembered_as_that_and_nothing_more():
    from tyt import memory as mem
    m = mem.Memory(mem.DictStore(), "k")
    rec = m.keep("+447700900001", date(2026, 12, 21), "own", 6, 3, "better", 1)
    assert rec is not None and rec["scenario"] == "own"
    assert mem.welcome_back(rec) == ("Welcome back. Last time, on your own call, you said 6 before and 3 after. "
                                     "Press 9 and I'll forget it. Did you make the real call? One yes, two not yet.")


def test_a_real_name_said_on_the_call_is_in_nothing_the_line_keeps_or_logs(memory):
    """README: "Use your real name if you'd like to practise it; the line never saves it"."""
    s = Session(today=TODAY, memory=memory)
    practice(s)                                                    # the caller says "Ja Ja James Okafor"
    out = s.handle(key("1"), 105)
    assert said(out) == [mem.KEPT] and memory.store.data           # a record was kept
    kept = json.dumps(memory.store.data) + json.dumps(s.summary())  # what is saved, and the call's log line
    assert "James" not in kept and "Okafor" not in kept


def test_each_yes_to_the_real_call_adds_one_to_the_count_and_only_that(memory):
    """Judge r2 (speech and language therapist): the real call is the outcome; the line kept no trace
    of it. Now a yes adds one to a count in the record the caller already asked for. Only a count:
    not the day of it, not which call."""
    s = remembered(memory)
    (before,) = memory.store.data.values()
    assert said(s.handle(key("1"), 20)) == ["Good to hear. " + REST]
    (rec,) = memory.store.data.values()
    assert rec == {**before, "reals": 1}                     # the practice's day is not moved
    practice(s, number=NUM)                                   # this call goes on; kept again at the end
    s.handle(key("1"), 110)
    (rec,) = memory.store.data.values()
    assert rec["reals"] == 1 and rec["practices"] == 2
    s = Session(today=TODAY, memory=memory)
    s.handle({"type": "setup", "callSid": "CA3", "from": NUM}, 0)
    assert said(s.handle(key("1"), 20)) == ["Good to hear. That's the second real call you've told me about. " + REST]
    (rec,) = memory.store.data.values()
    assert rec["reals"] == 2


def test_not_yet_or_no_record_counts_nothing(memory):
    s = remembered(memory)
    (before,) = memory.store.data.values()
    s.handle(key("2"), 20)
    assert memory.store.data[memory.key(NUM)] == before
    s = Session(today=TODAY, memory=memory)                  # a first call is never asked
    s.handle({"type": "setup", "callSid": "CA9", "from": OTHER}, 0)
    assert s.stage != "real_call" and memory.made_real_call(OTHER, TODAY) is None and len(memory.store.data) == 1


@pytest.mark.parametrize("bad", [0, -1, True, "2", 1.5, None])
def test_a_count_that_is_not_a_count_is_not_trusted(memory, bad):
    rec = {**OLD, "worry": "impatient", "sure": 7, "happened": "partly", "reals": bad}
    memory.store.put(memory.key(NUM), rec)
    assert memory.recall(NUM, TODAY) is None and memory.store.data == {}


@pytest.mark.parametrize("count", [None, 1, 2, 3, 10, 11, 40])
def test_every_real_call_count_line_passes_the_wording_check(count):
    line = mem.real_yes(count)
    assert not check_wording(line) and line.startswith(mem.REAL_YES)
    assert ("told me about" in line) == (count is not None and count >= 2)
