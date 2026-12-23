# Five minutes with Take Your Time

## 1. Ring it (a minute, then as long as you like)
**+1 (279) 256-3226**, any phone, no sign-up. Then press **0**.

1. Someone asks for your date of birth. Make one up: say "the third of March, nineteen" and stop.
2. Stay quiet. After 6 seconds she says she's still there. Stay quiet as long as you like.
3. Say "eighty five". She puts the halves together and reads the whole date back. Say "yes".
4. The line tells you how long you stopped, and when Relay said your turn was over. These are the seconds of your own call. Zero is not read out in the menu, and nowhere else does the line mention how long anyone stopped.

A whole practice call (two minutes): press **1** for the pharmacy. Answer the two questions about what worries you with a key each, or press hash (pound) to skip. Ask for your prescription, give a name, then the date. Afterwards the line asks whether the thing you were worried about happened. Press **star** at any moment to stop.

Another two minutes: press **4** and describe a call you have been putting off, in a few words. The person who answers is written while it rings.

## 2. Where to look in the code
| Question | File |
|---|---|
| Who decides that the caller has finished? | `tyt/floor.py`: Relay closes a turn after at most 5 seconds of quiet; this decides whether it was one |
| Which half-sentences are held? | `looks_unfinished` and `date_started` in `tyt/normalize.py` |
| How is Relay re-tuned for each question? | the `config` messages in `tyt/session.py` |
| And the ones no rule can see? | `stops_halfway` in `tyt/voice.py`: Claude is asked while you're quiet; `bench/half_sentences.py --claude` |
| What stops the model saying the wrong thing? | `vet` in `tyt/voice.py`: banned words, the date exactly as heard, 35 words, 1.2 seconds, or the scripted line |
| How does press 9 reach the real call? | `tyt/bridge.py`: the Relay session ends, `/after` answers with a plain `<Dial>` |

## 3. What was measured
- Real stammered speech over real phone calls, long blocks: Relay at its most patient replied inside the block 6 times of 6, with our floor holder 2 of 6. A pilot, 42 calls: `bench/RESULTS_R2.md`.
- 101 generated hostile conversations, all pass: `.venv/bin/python bench/bench.py`, a few seconds, no phone needed.
- 1322 tests: `.venv/bin/python -m pytest`.

Setup is in the README under "Run it".
