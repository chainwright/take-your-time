"""How often does a sentence stopped halfway read as finished? No phone, no audio, a second to run.

  .venv/bin/python bench/half_sentences.py [-v]
  ANTHROPIC_API_KEY=... .venv/bin/python bench/half_sentences.py --claude     about a minute

The list below was used to write the rules, so it flatters them. half_sentences_unseen.json was not: 60 things
people say on the phone, written by one model, and each cut marked by the same model as open (more must come) or
not. No person has checked those marks. --claude asks the line's own question (voice.stops_halfway) about 120 of
the open cuts, drawn with a fixed seed, and about every finished sentence.

Every sentence is what someone says to a pharmacy, a surgery, a bank, a landlord or a council. It is cut
after each of its words, as a block would cut it. A cut the line takes for a finished sentence gets an
answer after 2.5 to 4 seconds of quiet, into the block; one that reads unfinished is held. Some cuts are
whole sentences in their own right ("I need to cancel my appointment" [on Friday]) and nothing in the words
can tell: those are listed in WHOLE and left out. The second number is the price: finished sentences that
would be held for nothing. ANSWERS are kept apart, because they are what the rules must never hold.
"""
import asyncio
import json
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tyt.normalize import looks_unfinished, may_be_whole  # noqa: E402

SENTENCES = """I'm calling about my repeat prescription
I'm ringing about a letter I got from you
I have a question about my bill
And then I have another appointment at four thirty
I've got an appointment on Thursday and I need to move it
I've been told to ring you about my blood test results
I'd like to know if my prescription is ready
I was wondering if you could help me with something
I wanted to ask whether you have any appointments this week
There's a problem with the boiler in my flat
There's been a mistake on my account
The heating in the flat has stopped working
My daughter has a temperature and I'd like her to be seen
I need some help with my online banking
I need to speak to someone about a payment
I think there's a payment on my card that isn't mine
I lost my card and I need a new one
I want to report a missed bin collection
I'm trying to get through to the billing department
We're moving house and we need to change our address
Could you tell me when the doctor is back
Could you tell me which tablets are ready
Can I book a table for two on Saturday
Is there any chance of an earlier appointment
I can't come on Thursday because I'm working
I haven't received my new card yet
It's about the appointment I have on Monday
It's for my mother and she's eighty two
My tooth has been hurting since Sunday
I spoke to someone yesterday and they said they'd call me back
If it's possible I'd like the early one
I should have had a call from the nurse
The opening hours on your website are different from the sign
You were going to send me a form
He's got a rash and it's getting worse
They're digging up the road outside my house
I'll be away next week so I'd like to come in before that
I would rather not say what it is about
I'm not sure if this is the right number
My name is on the list but I haven't heard anything""".splitlines()

# cuts that are finished sentences as they stand: nothing in the words says more is coming
WHOLE = {
    "i have a question", "i'm calling", "i'm ringing", "and then i have another appointment", "i've got an appointment",
    "i've got an appointment on thursday", "i have", "i've been told", "i'd like to know", "i was wondering", "i wanted to ask",
    "there's a problem", "there's a problem with the boiler", "there's been a mistake", "the heating", "the heating in the flat",
    "my daughter", "my daughter has a temperature", "i need some help", "i need to speak to someone", "i think", "i think there's a payment",
    "i think there's a payment on my card", "i lost my card", "i lost", "i want to report", "we're moving", "we're moving house",
    "could you tell me", "can i book", "can i book a table", "can i book a table for two", "is there any chance", "i can't come",
    "i can't come on thursday", "it's about the appointment", "it's for my mother", "my tooth", "i spoke to someone",
    "i spoke to someone yesterday", "i spoke", "if it's possible", "if it's", "i should have had a call", "the opening hours", "you were going",
    "he's got a rash", "they're digging", "they're digging up the road", "i'll be away", "i'll be away next week", "i would rather not",
    "i would rather not say", "i'm not sure", "i'm working", "i need some", "i'm trying", "my name is on the list", "i need to speak",
    "i haven't received my new card", "i'm calling about my repeat", "i need", "i want", "is there", "it's", "my tooth has been hurting",
    "i've been told to ring", "i've been told to ring you", "i've been told to ring you about my blood test", "i've been told to ring you about my blood",
    "i've got an appointment on thursday and i need to move", "i'm ringing about a letter", "i'm ringing about a letter i got",
    "the heating in the flat has stopped", "my daughter has a temperature and i'd like her", "i spoke to someone yesterday and they said",
    "i think there's a payment on my card that isn't", "i want to report a missed bin", "i'm trying to get through", "i'm trying to get through to the billing",
    "could you tell me when the doctor", "could you tell me which tablets", "is there any chance of an earlier", "i need some help with my online",
    "i haven't received", "i haven't", "the opening hours on your website", "you were going to send me", "you were going to send",
    "i was wondering if you could help", "i was wondering if you could help me", "i was wondering if you could", "we're moving house and we need to change",
    "i lost my card and i need a new", "i'll be away next", "i'll be away next week so i'd like to come", "i'll be away next week so i'd like to come in",
    "it's for my mother and she's eighty", "he's got a rash and it's getting", "they're digging up", "i'm not sure if this is the right",
    "my name is on the list but i haven't", "my name is on the list but i haven't heard", "i would rather", "i should have had a call from the nurse",
    "they're digging up the road outside", "the opening hours on your website are different", "i'd like to know if my prescription",
    "i wanted to ask whether you have any appointments", "i can't", "i can't come on", "if it's possible i'd like the early", "i'd like",
    "there's a problem with the boiler in my", "i want to report a missed", "i'm calling about my", "my tooth has been", "the heating in the flat has",
}

ANSWERS = """Yes, it is. | No, I can't. | That's all I need. | I think it is. | Yes, I have. | That's what I have. | No, thank you.
That's all I've got. | The third of March 1985. | Daniel Harper. | It's Sam Lee. | On Thursday. | Any day. | I don't mind. | At ten a.m.
A repeat prescription. | I need to cancel my appointment. | I'd like to order my repeat prescription, please. | Is it ready?
My boiler isn't working. | I'd like some help. | It's about my bill. | I'm calling to book a table. | What is it about? | I'm not sure.
Whatever you have. | As soon as you can. | If I can. | I wish I could. | No, I haven't. | I don't know if I can. | It is. | They said they would.
Until then. | Not yet. | It was. | Yes, that's right. | About a seven. | My name's Will. | Early May. | I don't know what I need. | Everything I have.
The one I want. | More than I need. | That's the one I got. | I hope they are. | As far as I am. | Tell me what you've got.""".replace("\n", " | ").split(" | ")


def cuts():
    for s in SENTENCES:
        w = s.split()
        for k in range(1, len(w)):
            c = " ".join(w[:k])
            if c.lower() not in WHOLE:
                yield s, c


UNSEEN = json.loads((Path(__file__).parent / "half_sentences_unseen.json").read_text())


def unseen():
    """-> (open cuts, how many the rules take for finished), one-word cuts left out: the rest is what Claude is asked."""
    cut = [c for r in UNSEEN for c in r["open"] if len(c.split()) > 1]
    return cut, [c for c in cut if not looks_unfinished(c + ".")]


async def with_claude(n=120):
    from tyt.voice import ClaudeVoice
    voice, four, took = ClaudeVoice(), asyncio.Semaphore(4), []

    async def ask(words):
        async with four:
            t = time.monotonic()
            yes = await voice.stops_halfway("How can I help?", words)
            took.append(time.monotonic() - t)
            return yes
    await voice.warm()
    cut = random.Random(11).sample(unseen()[0], n)
    whole = [r["said"] for r in UNSEEN] + SENTENCES + [a for a in ANSWERS if len(a.split()) > 1]
    yes = await asyncio.gather(*map(ask, cut + whole))
    rules = [not looks_unfinished(c + ".") for c in cut]
    both = [r and not y for r, y in zip(rules, yes)]
    print(f"{n} unseen open cuts, answered too soon: rules {sum(rules)}, rules and Claude {sum(both)}")
    print(f"held, but only for six seconds, because they may be whole: {sum(looks_unfinished(c + '.') and may_be_whole(c + '.') for c in cut)}")
    print(f"{len(whole)} finished sentences, given 12 s for nothing: {[w for w, y in zip(whole, yes[n:]) if y and not looks_unfinished(w)]}")
    took.sort()
    print(f"Claude's answer: median {took[len(took) // 2]:.2f} s, 95 % within {took[int(.95 * len(took))]:.2f} s")


def main(verbose=False):
    rows = list(cuts())
    # the recogniser closes a block with a full stop as often as not
    bad = [(s, c) for s, c in rows if not looks_unfinished(c + ".")]
    held = [a for a in ANSWERS + [s + "." for s in SENTENCES] if looks_unfinished(a)]
    n = len(ANSWERS) + len(SENTENCES)
    print(f"cuts that say more is coming: {len(rows)}; taken for finished: {len(bad)} ({100 * len(bad) / len(rows):.0f} %)")
    print(f"finished sentences and answers: {n}; held for nothing: {len(held)}")
    seen, late = unseen()
    print(f"unseen open cuts: {len(seen)}; taken for finished by the rules: {len(late)} ({100 * len(late) / len(seen):.0f} %); "
          f"held, but only for six seconds: {sum(looks_unfinished(c + '.') and may_be_whole(c + '.') for c in seen)}")
    if verbose:
        for s, c in bad:
            print("  answered too soon:", c, "…")
        for a in held:
            print("  held for nothing:", a)
    return len(rows), len(bad), n, len(held)


if __name__ == "__main__":
    main("-v" in sys.argv)
    if "--claude" in sys.argv:
        asyncio.run(with_claude())
