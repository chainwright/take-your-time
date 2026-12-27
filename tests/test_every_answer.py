"""Every step of the call answers a finished answer. The other suites ask whether the line speaks into a
block; this one asks whether it speaks at all.

"The hospital my dad is in.", "Being laughed at.", "I got through it.", "I tried to.": until 26.12 each
met silence, because its last word can also stand in the middle of a sentence. And at the name and the
date of birth a question back ("Why do you need that?", "Can I type it in?") was not answered, while
"I'd rather not say" was written down as the name.
"""
import pytest

import test_half as half
import test_rest_at_the_choices as choices
import test_rest_at_the_coach as coach
import test_rest_of_the_answer as answer
from replay import run
from test_care import texts
from test_loop import p

SAID = {
    (coach, "at_menu"): """The pharmacy. | A pharmacy, please. | The doctor's. | I need to ring my doctor. | I'd like to try the bank. | Number two. | My own call. | I have a
call of my own. | Two, please. | The second one. | What are my options? | I don't know which one to pick. | Can you say that again? | What is this
for? | Which one is the shortest? | Who are you? | What are these for? | The one for doctors. | Can I hear them again? | The bank one. | Pharmacy, I
think. | I'm not sure which one I want. | Whichever is easiest. | How does this work? | Is this a real person? | Who am I talking to? | Can I just
listen? | Is it free? | Three please. | The one with the medicine. | What happens if I press four? | I want to practise a call to my GP. | Do you
record this? | What do I have to do?""",
    (coach, "at_worry"): """That they'll hang up. | They'll get impatient. | I won't be able to say my name. | That they'll laugh at me. | Being laughed at. | I don't know. | All
of them. | That I'll block on my name. | Nothing really. | That I won't get my words out. | What people will think of me. | That they won't know what
I'm on about. | The silence. | That they'll finish my sentences for me. | The first one. | One and two. | Skip. | That they'll ask me something I'm
not ready for. | Not being able to get it out. | That I'll get cut off. | Being hung up on. | That they'll think I'm drunk. | I'll forget what I rang
for. | That she'll ask who I am. | My own name. | That there'll be people listening in. | Not knowing what to say. | That they'll say hello hello and
put the phone down. | Getting stuck. | Being asked to repeat it. | I'm not worried about it. | That they'll talk over me. | That I'll be put on hold.
| Having to say where I'm from. | I'll sound stupid. | That I'll say the wrong thing. | People laughing. | That nobody will wait for me. | I always
get stuck on my surname. | That she won't let me finish. | Being put on speaker. | The first word. | What if I can't start? | That I'll have to spell
it. | Them guessing what I'm trying to say. | The pressure I'm under. | That it'll go on for ages. | Her asking what's wrong with me.""",
    (coach, "at_sure"): """Seven. | About a seven. | Quite sure. | Pretty certain. | Ten out of ten. | I don't know. | Fairly sure I am. | Very. | Not at all. | Fifty fifty. |
More than I'd like it to be. | A hundred percent. | Not that sure. | I'd say an eight. | Eight or nine. | Completely. | I can't put a number on it. |
What do you mean? | Six or seven. | I'm dreading it. | As sure as I can be. | Not as sure as I was. | Nine, I think. | Maybe a four. | No idea. | It
happens every time. | Sure. | Really really sure. | Less than I was. | A bit more than half. | It's what always happens to me. | Five, maybe six. |
It's hard to say. | Eighty percent. | More likely than not. | I'd bet on it. | Somewhere in the middle. | Zero. | Certain. | It depends who I get. |
I'm sure of it.""",
    (coach, "at_describe"): """My landlord about the boiler. | My son's school. | I need to ring the dentist to book a check-up. | The council, about my bins. | The gas company,
because I got a bill I can't pay. | My mum. | A job I applied for. | There's a job I'm waiting to hear from. | The garage my car is in. | My bank
about a payment I didn't make. | The hospital my dad is in. | The person I rent from. | I don't know who to call. | The vet my cat goes to. | The
school my daughter goes to. | The shop I bought a kettle from. | A plumber, the tap won't turn off. | My boss, to say I'm off sick. | The place I
volunteer at. | My sister. | I want to cancel a gym I signed up to. | The person I sold my car to. | A restaurant, to book a table for four. | The
hotel we stayed in. | The train company about a refund I'm owed. | Someone I used to work with. | The company my broadband is with. | A taxi. | The
clinic I was referred to. | My daughter's nursery. | An estate agent about a flat I saw. | The bloke I got my car from. | I want to order a pizza. |
HMRC. | The job centre, they want me to come in. | A solicitor I found online. | My gran. | The library my book is due at. | I have to ring work. | A
mechanic to look at the noise it's making. | The people I bought my sofa from.""",
    (coach, "at_happened"): """Yes. | No, it didn't. | A bit. | Not really. | Yes, it did. | No, she was lovely. | Partly. | Kind of. | She didn't hang up. | It went better than I
thought it would. | I got my name out. | Not as much as I thought. | I'm not sure. | She waited for me. | No, not like I thought it would be. | I did
block but she waited. | Yes, she did. | No, not once. | I thought it would but no. | Only at the start. | Almost. | No, she was patient with me. | It
did. | It didn't. | More than I expected it to. | She was nicer than I thought she'd be. | Sort of, yes. | I did get stuck but it was fine. | Not even
slightly. | It did a little. | Yes but I kept going. | I'd say partly. | She did sound a bit short with me. | No, thank God. | Yeah, right at the end.
| Not this time. | She let me finish. | I don't think so.""",
    (choices, "at_debrief"): """It went okay. | Three. | Better than I thought. | It was fine. | It was hard. | Not as bad as I thought it would be. | I don't know. | Awful. | I got
through it. | I hated it. | It's what I expected it to be. | I got stuck on my name but I got it out. | Worse than I'd like. | About what I was hoping
for. | Really well. | It wasn't what I was afraid of. | Two. | I did it. | I made it. | I'm proud of myself. | It could have been worse. | It was
easier than I thought it would be. | She was easy to talk to. | It's not something I enjoy. | Four or five. | My heart was racing. | I want to cry. |
I blocked a lot. | It was what I needed. | One. | I'd give it a two. | Better than last time. | Terrible to be honest. | It felt long. | It's over at
least. | I kept going. | I'm glad I tried it. | It was about what I thought it'd be like. | I nearly hung up.""",
    (choices, "at_offer"): """Yes please. | No thanks. | Not today. | Maybe later. | I'd rather not. | Sure. | Go on then. | I'll leave it there. | I think I'm good. | What is it
for? | What does that mean? | I'm not ready for that. | Yes, let's do it. | I'm okay. | Yeah okay. | I'll give it a go. | No, straight in please. | Do
I have to? | What would I say? | Is that what people do? | I'll try it. | Not for me. | I'd like that. | I've never done that before. | Is it a good
idea? | Who for? | Yes, I'll say it. | No, let's go. | What good would that do?""",
    (choices, "at_level"): """Yes please. | No thanks. | Not today. | I think that's enough. | Go on then. | I'll leave it there. | One more. | Same one again. | I'd rather not. |
I'm tired. | Can I do a different one? | What's the difference? | That's what I was going to ask for. | Yes. | Yes, go on. | No, I'm done. | I've had
enough for today. | Let's do it again. | Busier please. | That's enough to be going on with. | What would be different? | Not now. | I'll stop there.
| Hit me. | Make it harder. | I need to get on. | Could be fun. | No, that was hard enough to get through.""",
    (choices, "at_remember"): """Yes. | No thank you. | I'd rather you didn't. | What does that mean? | What would you keep? | What is it for? | Go on. | I'm not sure.""",
    (choices, "at_real"): """Yes, I did. | No, not yet. | I haven't. | I tried to. | I did, and it went well. | I'm going to. | Not yet, I'm working up to it. | I meant to. | I
couldn't. | No, but I will. | That's what I'm here for. | Yes I did. | I put it off. | It's tomorrow. | I haven't had time to. | I rang them on
Tuesday. | I wanted to. | Nearly. | I was too scared to. | Somebody else did it for me. | Yes, this morning. | I did but nobody picked up. | No, I
chickened out. | I'm still thinking about it. | That's next week. | I sent an email instead. | I didn't need to. | I got my sister to.""",
    (choices, "at_stopped"): """Carry on. | I'm okay. | I want to carry on. | I want to stop. | What are my options? | I don't know. | I need a minute. | Can we start again? | Let's
go on.""",
    (answer, "at_readback"): """Yes. | Yes, that's right. | That's the one. | No. | No, it's the fourth. | That's not what I said. | That's it. | Correct. | Nearly, it's the
thirteenth. | It is. | Yes it is. | You've got the month wrong. | That's what it is. | Yep. | Spot on. | No, you've got the wrong year. | It's the
other way round. | No, March. | Not quite. | That's it, yes. | I think so. | What did you say? | Yes, that's what I said. | That's right, yeah. | No
no, the thirtieth. | It's eighty five, not eighty four. | You got it. | Exactly that. | Hang on, no. | Yes, spot on. | Is that what I said? | That's
what I put.""",
    (half, "at_name"): """Sam Lee. | It's Sam Lee. | It's for my mum, Mary Smith. | Why do you need that? | What do you need my name for? | Who wants to know? | I'd rather not
say. | Is that my name or my son's? | Whose name do you want? | Can I give you just my first name? | It's Lee, Sam Lee. | My name is Ian. | My surname
is Di. | Mary To. | Ann On. | Why do you want to know? | Do I have to give my name? | I don't want to say. | What do you need it for? | Could I just
give my first name? | Is it my name you need? | Do you need mine or the baby's? | Whose? | My name's Jo. | Jo. | Li On. | The name's Bond. | Sam. Is
that okay? | Sorry, why do you need my name? | Is it for me or for him? | Can I use a nickname? | Why's that? | Do you need my middle name? | Mr Lee.
| Will you write it down? | Samantha, with an A. | I'd prefer not to. | What name are you after? | What do you want it for? | It's under Hughes.""",
    (answer, "at_dob"): """The third of March nineteen eighty five. | Third of the third eighty five. | March the third, 1985. | 3 3 85. | I'd rather not say. | Why do you need
that? | What do you need that for? | I don't know it. | Can I type it in? | Do you mean mine or my son's? | Is that something you need? | Nineteen
eighty five. | It's on my file. | I don't want to say it. | The first of May. | I'm thirty nine. | What's that for? | Do you really need that? | Could
I just type it? | I'd prefer not to say. | I can't remember. | Sorry, whose? | My date of birth or his? | Should I use the keypad? | You should have
it already. | I gave it to you last time. | Seventh of June, eighty two. | Oh, why? | I'm not telling you that. | Is that really needed? | Why does it
matter? | Can you look it up? | I'd rather type it. | Which one, mine? | The year as well? | Do you need the year? | I was born in eighty five. |
March. | I never give that out. | Can I tell you my address instead?""",
}
ALL = [(m, fn, " ".join(w.split())) for (m, fn), ws in SAID.items() for w in ws.split("|")]


def at(m, fn, monkeypatch):
    s = getattr(m, fn)(monkeypatch) if m is choices else getattr(m, fn)()
    return s, s._real_asked + 3 if s.stage == "real_call" else max(60.0, s.floor.agent_speaking_until + 2)


@pytest.mark.parametrize("m, fn, words", ALL, ids=[f"{fn}: {w}" for _, fn, w in ALL])
def test_a_finished_answer_is_answered(m, fn, words, monkeypatch):
    s, t = at(m, fn, monkeypatch)
    s, out = run([{"t": t, "in": "prompt", "text": words, "last": True}], until=t + 14, session=s)
    assert texts(out)


CUT = {(coach, "at_describe"): "I need to ring the|It's about|The hospital about my|I want to talk to|My landlord about the|The dentist because my",
       (coach, "at_worry"): "That they'll|I'm worried that|Not being able to|I'm scared of the", (coach, "at_sure"): "About|I'd say|Maybe a|Somewhere between",
       (choices, "at_debrief"): "It was|It went a|I felt really|She was very|I found it|I thought it", (half, "at_name"): "My name is|It's|The patient is my",
       (answer, "at_dob"): "It's the|My date of birth is", (answer, "at_readback"): "No it's the|No the"}
HELD = [(m, fn, w) for (m, fn), ws in CUT.items() for w in ws.split("|")]


@pytest.mark.parametrize("m, fn, words", HELD, ids=[f"{fn}: {w}" for _, fn, w in HELD])
def test_a_cut_answer_is_still_held(m, fn, words, monkeypatch):
    s, t = at(m, fn, monkeypatch)
    s, out = run([{"t": t, "in": "prompt", "text": words + ".", "last": True}], until=t + 14, session=s)
    assert not texts(out)


def one(make, words):
    s = make()
    s, out = run([{"t": 60, "in": "prompt", "text": words, "last": True}], until=74, session=s)
    return s, texts(out)[0]


@pytest.mark.parametrize("words", ["Why do you need that?", "What do you need my name for?", "Who wants to know?", "Do I have to?", "Sorry, why do you need my name?"])
def test_why_a_name(words):
    s, heard = one(half.at_name, words)
    assert s.call.stage == "name" and not s.call.name and "so I know who it's for" in heard
    s.handle(p("Sam Lee."), 90)
    assert s.call.name == "Sam Lee"


@pytest.mark.parametrize("words", ["Why do you need that?", "What's that for?", "Why?", "Is that necessary?", "Do you really need that?"])
def test_why_a_date_of_birth(words):
    s, heard = one(answer.at_dob, words)
    assert s.call.stage == "dob" and not s.call.misses and "to find the right record" in heard
    s.handle(p("the third of March nineteen eighty five"), 90)
    assert s.call.stage == "confirm_dob"


@pytest.mark.parametrize("words", ["Can I type it in?", "Could I just type it?", "Should I use the keypad?", "Can I use the keypad?"])
def test_may_i_type_it(words):
    s, heard = one(answer.at_dob, words)
    assert s.call.stage == "dob" and "Type it on the keypad" in heard


@pytest.mark.parametrize("words", ["I'd rather not say.", "I don't want to say.", "I'd prefer not to say.", "I don't want to say it."])
def test_nobody_has_to_say_it(words):
    s, heard = one(half.at_name, words)
    assert s.call.stage == "dob" and not s.call.name and heard.startswith("That's fine")
    s, heard = one(answer.at_dob, words)
    assert s.call.stage == "done" and heard.startswith("That's fine")


def test_a_no_that_goes_on_was_half_a_sentence():
    s = answer.at_dob()
    s, out = run([{"t": 60, "in": "prompt", "text": "I don't know.", "last": True}, {"t": 64, "in": "prompt", "text": "if you have it, the third of March nineteen eighty five.", "last": True}],
                 until=75, session=s)
    assert s.call.stage == "confirm_dob"


@pytest.mark.parametrize("words", ["Will Mines", "Mary To.", "Ann On.", "Noah Ford.", "Wyatt Need.", "It's Hope Whymark."])
def test_a_name_is_no_question(words):
    s, _ = one(half.at_name, words)
    assert s.call.stage == "dob" and s.call.name
