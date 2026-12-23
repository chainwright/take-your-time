# Bench R v2: pilot with real stammered speech over a real phone call (21 December 2026)

45 rows planned, 42 counted. Every time is read from Twilio's two-channel recording. The full plan (`PLAN_R2.md`) is ten times larger and has not been run, so this checks the method and gives a first look. It does not settle the question.

**What was played.** Windows of real stammered speech from SEP-28k (Apple), with the labelled block as recorded, or with the pause inside it stretched by 2, 6 or 10 seconds. Fluent answers were played as a control.

**What answered.** A: Relay with no turn detection. B: Relay's smart turn at Twilio's defaults. C: the same at the most patient values Twilio documents. D: C plus this repo's floor holder, at commit 1d4fe8a.

## Did the line reply while the caller was still in the block?
| Block | A | B | C | D (ours) |
|---|---|---|---|---|
| as recorded | 2 of 2 | 0 of 3 | 0 of 3 | 1 of 2 |
| stretched by 2 s | | | 1 of 3 | 0 of 2 |
| stretched by 6 s | | 2 of 3 | 3 of 3 | 1 of 3 |
| stretched by 10 s | | | 3 of 3 | 1 of 3 |

The long blocks are three recordings, each stretched by 6 and by 10 seconds. Relay at its most patient replied inside the block in all six. Ours did it twice. Same clips in both: four times only C cut in, never only D. Three recordings are too few to settle it. Counting "I'm still here" as well as replies, ours made a sound inside four of the six.

On blocks as recorded, Relay's own smart turn did not cut in on any of its calls and ours did once.

## What the patience costs a fluent caller
Median wait for an answer, three calls each: A 0.9 s, B 1.1 s, C 4.0 s, D 3.0 s. No words were lost in any arm.

## Rows that do not count
Three of 45. In one the clip did not arrive whole in the recording. The other two were never dialled: the pilot's budget had run out (`PLAN_R2.md` lists the checks).
