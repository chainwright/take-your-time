# Five minutes with Take Your Time

## 1. Ring it (a minute, then as long as you like)
**+1 (279) 256-3226**, any phone, no sign-up. Then press **0**.

1. Someone asks for your date of birth. Make one up: say "the third of March, nineteen" and stop.
2. Stay quiet. After 6 seconds she says she's still there. Stay quiet as long as you like.
3. Say "eighty five". She puts the halves together and reads the whole date back. Say "yes".
4. The line tells you how long you stopped, and when Relay said your turn was over. These are the seconds of your own call. Zero is not read out in the menu, and nowhere else does the line mention how long anyone stopped.

Can't ring right now? Hear one of our test calls with that 0, 49 seconds: https://automate-ai.live/take-your-time/

A whole practice call (two to three minutes): press **1** for the pharmacy. Answer the two questions about what worries you with a key each, or press hash (pound) to skip. Then it offers a line for saying you stammer first: press one to try it, or just wait. Ask for your prescription, give a name, then the date. Afterwards the line asks whether the thing you were worried about happened. Press **star** at any moment to stop.

About as long again: press **4** and describe a call you have been putting off, in a few words. The person who answers is written while it rings.

## 2. By criterion
| Criterion | Hear it or open it |
|---|---|
| Technological Implementation | ConversationRelay re-tuned for each question, partials, keys, interrupts, session end and `<Dial>`: "How Twilio powers it" in the README, `tyt/server.py`, `tyt/session.py`. Claude behind hard checks: `tyt/voice.py` |
| Design | Press 0: a stop in the middle of a date, held past Relay's five seconds. "I can't" and a pause is not taken as "stop": `tests/test_half.py` |
| Potential Impact | For adults who stammer: 65% said their last call to a business was mishandled (STAMMA, 2025; link in the README). Press 4 for a call you dread, then 9 for the real one |
| Innovation | It checks the fear, not the speech: what you were afraid of, and whether it happened. Then it steps out of the call: `tyt/bridge.py` |
| Presentation | The film, and any phone |

## 3. Where to look in the code
| Question | File |
|---|---|
| Who decides that the caller has finished? | `tyt/floor.py`: Relay closes a turn after at most 5 seconds of quiet; this decides whether it was one |
| Which half-sentences are held? | `looks_unfinished` and `date_started` in `tyt/normalize.py` |
| How is Relay re-tuned for each question? | the `config` messages in `tyt/session.py` |
| And the half-sentences no rule can see? | `stops_halfway` in `tyt/voice.py`: Claude is asked while you're quiet; `bench/half_sentences.py --claude` |
| What stops the model saying the wrong thing? | `vet` in `tyt/voice.py`: banned words, the date exactly as heard, 35 words, 1.2 seconds, or the scripted line. For your own call, `tyt/own.py`: 20 words, no promises, no advice |
| How does press 9 reach the real call? | `tyt/bridge.py`: the Relay session ends, `/after` answers with a plain `<Dial>` |

## 4. What was measured
- Real stammered speech over real phone calls, long blocks: Relay at its most patient replied inside the block 6 times of 6, with our floor holder 2 of 6. Three recordings, each block stretched by 6 and by 10 seconds. On blocks as recorded, Relay's smart turn cut in on 0 of 6 and ours on 1 of 2. A pilot, 42 calls, on the build of 21 December: `bench/RESULTS_R2.md`.
- 101 generated hostile conversations, all pass: `.venv/bin/python bench/bench.py`, a few seconds, no phone needed.
- 4742 tests: `.venv/bin/python -m pytest`.

Setup is in the README under "Run it".
