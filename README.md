# Take Your Time

A practice phone line that waits through blocks.

Take Your Time is a practice line for adults who stammer (stutter). You call a real phone number and rehearse the calls people dread most: ordering a repeat prescription, booking a doctor's appointment, getting through a bank's security questions, or the call you actually have to make. The receptionist on the other end waits through blocks, never finishes your words and never praises fluency. When the call is done it tells you what you got done, not how you sounded, and nudges you towards making the real call.

Status: the line is up on a public US number, **+1 (279) 256-3226**, hosted on Modal. Timings of an early browser call are in `bench/live_call_2026-12-14.jsonl`.

What the first live calls changed: with `partialPrompts` off, a 9-second block in the middle of a date of birth was invisible to us, so the silence ladder spoke over the caller as they resumed. Partial prompts are now on. The recogniser also spelled a stammered "th" as `the t h.`; spelled-out sounds now hold the floor instead of getting an answer.

## Why
- 98% of people who stammer said calling a business was difficult, and 14% were hung up on during their most recent call to one (STAMMA survey of 356 people who stammer, September 2025; [press release, 16 Oct 2025](https://www.mynewsdesk.com/uk/stamma/pressreleases/uk-businesses-failing-in-their-duty-to-people-who-stammer-3410860)).
- "Sometime I just can't say a word, or need 5-10 seconds to say it. And the person on the other end thinks that it's a bad line and hangs up." (a caller quoted in STAMMA's "Silence on the line", 2025). Voice agents end the caller's turn long before that.

## How Twilio powers it
| Twilio | What we do with it |
|---|---|
| Phone number + `<Connect><ConversationRelay>` | Any phone, no app. The welcome line says what it is and the rules: an AI practice line for people who stammer, take all the time you need, press star at any time to stop, and four for your own call. |
| ConversationRelay turn detection (`turnDetection`, `turnMinSilence=2000`, `speechTimeout=5000`, `eotThreshold=0.9`) | The most patience Relay allows. It still isn't enough for a 10-second block, so our own floor holder sits on top (below). |
| `interruptible="any"` | Any sound from the caller stops the receptionist mid-sentence. If that sound stopped a question before it was asked and no words follow for 5 seconds, the question is said again, once. |
| `reportInputDuringAgentSpeech="speech"` | Relay's default drops what the caller says while the line is talking: on a recorded test call "Yes, it is." said under the read-back never arrived. Now it does. The line's own echo and double reports are filtered out. |
| DTMF over the WebSocket | Menu (four choices), a one-key prediction, 1 to try saying you stammer first, star to stop, 1 to be remembered after a call and 9 to be forgotten, 2 to ask for more time while the practice call is on, and a keypad route for the date of birth, offered with the question itself. It is never offered in the middle of a block. A caller from a +1 number types and hears the date month first (03041990 is March 4th, 1990) and gets US wording and an American receptionist; everyone else gets day first and a British one. |
| `config` message mid-call | Patience follows the question: `turnMinSilence=700`, `speechTimeout=1500`, `eotThreshold=0.8` while the line waits for a yes or no, back to the maximum for names, dates and requests. The receptionist has her own voice, the coach's returns for the debrief. After a finished call, and only if the caller agrees, the same call again with a busier receptionist. |
| `play` message | A short ring between the coach and the receptionist. |

## The floor holder (`tyt/floor.py`)
Relay hands us a "finished" turn after at most 5 seconds of silence. For someone in a block that turn is often a fragment ("my date of birth is"). The floor holder:
- keeps a turn that looks unfinished and says nothing until the rest arrives;
- answers silence on the timing STAMMA gives call handlers ([12 Nov 2024](https://stamma.org/about-us/blog/blog-call-centres-bad-lines-silent-calls): wait at least 15 seconds; after another 30, ask the caller to tap if they want you to stay). The words are ours: "I'm still here. Take all the time you need.", then, 30 seconds later, an offer of more time ("If you'd like me to keep waiting, press two."; at the menu, the 0 to 10 and the date-of-birth question, where keys already mean something, only "Carry on whenever you're ready."). The floor holder never ends a call (see Limits for what does);
- answers a finished sentence itself. Relay waited 5 seconds or more after one turn in four ("My name is Daniel Harper." among them). The line now replies once the words have stood still for 2.5 seconds after a closed sentence, 4 seconds when the recogniser put no full stop, and not at all while the turn looks unfinished. `TYT_EARLY_CLOSE=0` turns this off;
- knows the price of that: someone in a block after a sentence that sounded finished gets an answer too early. When they go on and stop the next question before it was asked, their words are not taken as the answer to it ("And could it be delivered?" is not a name, "Harper." is the rest of one). The question is said again, once;
- takes the last partial as the turn when Relay never sends the final one (7 seconds of silence);
- lets "Hi." and "Sorry." pass as what they are. They are not the reason for the call or the caller's name, and the line stays quiet after them;
- reads names, dates and numbers by meaning, not word by word (`tyt/normalize.py`): "the th third of March nineteen nineteen eighty five" is the 3rd of March 1985. It reads the date back to confirm instead of asking the caller to repeat it.

## The receptionist (`tyt/receptionist.py`, `tyt/voice.py`)
The call's structure (what to ask, which date to read back) is code. Claude only rewords each line in the chosen manner and answers off-script questions in a few words. Its output has to pass hard checks, or the line from the call plan is used instead:
- no banned phrases ("relax", "take a breath", "well done", "fluent", "no rush", "take your time"…);
- the read-back date word for word;
- at most 35 words;
- after your answer to your own call's open question, none of your words said back: three of them in a row that the scripted line doesn't itself contain, and the scripted line is used;
- ready within 1.2 s of being asked for. The request goes out while the caller's last words are still settling, so on most turns the wording is there before the turn closes. Late or failed, the scripted line is spoken at once.

"Sorry, what was that?" gets the same question again, word for word, from whoever asked it.

## Your own call (`tyt/own.py`)
Nobody dreads "a pharmacy". They dread the dentist to move Thursday's appointment, the council about a bin, the landlord about the boiler. Press four and the line asks: "Tell me who you need to ring, and what for. A few words is plenty. Take the time you need." The answer is held through blocks like any other turn. Then the 0 to 10 guess, "Okay, ringing them now." and the ring. While that happens Claude writes the other end of that call: who answers, the greeting, what they say when it's sorted, and a brisker version for the busier level.

The call's shape stays in code: greeting, the reason, the name, the date of birth only where a real place would ask for it (a dentist yes, a landlord no), then the one open question that place would ask ("Which day would suit you instead?", "Which day was your bin missed?"), then "Anything else?". That question is the hard part for many people who stammer: you can't rehearse the exact words, you have to find them on the spot. Whatever you answer is taken as it comes ("Thanks, I have that noted down."): it is never checked, never said back and never kept, so it can't be wrong. What Claude writes has to pass checks or it isn't used: at most 20 words a line, plain spoken English, none of the banned phrases, no question the line can't follow up (address, phone number, account), nothing promised beyond the call. If it fails, or isn't back within 2 seconds of the ring ending, the built-in call nearest your words answers instead (dentist or GP: the surgery; prescription: the pharmacy; card: the bank), or a front desk that takes a message.

If the words sound like an emergency (an ambulance, 999, someone hurt, a fire, a gas leak, chest pain, a stroke; a fixed list of phrases in `tyt/own.py`, not a model), nothing goes to Claude. The line says: "If someone is in danger right now, hang up and call 911. This is only a practice line. If it's not happening now and you want to practise this call, press one." A +44 caller hears 999; any other or a withheld number hears "your local emergency number: 999 in the UK, 911 in the US". The check is plain keywords, so "my daughter got hurt at PE" trips it too: one (or yes) carries on with the call as described, star stops, and silence does not end the call; after 20 seconds the line says the number and the two keys once more, then waits. Words about wanting to hurt yourself get the support numbers instead, as everywhere on the line.

## Before and after the call (`tyt/session.py`)
Before the call the line asks one thing: zero to ten, how badly might it go? Then, on the first practice of a call only, one optional offer: "Some people start by saying: I have a stammer, so I may take a little longer. Want to try that first? Press one, or just wait." A +1 caller hears "I stutter". One, or yes, and the coach says "Okay. Say it when they answer."; whatever the caller manages to say first, she answers "Of course. Take the time you need. I'm listening." and the call goes on as usual. If the request comes in the same breath, it is answered right after. Silence, any other key or "no thanks" puts the call through, about two and a half seconds after the offer ends. It works the same for your own call (the offer comes before the ring, while Claude writes the other end) and is not asked again on the busier or same-again call. In one study, listeners more often rated speakers who said at the start that they stutter as friendly, outgoing and confident ([Byrd, McGill, Gkalitsiou & Cappellini 2017, AJSLP 26(1):69–80](https://pubs.asha.org/doi/10.1044/2016_AJSLP-15-0164), n=173). Saying it is still a choice; the line offers the rehearsal and doesn't push it. Nothing about it is kept or logged (the turn trace below, when it is switched on, shows that turn like any other, for a while and in memory only), and her answer is fixed text, not sent to Claude. `TYT_DISCLOSE=0` turns it off.

Afterwards it asks how badly it did go, takes a number or a phrase ("about a three", "better than I thought", "it was hard"), and says the two side by side: "Before the call you said 7. Now you say 3." A phrase is said back as the caller's phrase, not turned into a score. Then what got done ("you ordered your repeat prescription"), never how the speech sounded.

If it went no worse than feared, the caller is offered the same call with a busier receptionist: shorter lines, never rude, and the line waits exactly as long as before. If it went worse, the offer is the same call again at the same level. Once a call has been finished, every way out names the real call. Saying no to another go ends on "If you can, make the real call today, while this one is fresh." (after a call the caller rated worse than feared or called hard: "The real call can wait until you choose."). Star ends on "If you'd like to try the real call, now is a good time.", or "When you're ready, try the real call." during a second call, or the can-wait line after a hard one. Where the line then offers to remember, that sentence comes just before the offer, and the last words are "Okay. Bye for now." or "Done. When you ring from this number again, I'll tell you how this one went. Bye for now." Star before any call is finished says only "Okay, stopping here. You can call back any time." The 30-minute cap and the four refusals at the door (10 calls a day, withheld numbers, the line's minutes for the day, every line busy) end on "If you'd like to try the real call, now is a good time." The crisis and emergency lines don't mention the real call.

Before hanging up the line asks once: "Want me to remember how this went, for next time? Press 1. Or just hang up." Only a 1 keeps anything (`tyt/memory.py`). The next call from that number then opens with one line about last time, "Welcome back. Last time, on the pharmacy call, you said 7 before and 3 after. Press 9 and I'll forget it.", so the guess and the outcome can be set against the new guess. If last time went worse than the guess, or the caller called it hard, the numbers are not read out again: "Last time you practised the pharmacy call. One hard practice is not a forecast."

## When it gets too much (`tyt/care.py`)
"Can I have a minute?" is a pause, the same as pressing two. "I can't do this", "stop" or "I need help" stop the role-play at once, through repeated sounds and a trailing "sorry" too. The coach says the call is stopped and gives three ways on: carry on, pause, or finish. No "relax", no "take a breath", no guess at how the caller feels. Words that sound like a crisis get the numbers of people who can help (988 in the US; Samaritans 116 123 in the UK; Childline 0800 1111 for under-18s in the UK; anywhere else, the local emergency number). The line does not end that call itself: it stays until the caller presses star or hangs up, says the numbers once more after 45 seconds and every five minutes after that, and only the 30-minute cap on every call ends it. "Hopeless" on its own (not "hopeless at phone calls") may be about the call or about more: it stops the role-play, gives 988 and Samaritans once, and leaves the choice with the caller: press one to carry on, two for a pause, star to finish. All of this is fixed text; the model is not asked.

## Watching a call: the turn trace (`tyt/trace.py`)
On the phone nobody can see the thing this line is for. The turn trace is a page that shows one call as it happens, turn by turn: the caller's words as they arrive (grey while the recogniser is still changing them, black once heard), a bar for each stretch with no new words with its length in seconds, the moment the line decided the caller had finished and why, in plain words ("Relay closed the turn after 1.3 s of quiet, but it stops on "is", so the sentence isn't over. Kept waiting."; "A full date. Relay closed the turn after 0.7 s of quiet."), and the line's reply. A panel at the bottom counts the current silence and marks when the line will answer or say "I'm still here". The say-it-first offer and the caller's turn after it get their own headings.

It is one static page served by the app, updated live over Server-Sent Events from the call's events in memory. It only reads the call: anything that goes wrong in it is swallowed, and a slow or closed page misses events rather than holding the call up.

It is off unless `TYT_TRACE_KEY` is set. Then `https://your.host/trace?k=<key>&call=latest` follows the newest call (or `call=<call sid>` for one call). Without the key, or with a wrong one, both the page and its stream answer 404.

## Tests
- `pytest`: 758 tests. Besides the units (floor holder, normalizer, session, server, voice rails) they cover the prediction loop, the care path, words over the line, replays of three recorded test calls (`tests/fixtures/`), and the findings from reading six whole conversations as a caller (`tests/test_read_through.py`).
- `bench/bench.py`: 101 generated hostile conversations in 8 classes (dates with stammer repeats, split names, blocks of 5–600 s, wrong read-backs, real repeated digits like 11/11/1999, interruptions, keypad, wording), fed as text events straight into the session: no phone, no Relay, no speech recogniser. 101/101 pass (`bench/RESULTS.md`).
- Bench R (`bench/bench_r.py`, and its rebuild `bench/bench_r2.py` with the plan in `bench/PLAN_R2.md`) plays windows of real stammered speech from the SEP-28k dataset (Apple, block-labelled podcast clips) into the line over a real phone call, to compare Relay's own turn-taking with ours inside each labelled block. **No valid run through a real phone call exists yet.** The only run so far (14.12, 30 windows, `bench/RESULTS_R.md`) is withdrawn: its clips played while the call was still at the menu, so they never reached the floor holder.

## Run it
```
uv venv -p 3.12 .venv && uv pip install -p .venv fastapi "uvicorn[standard]" python-multipart twilio anthropic pytest httpx
TWILIO_AUTH_TOKEN=... PUBLIC_HOST=your.host .venv/bin/uvicorn tyt.server:app --port 8080
```
Point the number's voice webhook at `https://your.host/voice`.

The public line runs on [Modal](https://modal.com) in the US, one always-warm container (`deploy/modal_app.py`):
```
modal secret create tyt-line PUBLIC_HOST=<workspace>--tyt.modal.run TWILIO_AUTH_TOKEN=... ANTHROPIC_API_KEY=... TYT_MODEL=claude-haiku-5-5
modal secret create tyt-memory TYT_MEMORY_KEY=<a long random string>
modal deploy deploy/modal_app.py
```
To switch the turn trace on, add `TYT_TRACE_KEY=<a long random string>` to the `tyt-line` secret and deploy again; remove it and deploy to switch it off. Locally: `TYT_DEV=1 TYT_TRACE_KEY=test uvicorn tyt.server:app`, then open `http://127.0.0.1:8000/trace?k=test&call=latest`.

`TYT_MEMORY_KEY` lets the line remember callers who ask; the records live on a Modal Volume named `tyt-memory`. Create `tyt-memory` with `TYT_MEMORY_KEY=` (empty) and the feature is off.

Measured on recordings of three test calls through the real phone network (`bench/ANSWER_WAIT_2026-12-20.md`): 29 of 30 answers began 1.4 to 3.2 s after the caller's last sound, one after 6.3 s. The wait is on purpose, so that a pause is not taken for the end.

## What it is not
It is not therapy and makes no clinical claim. It is a rehearsal room on the real phone network, a step towards the real call, not a substitute for it.

It has not yet been tried by people who stammer. Everything above was tested on recordings, generated calls and our own test calls. Use your real name if you'd like to practise it; the line never saves it or writes it to a log (it passes through Twilio and Anthropic during the call, and shows in the turn trace while that is switched on). Any date of birth is fine.

## What happens to what you say
- No audio is recorded or kept.
- During the call your speech passes through Twilio, which turns it into text with Deepgram and speaks the line's words with ElevenLabs. To word the receptionist's next line, that text and the scripted line go to Anthropic's API. For your own call, the few words you say about who you're ringing go there too, once, to write the other end of the call.
- The server logs one line per finished call: the scenario ("own" for your own call, and whether a built-in call stood in for Claude's), the two 0 to 10 numbers, and counts (turns held, read-backs corrected). Not your words, not your number.
- The turn trace (off unless `TYT_TRACE_KEY` is set) shows what was said, the name and date of birth included, to whoever has that key, while the call happens and for up to an hour after it ends. It is kept in the server's memory only: the last three calls, never written to disk or to the log, gone when the server restarts. Of your number it shows the last two digits. Digits typed while the line is taking a date of birth show as dots. The key travels in the page's address, so the app leaves it out of its access log; use a long random key and treat the link like a password.
- To cap calls at 10 a day per number, the server keeps an unkeyed SHA-256 hash of the day and the number, in memory, for that day only. Phone numbers are few enough that such a hash can be reversed by trying them all, so while it lasts it is as good as the number.
- Nothing is kept between calls unless you press 1 when the line offers to remember. Then it keeps one small record: which practice call (for your own call, only that it was your own, never who or what), your two 0 to 10 numbers (or, if you answered in words, only whether it went better, the same, worse, okay or hard), the day, and how many practices you have saved. Not your words, not your number. The record is filed under a keyed hash (HMAC-SHA256) of your number; the key is a server secret, `TYT_MEMORY_KEY`, and without it the line remembers nobody and offers nothing.
- Anyone who rings from the same phone hears that line about last time. Press 9 while it plays, or say "forget", and the record is deleted at once. A record not saved again for 90 days is deleted too.

## Limits
A call ends after 30 minutes: "We've been on the line a long while, so I'll end this call here. Ring again whenever you like. If you'd like to try the real call, now is a good time." (on the crisis path, the support numbers once more instead). One number can make 10 calls a day; the eleventh hears that and is asked to ring tomorrow. Withheld numbers (anonymous, restricted, unknown) share one count of 10. The whole line gives 300 minutes a day across all callers and takes 3 calls at once; a call past either limit hears one sentence saying so ("Every practice line is in use right now. Ring again in a few minutes." or "This practice line has given all the time it has for today. Ring again tomorrow.") and ends before it starts. The counts live in the server's memory and start again when it restarts. Silence ends a call in one place only: after "Want me to remember how this went, for next time? Press 1. Or just hang up.", 10 seconds of silence count as no, and the line says "Okay. Bye for now." and hangs up. Anywhere else, the crisis and emergency lines included, silence gets waiting and, outside those two, the nudges above; the 30-minute cap still applies. All four limits can be changed (`TYT_CALL_CAP_MIN`, `TYT_CALLS_PER_DAY`, `TYT_GLOBAL_MIN_PER_DAY`, `TYT_MAX_CONCURRENT`; 0 turns the last three off).

The voice webhook (`/voice`) answers 403 without a valid `X-Twilio-Signature`, and the ConversationRelay socket (`/relay`) is closed (code 1008) without one. Both checks need `TWILIO_AUTH_TOKEN` and are skipped under `TYT_DEV=1`. Reachable without a signature: `/health` (build id, and whether a memory key is set); the line's audio files `/hush.wav`, `/ring.wav`, `/ring-us.wav` and `/voices/<name>` (only files of the configured voices); the Media Stream socket `/ear`, which for now logs an unsigned handshake and lets it in (`TYT_WS_SIGNATURE=enforce` closes it instead); `/phone`, `/phone/token` and `/phone/clip/<name>`, the browser phone for our own test calls, which answer 404 unless `TYT_WEBPHONE_KEY` is set and given; `/trace` and `/trace/events`, 404 unless `TYT_TRACE_KEY` is set and given; and `/bench/clip/<name>`, 404 unless `TYT_BENCH_TOKEN` is set and given.

## Credits and licence
Code: MIT, see `LICENSE`. `bench/bench_r.py` uses clips from SEP-28k (Lea et al., Apple, 2021), which is licensed CC BY-NC 4.0; the clips are not in this repository.
