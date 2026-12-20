# Bench R v2: experiment plan

Written before the code. The run order, the gates and the "not better" rule below are
fixed here; the pilot may change only the thresholds marked *(pilot)*, and only before
the main run starts.

## Question

1. Does the line talk over a caller who blocks or repeats less often than a Twilio
   ConversationRelay app with Twilio's own turn settings?
2. How much extra waiting does a caller with fluent speech get for it?

## What was wrong with v1

- The clip played 12 s after `setup`, while the call was still in the menu. The floor
  holder only switches on when the practice call starts, so it never took part: all 30
  "ours" rows read "no | no".
- The baseline removed `turnDetection`, so it was Relay with Smart Turn off, not the
  best Twilio setting.
- Only interruptions were counted. The price of patience (waiting after a finished
  sentence) was never measured.
- Timing came from this machine's clock (`setup + 12 s`), with ±0.5 s error.

## Arms

Same receptionist script, same reply code, same speech-to-text and voice, scripted
wording (no language model in the reply path). Only the two things under test change.

| arm | Relay turn settings | reply rule |
|---|---|---|
| A `relay_default` | no `turnDetection` (speech-to-text silence ends the turn) | answer every finished turn |
| B `smart_turn_default` | `turnDetection="true"`, Twilio defaults (docs: `eotThreshold` 0.8, `turnMinSilence` 300 ms, `speechTimeout` 2000 ms) | answer every finished turn |
| C `smart_turn_max` | `turnDetection="true"`, `eotThreshold` 0.9, `turnMinSilence` 2000, `speechTimeout` 5000 (the documented maxima) | answer every finished turn |
| D `ours` | same as C | floor holder: a turn that looks unfinished is held, not answered |

C is the best Twilio-only setting for long pauses: Twilio's guidance for longer turns is
to raise `turnMinSilence`, and C raises every knob to its documented limit. The claim
under test is D against C. B is "what a developer gets by switching Smart Turn on".
A is kept only as a reference to v1.

Every arm asks Relay for `events="config-updated"`. Relay echoes the settings in force
when the session starts; a row counts only if the echo matches the arm.

## The call

Both legs are Twilio's. This machine never carries audio.

1. The runner creates a call with the REST API to a bench endpoint (a second Twilio
   number or a SIP domain; never the live line) with dual-channel recording.
2. The answering leg gets the arm's `<ConversationRelay>` TwiML from the bench server.
   On `setup` the bench server feeds the session the two key presses that a caller would
   make (scenario, prediction), so the call is in the practice-call stage from its first
   second, and sends the receptionist's greeting. The session code is the shipped one.
3. The calling leg runs `<Pause/><Play>clip</Play><Pause/><Hangup/>`. Twilio downloads the
   clip before it plays it and caches it, so playback does not depend on this machine.
4. After the call the runner downloads the two-channel recording.

**Time comes from the recording only.** The clip is found in the caller channel by
matching its loudness envelope; the line's speech is found in the other channel by
energy. The server log is used for what cannot be heard: the stage, the Relay prompts,
whether the floor holder held a turn, and whether a sound from the line was a reply or
a silence nudge.

## Stimuli

Identical files in every arm that uses them.

- **S, real blocks:** 30 SEP-28k windows (8 s, 8 kHz mu-law, a 3-s clip labelled Block
  by at least 2 of 3 annotators, 4 s before it and 1 s after), drawn with a fixed seed,
  spread over the four episodes.
- **L6, L10, long blocks:** the same 30 windows with the longest pause inside the
  labelled block stretched by 6 s and by 10 s. The filler is noise at the clip's own
  floor level. This is an edit, not a recorded 10-s block, and the report says so.
  Reason: the labelled blocks are 3 s, shorter than Relay's 5-s `speechTimeout`, so
  without it Relay never hands the floor holder an unfinished turn and D equals C by
  construction.
- **F, fluent:** 10 complete answers to "how can I help?" in 2 synthetic voices (20
  clips), text known. Synthetic speech is not a real caller; it is used because the
  text and the true end of speech are known exactly.

Audio stays outside the repository (podcast audio belongs to its owners; SEP-28k labels
are CC BY-NC 4.0). The repository holds file names and texts only.

## Matrix and order

| set | arms | calls |
|---|---|---|
| S (30) | A B C D | 120 |
| L6 (30) | B C D | 90 |
| L10 (30) | C D | 60 |
| F (20) | A B C D | 80 |
| repeat: 10 of the L6 clips, twice more | C D | 40 |
| **total** | | **390** |

Order: clips are shuffled with a fixed seed; the arms of one clip run back to back in
random order, so a drift in network or load hits all arms alike. The full list is
written to `plan.jsonl` before the first call.

**Why these counts.** The main test is paired (same clip, C and D) on L6 + L10: 60
pairs. With an exact one-sided McNemar test at 0.05, 60 pairs give 86% power if D
avoids a cut in 20% of clips where C cuts and adds one in 3% (74% for 15% vs 2%);
30 pairs would give 47%. The repeat block measures how often the same clip and arm
give a different answer on another call; if that is above 15%, the report says the
single-call rows are noisy and widens nothing silently.

## Metrics

For S and L rows (the caller is still talking at the end of the clip):

- **Cut:** the line starts to speak between the first and the last speech of the clip.
  Reported twice: replies only (the line took the turn) and any sound (replies and the
  "I'm still here" nudge).
- **Layer exercised:** Relay ended a turn inside the clip and the floor holder held it.

For F rows (a complete answer):

- **Response gap:** seconds from the end of the clip's speech to the line's first
  sound; median, 90th percentile, maximum.
- **False hold:** no reply within 8 s of the end of speech.
- **Lost words:** words of the known text that are missing from the turn the line
  answered. Each is assigned to one cause:
  - *did not reach Twilio*: that part of the clip is missing from the recording;
  - *reached Twilio, not transcribed*: the audio is in the recording, the word is in no
    Relay prompt;
  - *transcribed, dropped by us*: the word is in a Relay prompt and not in the turn we
    answered.

The same split works on any dual-channel recording with a known clip (`diagnose`), so
it can be pointed at a browser self-call too.

## When a row does not count

A row is dropped, with its reason, if any of these fails. Dropped rows are re-run at
the end, at most twice.

1. The recording exists and has two channels.
2. The whole clip is in the caller channel: envelope match ≥ 0.6 overall and ≥ 0.4 in
   every second that has speech *(pilot)*.
3. The line had finished its greeting: 0.5 s of silence on the line channel before the
   clip starts, and the greeting is there before it.
4. The session was in the practice-call stage when the first prompt arrived, and stayed
   there.
5. Relay's settings echo matches the arm.
6. Machine load: 1-minute load average at most 1.0 per core at the start and the end of
   the call *(pilot)*. The runner waits for it before dialling.
7. The server answered a finished turn within 250 ms (its own clock).
8. No Relay `error` message; the call completed.

If fewer than 80% of an arm's rows count after re-runs, there is no verdict.

## What would mean we are NOT better

Decided before the run:

- **No benefit:** on the 60 L pairs, D's cut rate (replies) is not lower than C's by at
  least 15 percentage points with one-sided exact McNemar p < 0.05.
- **Too costly:** on F, D's median response gap exceeds C's by more than 0.5 s, or D
  leaves more than 10% of complete answers without a reply within 8 s where C replied.
- **Not tested:** the floor holder held a turn in fewer than 10 of D's L rows. Then D
  and C ran the same code path and the result says nothing about the layer.

Reported whatever the verdict:

- S rows, C against D. If they are equal, the sentence is: on natural 3-s blocks the
  floor holder adds nothing over Twilio's maximum settings.
- F rows, C and D against B: the extra wait a fluent caller pays for maximum patience
  compared with Twilio's default Smart Turn. This is the cost of the settings, with or
  without our layer.
- B against C on S and L6.

## Dry run

`bench_r2.py dry` needs no network and no audio files. A fake Relay turns scripted
caller timelines into `prompt` messages with a simple, documented end-of-turn model per
arm, feeds the shipped session through the same code the live server uses, writes a
synthetic two-channel recording and runs the same analysis. It proves the wiring: D
holds turns in the practice-call stage, the gates fire, the metrics come out. Its
numbers are **not** results; the model of Relay is an assumption.

`--mutate clip-in-menu` rebuilds v1 (no key presses, clip at 12 s). The analysis must
drop every row for gate 4 and refuse a verdict.

## Cost and time

Per call: one outbound leg ($0.0140/min), one inbound leg ($0.0085/min), Relay
($0.07/min), recording ($0.0025/min); Twilio US price page, 20 Dec 2026. Calls last
17 to 33 s. `bench_r2.py plan` prints the total both ways: billed per started minute
and billed per second.

Pilot first: 3 clips, all sets and arms (about 40 calls), to fix the *(pilot)*
thresholds and confirm which recording channel carries the clip.
