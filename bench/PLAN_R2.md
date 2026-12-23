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

**Changed on 23 December, after the pilot and before the main run.** Arm D is the line as it now ships.
Besides holding unfinished turns it waits longer once a caller has blocked or repeated a sound, and it asks
Claude whether a sentence stops halfway; a yes gives those words 12 s from the last one. The other arms, the
gates and the verdict rule are as they were. The pilot's D rows were measured without this and are not pooled
with the main run.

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

## Amendments (20 Dec 2026, before any live call)

Made while writing the code and the dry run. No real call had been placed, so none of
these could have been chosen by looking at a result. Where an amendment and the text
above disagree, the amendment holds.

**Matrix: a secondary set L2, 450 calls.** The same 30 windows with the pause stretched
by 2 s (blocks of about 3.5 to 5 s), arms C and D, 60 calls. It covers the range between
the natural blocks and Relay's 5-s limit, where Twilio's end-of-turn model decides, not
the timeout. It is reported and is not part of the verdict: the main test stays the 60
pairs of L6 + L10. The pilot is 45 calls.

| set | arms | calls |
|---|---|---|
| S (30) | A B C D | 120 |
| L2 (30) | C D | 60 |
| L6 (30) | B C D | 90 |
| L10 (30) | C D | 60 |
| F (20) | A B C D | 80 |
| repeat: 10 of the L6 clips, twice more | C D | 40 |
| **total** | | **450** |

**Which windows.** A window is used only if its speech is loud enough to be found in a
recording (95th-percentile level) and the labelled block has a pause of at least 0.25 s
to stretch. 185 of the 207 labelled windows pass. The choice looks at the sound only,
never at a transcript or at what any arm does with the clip. All windows come from one
podcast and four episodes, so the 30 clips are few speakers and are not independent
people; the report says so.

**Clip format.** Clips are 16-bit PCM WAV, 8 kHz mono. Twilio's `<Play>` page lists
`audio/wav` and does not promise mu-law inside a WAV.

**Recording.** The call is recorded with `trim="do-not-trim"`. Twilio's default for a
recorded call is `trim-silence`; it would cut the silent end of exactly the calls where
the line never replied, and gate 1 would then drop rows by their outcome. For F rows
gate 1 also requires the recording to cover the 8-s reply window.

**Which channel is the caller.** Twilio's pages do not say which channel carries which
leg of a one-leg REST call whose TwiML plays a file. The analysis looks for the clip in
both channels of every row and settles the caller channel once for the run, by
majority; a row that finds the clip in the other channel is dropped (gate 2). A first
version demanded a margin between the two channels in every row. The dry run showed
that this margin depends on what the line says during the clip, so it dropped rows of
arm C more often than rows of arm D. A gate must not depend on the arm, so it was
removed.

If the recording of the calling leg turns out not to hold the played clip, the runner
can record the answering leg instead (`--record answering`: the recording starts when
Relay connects). The analysis is the same.

**Gate 2 thresholds** *(pilot)*: envelope match at least 0.85 overall and 0.6 in every
second that has speech (was 0.6 and 0.4). Evidence, no bench call involved: all 140
clips passed through mu-law and noise match 0.96+ overall and 0.89+ in the worst
second; in a real two-channel Twilio recording of a call where a browser played clips,
clips of 1.5 s and longer matched 0.88 to 1.0; a clip that is not in a channel matched
up to 0.80 there. Clips shorter than 1.3 s do not separate; every bench clip is 2.9 s
or longer.

**Gate 2, added:** sound in the caller channel outside the clip drops the row. Twilio
says it may play a processing sound while it fetches a file for the first time.

**Re-runs.** A call that does not count is dialled once more straight away, so the arms
of one clip stay next to each other; `--resume --redo-dropped` dials each still-dropped
row one more time. That is at most three calls a row; the last call is the row. The
decision to dial again uses the gates only. Five calls in a row that do not count stop
the run before it spends more.

**"Not tested" as a share.** The floor holder must hold a turn in at least one sixth of
D's L6 + L10 rows (10 of 60 on the full plan, as written above); a share lets the same
rule run on a part of the plan.

**A part of the plan gives no verdict.** A pilot, or any run with fewer calls than the
full plan, reports its tables under "no verdict (pilot)".

**Lost words, a fourth cause:** *in a partial prompt only*: Relay sent the word in a
partial prompt and never in a final one, so no turn that could be answered held it.

**`diagnose`** shows, for any two-channel recording and clip, where the clip is in each
channel and how well each second matches: the "did the audio reach Twilio" half. The
"was it transcribed" half needs the Relay log and is part of `analyse`.

**Cost.** With the built clips, calls last 18 to 28 s. 450 calls: $42.75 if a started
minute is billed whole, $15.78 if billed by the second, about 4.6 hours one after
another. Pilot: $4.28 or $1.57, about half an hour. The bench number is $1.15 a month.
