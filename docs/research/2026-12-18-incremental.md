# Incremental dictation on Apple Silicon

18 December 2026 · MLX Whisper large-v3-turbo · Apple M5 Max on AC

**Keep this experimental.** The decoder can finish most of a long take while
the user speaks. The 500 ms target ends when the destination shows the paste.
These measurements do not establish that result. Turn on *Décodage incrémental
sur Mac (expérimental)* in *Réglages › Décodage* to try it on the next take.

## Adaptive pause detection

The [adaptive rerun](data/2026-12-18-incremental-adaptive.json) matched all
12 original PCM hashes and the model. No case had higher WER than the
previous incremental run. The 137.7 second alternating example retained
1.47% WER with 189 ms of final decoding. Across all cases the median final
decode was 306 ms, versus 688 ms for a full pass. These fixtures mainly
exercise clean speech. They cannot establish accuracy in room noise.

For a live measurement, run `swift scripts/bench_mac_paste.swift` and dictate
into the editor. Its verdict uses the first AppKit draw after a matched paste.
The benchmark JSON's stop and delivery overheads are assumptions.

## Paired recognition results with the original fixed threshold

The strict comparison passed all 12 cases. Four short cases used whole-take
decoding on both sides. Incremental decoding ran on all eight longer cases.
No clip had higher word error rate (WER), lost a required phrase or introduced
a forbidden phrase. The candidate recovered 34 required phrases. The median
finalization time across all 12 cases fell from 667 ms to 291 ms.

| Speech | Length | Full final | Incremental final | Full WER | Incremental WER |
|---|---:|---:|---:|---:|---:|
| English | 42.7 s | 609 ms | 202 ms | 0% | 0% |
| French | 33.2 s | 666 ms | 283 ms | 4.4% | 4.4% |
| English then French | 41.8 s | 669 ms | 395 ms | 56.3% | 4.2% |
| French then English | 50.6 s | 1,022 ms | 200 ms | 121.8% | 3.2% |
| Alternating every sentence | 137.7 s | 1,900 ms | 185 ms | 50.6% | 1.5% |
| French technical monologue | 78.3 s | 1,521 ms | 228 ms | 16.1% | 14.6% |
| English with rapid switches at the end | 49.3 s | 4,148 ms | 195 ms | 0% | 0% |
| French with rapid switches at the end | 41.0 s | 722 ms | 337 ms | 3.6% | 3.6% |

On the 137.7 second clip, the final call reused 134.0 seconds of recognized
audio. Preview and prefix work consumed 56.4 seconds of compute during the
virtual recording. The baseline missed every English anchor on this clip.
The size of the gain reflects that failure and should not be extrapolated
to everyday use. With the previous 120 ms recorder and 300 ms paste assumptions,
the estimate on this clip is **605 ms**. Across all clips it is **711 ms**.

[Per-case timings, scores and audio hashes](data/2026-12-18-incremental-mlx.json)
are from one warm run per case with mlx-whisper 0.4.3. The baseline uses the
optimized whole-take decoder described in the [latency review](2026-12-18-dictation-latency.md).
Both paths see the same 16 kHz PCM and local vocabulary. The benchmark replays
the baseline's language tracker over rolling 20 second windows, without paying
for unused preview text. The candidate runs actual previews and final-quality
prefix decodes. Their recording-time compute columns therefore cover different
work. Finalization times start immediately before the final engine call.
An update runs at each virtual second with at least one second of audio held
back for stop. The paired run excludes live lock contention, trim, formatting,
clipboard, hotkeys and delivery. It is not a battery or throughput comparison.

Piper generated the speech. The alternating take uses different voices for
French and English. Real switches by a single speaker can be harder, especially
with no pause, a changing microphone level or background noise. These cases
guided development and serve as regression tests. They cannot establish
non-inferiority on independent human speech. WER includes insertions, so it
can exceed 100%. Required and forbidden phrases are scored after production
postprocessing. A passing comparison can still have errors in both paths.

## What happens if stop interrupts a preview?

In a separate [12-stop diagnostic](data/2026-12-18-incremental-stops.json),
we replayed the same alternating audio and stopped after 10, 13, 16, 19, 22,
25, 28, 31, 34, 37, 39 and 40 spoken phrases. For each stop, a copy of the
decoder state ran the last preview with a wall-clock deadline at the actual
fractional second of the phrase end. We measured how long it continued past
the deadline, then ran production RMS trim, finalization and postprocessing.
The optional Silero path was unavailable. This diagnostic preceded the added
late-switch disagreement check and used a fixed one-second preview cadence.

- The longest outstanding update ran 172 ms past stop. RMS trim took 1–3.4 ms.
- Assuming the historical 120 ms recorder shutdown overlaps the remaining
  update, the estimate before delivery was 307 ms median and 441 ms maximum.
  It is computed as `max(0.120 + trim, remaining update) + final + formatting`.
- At the median this leaves 193 ms for the rest of the 500 ms budget. At the
  slowest stop it leaves 59 ms. A 300 ms delivery, typical of the previous
  System Events path, would miss both budgets. The new Quartz path requires
  event-posting access and an identifiable frontmost destination. It still
  needs live testing with target applications. There is no paste acknowledgment.

The diagnostic omits GUI dispatch, queues behind other takes, process scheduling,
quiet retries, carryover and command confirmation. The daemon's
`stop_to_delivery` counter includes the work from the GUI stop toggle until
the delivery attempt returns. Compare that counter with visible insertion in
a controlled text field before enabling incremental decoding by default.

## Why these boundaries

- A rolling 40 second snapshot carries its absolute sample offset. The capture
  callback copies audio and counts samples. All model work runs on the preview
  worker or final worker under the existing engine lock.
- The original measurements used a fixed 200 ms pause at 30 dB below speech.
  The current detector estimates noise and speech from the 5th and 90th
  percentiles of 10 ms frame power in the pending audio. It places the quiet
  threshold 8 dB above noise, bounded between 30 and 14 dB below speech.
  When noise raises the threshold, require 180 ms of continuous quiet and
  at least 50 ms of stronger audio in each adjacent 250 ms window. Otherwise
  retain the original 200 ms gap and 50 ms of above-threshold audio on
  each side. This changes only the opt-in incremental path.
- Prefer a pause after 16 seconds. An early eight-second
  target sacrificed too much context in exploratory tests. A strongly detected
  language change can close a group earlier. Continuous speech can force
  a full decode.
- Decode closed intervals independently with word timings. The text shown
  in an ordinary preview is never promoted to the final. Under rapid switching,
  isolated phrases sometimes turned common words into names. A bounded second
  listen with up to four previous same-language audio fragments can accept one
  small spelling change with matching words on both sides and aligned times.
  The first trial lost three French anchors, including *capitaine du port*.
- A separate test appended fast switches to a long monologue. The last French
  words caused earlier English to be translated. When a recent language vote
  conflicts with an earlier strong reading, split a long group at a central
  pause with at least four seconds on each side. A remaining disagreement
  on the final tail triggers whole-take decoding.
- At stop, reuse a raw language vote only at 95% confidence or higher,
  for an identical observed prefix covering at least half the tail, up to two
  seconds of new audio, and no new detected pause near the end. The final
  text still gets a fresh word-timed decode. A switch within those last two
  seconds can be missed.
- Verify committed PCM against the final capture with a rolling SHA-256 digest.
  Missing samples, uncertain trim offsets, policy changes, context from a
  previous take and several other failure cases revert to whole-take decoding.
  A candidate edit command always requires whole-take confirmation.
  A full fallback can take seconds.

## Reproduce

With local voices, cached weights, Piper and ffmpeg installed, run on AC power.

```sh
poetry run python scripts/bench_incremental.py --stress --strict-quality --json-out /tmp/tuparles-incremental.json
```

Keep the fixture cache for comparisons. Regenerated Piper audio can differ.
Match PCM hashes, model, glossary and power state before comparing times.
The strict command fails for any clip with increased WER, lost required
phrases or newly detected forbidden phrases. It also checks incremental WER
against the [fixed-threshold run](data/2026-12-18-incremental-mlx.json)
when the model, case ID and PCM hash all match. Check the historical match
count before interpreting a pass. An earlier adaptive candidate raised WER
on the alternating sample from 1.47% to 3.82% and still beat the full pass.
That failure motivated the separate clean-audio rule and historical check.

CI and the tag workflow exercise
the portable decoder and scoring logic without model weights. The acoustic
benchmark remains a local Apple Silicon check. See [Contributing](../../CONTRIBUTING.md).
