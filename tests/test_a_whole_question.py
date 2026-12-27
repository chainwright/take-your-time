"""A question that ends on a small word is a whole question.

"Who do I speak to?", "Is my prescription in?", "Do you know where the pharmacy is?": the line took the
last word for a cut sentence and waited without end; the caller had asked and heard only "I'm still
here". Now they get the time of any half sentence and then an answer. What is really cut is still held.
"""
import pytest

from replay import run
from test_care import texts
from test_half import at_name, at_reason
from test_loop import p
from test_rest_of_the_answer import at_anything_else, blocked_at, cuts
from tyt.normalize import looks_unfinished, may_be_whole
from tyt.receptionist import _as_request
from tyt.session import _reason_goes_on


def lines(s):
    return [x.strip() for x in s.replace("\n", "|").split("|") if x.strip()]


WHOLE = lines("""Do you know where the pharmacy is?|Is the doctor in?|Can they ring me when my results are in?|What time is it on?|Who do I speak to?|What is it for?
What are the tablets for?|Which floor are you on?|Where do I sign in?|How long is it for?|Who is it with?|What time is my appointment at?|Is there someone I can talk to?
Is there a number I can ring you on?|Can I come in?|Do I have to come in?|Can I hand it in?|Is that something you can help with?|Can you tell me who my doctor is?|Could you check what my balance is?
Do you know how long the wait is?|Who is it from?|Is my prescription in?|Is there anyone I can go with?|Which pharmacy did you send it to?|Is the heating on?|How old does he have to be?|Do I need this?
How long will it be?|What is it called?|What does it look like?|What's it for?|Is Doctor Shah in?|What time are you open until?|Is there a waiting list I can go on?|Can you turn the heating on?
I'd like to know where the pharmacy is.|I don't know what the tablets are for.|I just want to know what it's for.|I don't know who to speak to.|I need to know what time to come in.|I have no one to come with.
I'd like someone to talk to.|I'd like to know what day it is on.|I'm not sure who to ask for.|Is that the one you're thinking of?|I'd like to know who it's from.""")
# Yes-or-no questions that end on a small word: 25 of 60 were still held without end on 27.12.
WHOLE += lines("""Is it far to walk to?|Is it easy to get to?|Is it hard to find a way in?|Is there a number to ring on?|Have you got a room to wait in?|Is there a chair to sit on?|Are they easy to deal with?
Are you the person to speak to?|Is there a queue to stand in?|Is it worth waiting for?|Is it being dealt with?|Has it been paid for?|Has my form been handed in?|Was my call listened to?|Can I bring someone in?
Can I just walk in?|Can I log in?|Do I need to stay in?|Do I need to ring in?|Can I hang on?|Do I just carry on?|Is this the right number to call on?""")
CUT = lines("""Can you tell me where the|Do you know if the doctor is|What I need is|The problem is|I'm calling because my son is|I need an appointment for|Can I speak to|Can I bring it to|I need to come in for
Can they ring me on|Could you send it to|I have a problem with|I was told to go to|The letter I got is|My appointment is with|I live at|Can you put me through to|I've been waiting for|Is it possible to|I left my bag in
Can I get it from|I hurt my leg on|The person who works there is|Can I pay for|I live in|Is there a|Who do I need to|What I'm trying to|What I'm after is a repeat order of|How long does it usually take for|The last payment I made was at|I got a letter from
Is it possible to speak to|Is it okay to come with|Has it been sent to|Has it been booked for|Has it been moved to|Is there a way to pay with|Is there any chance to talk to|Am I supposed to go to|Was it sent to|Did you want me to|Do I need to speak to|Is he going to be with""")


@pytest.mark.parametrize("words", WHOLE)
@pytest.mark.parametrize("dot", ["as said", ".", ""])
def test_a_whole_question_is_answered(words, dot):
    said = words if dot == "as said" else words[:-1] + dot
    s, out = run([{"t": 40, "in": "prompt", "text": said, "last": True}], until=50, session=at_anything_else())
    assert len(s.call.requests) == 1 and texts(out)[0].startswith("You asked: "), texts(out)
    s, out = run([{"t": 40, "in": "prompt", "text": said, "last": True}], until=50, session=at_reason())
    assert s.call.stage == "name", texts(out)


@pytest.mark.parametrize("words", WHOLE[:12])
def test_it_still_has_the_time_of_a_half_sentence(words):
    if looks_unfinished(words):
        s, out = run([{"t": 40, "in": "prompt", "text": words, "last": True}], until=45, session=at_anything_else())
        assert not texts(out) and not s.call.requests


@pytest.mark.parametrize("words", CUT)
@pytest.mark.parametrize("mark", [".", "?", ""])
@pytest.mark.parametrize("make", [at_anything_else, at_reason])
def test_a_cut_sentence_is_held(words, mark, make):
    assert not may_be_whole(words)
    s = make()
    was = s.call.stage
    s, out = run([{"t": 40, "in": "prompt", "text": words + mark, "last": True}], until=54, session=s)
    assert not texts(out) and not s.call.requests and s.call.stage == was


CAME_IN = [("Can I come in", x) for x in lines("""for a blood test|on Thursday|to get the results|tomorrow morning|this afternoon|for my knee|with my daughter|about the letter|next week|at the end of the month
because of my back|in the morning|for an injection|early on Tuesday|for some advice|the one on Hill Street""")] + [
    ("I want to bring my son in", "for his jab"), ("Can you put me on", "the waiting list"), ("I need to get in", "to see somebody today"),
    ("I'm calling to see if my results are in", "from last week"), ("Who do I speak to", "about my bill"), ("What is it for", "the blue one")]


@pytest.mark.parametrize("gap", [8.0, 20.0])
@pytest.mark.parametrize("first, then", CAME_IN)
def test_the_rest_said_after_the_answer_is_no_name_and_no_second_request(first, then, gap):
    evs = [{"t": 40, "in": "prompt", "text": first + ".", "last": True}, {"t": 40 + gap, "in": "prompt", "text": then.capitalize() + ".", "last": True}]
    s, out = run(evs, until=75, session=at_reason())
    assert s.call.stage == "name" and not s.call.name, (s.call.name, texts(out))
    s, out = run(evs, until=75, session=at_anything_else())
    assert len(s.call.requests) == 1, s.call.requests


@pytest.mark.parametrize("name", ["Sam Lee.", "For Sam Lee.", "The Smiths.", "An Nguyen.", "Tuesday Weld.", "April May.", "Sunday Adeyemi.", "The patient is Joan Bell.",
                                  "This is Ana Weekes.", "It's Maya, my daughter.", "Sam and I need it today.", "For my son, Leo."])
def test_a_name_is_still_a_name(name):
    assert not _reason_goes_on(name)
    s = at_name()
    s.handle(p(name), 30)
    assert s.call.stage == "dob"


SPLIT = lines("""Can you check if the clinic is open on Saturday|Can they ring me when my results are in|Can you tell me whether the doctor will be in tomorrow|Could my son collect it because my leg is broken
Could you ask if she can ring me back|Do you know where the pharmacy is|Can they leave it with a neighbour if I am out|I'd like to know what the opening times are|Could you tell me how long it will take
Can you check whether the prescription has been sent|Can you ask if the pharmacy has it in stock|I need a letter because my boss is asking for one|Can you find out why my order is late
Can you tell me when the next appointment is|I'd like to know why nobody has called me|Can you ask whether the nurse can do it""")


@pytest.mark.parametrize("gap", [8.0, 20.0])
@pytest.mark.parametrize("words", SPLIT)
def test_the_verb_after_a_block_is_not_a_second_request(words, gap):
    for cut in cuts(words):
        s, heard, _ = blocked_at(at_anything_else, words, cut, gap)
        assert len(s.call.requests) == 1, (cut, s.call.requests)


@pytest.mark.parametrize("first, then", [
    ("Can I come when the clinic opens?", "Is there parking?"), ("Can you check if it's ready?", "Can I bring my son?"), ("Can they ring after the weekend?", "Is there parking?"),
    ("Do you know what day?", "Will it be Friday?"), ("Can they come if it rains?", "Are children allowed?"), ("What about Friday?", "Is it open?"), ("Could you ask her?", "Would she mind?"),
    ("Can they let me know?", "What time do you close?"), ("Can I come in?", "Is there parking?"), ("Who do I speak to?", "Can I bring my son?"), ("Is my prescription in?", "What time do you close?")])
def test_a_new_question_stays_a_new_question(first, then):
    s, _ = run([{"t": 40, "in": "prompt", "text": first, "last": True}, {"t": 70, "in": "prompt", "text": then, "last": True}], until=80, session=at_anything_else())
    assert len(s.call.requests) == 2, s.call.requests


@pytest.mark.parametrize("said, back", [
    ("can you ring me before you come", "can we ring you before we come"), ("did you get my letter", "did we get your letter"), ("can i give you my new address", "can you give us your new address"),
    ("is there a number i can ring you on", "is there a number you can ring us on"), ("i'd like you to send it to me", "you'd like us to send it to you"), ("the number you gave me is wrong", "the number we gave you is wrong"),
    ("what do you need me to bring", "what do we need you to bring"), ("can i ring you back later", "can you ring us back later"), ("what time do you close", "what time do you close"), ("which floor are you on", "which floor are you on"),
    ("can i have it delivered to my flat", "can you have it delivered to your flat")])
def test_you_and_i_change_places(said, back):
    assert _as_request(said) == back
