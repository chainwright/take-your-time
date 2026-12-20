# Take Your Time

A phone line that never hangs up on you.

Take Your Time is a practice line for adults who stammer (stutter). You call a real phone number and rehearse the calls people dread most: ordering a repeat prescription, booking a doctor's appointment, getting through a bank's security questions. The receptionist on the other end waits through blocks, never finishes your words and never praises fluency. When the call is done it tells you what you got done, not how you sounded, and nudges you towards making the real call.

Status: calls run live through ConversationRelay from a browser client (Twilio Voice SDK; timings in `bench/live_call_2026-12-14.jsonl`). The public phone number goes up next.

What the first live calls changed: with `partialPrompts` off, a 9-second block in the middle of a date of birth was invisible to us, so the silence ladder spoke over the caller as they resumed. Partial prompts are now on. The recogniser also spelled a stammered "th" as `the t h.`; spelled-out sounds now hold the floor instead of getting an answer.

## Why
- 96% of people who stammer say it has made calling a business difficult; 14% were hung up on during their last call, and 94% find saying their name or date of birth hard (STAMMA phone-accessibility survey, Oct 2025, n=356).
- Blocks of 5 to 10 seconds are common ("Silence on the line", STAMMA 2025). Voice agents end the caller's turn long before that.

## How Twilio powers it
| Twilio | What we do with it |
|---|---|
| Phone number + `<Connect><ConversationRelay>` | Any phone, no app. The welcome line says what it is and the rules: an AI practice line for people who stammer, take all the time you need, star ends the call. |
| ConversationRelay turn detection (`turnDetection`, `turnMinSilence=2000`, `speechTimeout=5000`, `eotThreshold=0.9`) | The most patience Relay allows. It still isn't enough for a 10-second block, so our own floor holder sits on top (below). |
| `interruptible="any"` | Any sound from the caller stops the receptionist mid-sentence. |
| DTMF over the WebSocket | Menu, a one-key prediction, star to stop, "press two twice" to ask for more time, and a keypad route for the date of birth, offered with the question itself. It is never offered in the middle of a block. |
| `config` message mid-call | Patience follows the question: `turnMinSilence=700`, `speechTimeout=1500`, `eotThreshold=0.8` while the line waits for a yes or no, back to the maximum for names, dates and requests. The receptionist has her own voice, the coach's returns for the debrief. After a finished call, and only if the caller agrees, the same call again with a busier receptionist. |
| `play` message | A short ring between the coach and the receptionist. |

## The floor holder (`tyt/floor.py`)
Relay hands us a "finished" turn after at most 5 seconds of silence. For someone in a block that turn is often a fragment ("my date of birth is"). The floor holder:
- keeps a turn that looks unfinished and says nothing until the rest arrives;
- answers silence with the script STAMMA recommends: wait at least 15 seconds, then "I'm still here. Take all the time you need.", then offer more time ("press two twice"; at the date-of-birth question, where keys are the date, "carry on whenever you're ready"). It never hangs up;
- reads names, dates and numbers by meaning, not word by word (`tyt/normalize.py`): "the th third of March nineteen nineteen eighty five" is the 3rd of March 1985. It reads the date back to confirm instead of asking the caller to repeat it.

## The receptionist (`tyt/receptionist.py`, `tyt/voice.py`)
The call's structure (what to ask, which date to read back) is code. Claude only rewords each line in the chosen manner and answers off-script questions in a few words. Its output has to pass hard checks, or the line from the call plan is used instead:
- no banned phrases ("relax", "take a breath", "well done", "fluent"…);
- the read-back date word for word;
- at most 35 words;
- answered within 2.5 s.

## Tests
- `pytest`: 39 unit tests (floor holder, normalizer, session, server, voice rails).
- `bench/bench.py`: 101 generated hostile calls in 8 classes (dates with stammer repeats, split names, blocks of 5–600 s, wrong read-backs, real repeated digits like 11/11/1999, interruptions, keypad, wording). 101/101 pass on transcripts from our stammer model; real recordings are in Bench R below.
- `bench/bench_r.py` (next, needs the live number): 207 windows of real stammered speech from the SEP-28k dataset (Apple, block-labelled podcast clips) played through a real phone call, Relay's own turn-taking vs ours inside each labelled block.

## Run it
```
uv venv -p 3.12 .venv && uv pip install -p .venv fastapi "uvicorn[standard]" python-multipart twilio anthropic pytest httpx
TWILIO_AUTH_TOKEN=... PUBLIC_HOST=your.host .venv/bin/uvicorn tyt.server:app --port 8080
```
Point the number's voice webhook at `https://your.host/voice`.

The public line runs on [Modal](https://modal.com) in the US, one always-warm container (`deploy/modal_app.py`):
```
modal secret create tyt-line PUBLIC_HOST=<workspace>--tyt.modal.run TWILIO_AUTH_TOKEN=... ANTHROPIC_API_KEY=... TYT_MODEL=claude-haiku-5-5
modal deploy deploy/modal_app.py
```
In two recorded test calls on that host the receptionist's line was ready 0.5 to 0.8 s after the caller's turn closed (12 of 12 lines).

## What it is not
It is not therapy and makes no clinical claim. It doesn't keep audio. It is a rehearsal room on the real phone network, a step towards the real call, not a substitute for it.
