# The 2027-01-01 take: a quiet English dictation translated itself into French

**Symptom.** A 46.5-second dictation on the Mac (history row 565, take #113,
journal `lang=fr`, `committed_s=35.62`) was spoken entirely in English. The
delivered text starts in English ("A webview that allows me to see..."), then
from "Je pense à certains festivals..." to the end is fluent French, a
sentence-by-sentence translation of what the speaker actually said ("Can you do
a bit of research..." landed as "Peux-tu faire un peu de recherche..."). The
speaker's voice drops about 8 dB in the second half (-33 dBFS RMS in the first
20 s, -41 dBFS after 30 s).

## What the audio really was

`takes/565.wav` decoded with the same MLX model, forced to each language:

- forced `en`, 16-35 s: "I think it would be better for me to plan them in
  advance. I'm thinking about some specific festivals or other events in the
  calendar..."
- forced `fr`, 16-35 s: "Je pense que c'est mieux pour moi de les planer en
  avance, je pense à des festivals ou des événements dans le calendrier..."

Every window is genuine English. The French is Whisper translating English
speech conditioned on the wrong language token, the failure class this repo has
documented since 2026-07-15: on translated-subtitles training data, a wrong
conditioning token yields a fluent translation, not visibly garbled phonetics.

## The chain, replayed from the recorded WAV

A simulation of `IncrementalTake` on `565.wav` with the real MLX model
reproduced the failure:

1. **The sticky tracker switches on borderline readings.** Early previews
   locked `en` (0.68-0.87). During the quiet middle, two consecutive preview
   detections read `fr` at 0.727 and 0.775. Above the 0.6 lock floor, so the
   tracker switched to `fr`; from then on every preview and every committed
   piece was conditioned on `fr` and translated the English.
2. **Short windows read the same tail correctly.** After the next commit the
   pending tail previewed `en` at 0.960 and 0.973, two consecutive readings
   well above the bar, so the tracker (and the live bubble) went back to
   English. The user saw English at the end of the preview.
3. **The final tail vote overrode the tracker anyway.** `finish()` decodes the
   uncommitted 8.4 s tail. Its whole-buffer detection read `fr` at 0.658, which
   is above `PARTIAL_LANG_CONFIDENCE = 0.6`, so `_language(final=True)` let it
   win over the tracker's `en` and produced the French translation. The
   preview-cache shortcut did not apply because the cached `_preview` requires
   0.95, and the vote was 0.658.

The same detector on the same audio reads the other way depending on the
buffer: 6 s sliding windows give `fr` 0.63-0.83 across 16-21 s, single
whole-tail windows give `fr` 0.589-0.658, while 3-4 s tail windows give `en`
0.96. The 0.6-0.8 zone is simply unreliable on this speaker's quiet English.

## Signal processing is a contributing factor, not the root cause

Measured with `detect_language` on the same buffers, before and after each
conditioning stage:

| buffer | raw | normalize | far_field | leveler | full `prepare_pcm` |
|---|---|---|---|---|---|
| 0-22 s | en 0.736 | en 0.745 | en 0.736 | fr 0.607 | fr 0.607 |
| 16-35 s | fr 0.751 | fr 0.737 | fr 0.765 | fr 0.681 | fr 0.647 |
| tail 35.6-46.5 s | fr 0.753 | fr 0.693 | fr 0.778 | fr 0.527 | fr 0.589 |
| whole take (30 s windows) | fr 0.508 / 0.675 | | | | fr 0.674 / 0.697 |

The speech leveler (default on) flips the loud first 22 s from a correct `en`
0.736 to `fr` 0.607, because the compressor changes the spectrum that language
detection reads. On the quiet tail it moves the other way and softens the wrong
read (`fr` 0.753 to 0.527). The conditioning stage was tuned for decode
recall; it is not neutral for language ID. This note does not retune it, since
the effect is mixed across buffers; it records the interaction as a future
lever (detect on un-leveled audio, decode on leveled audio).

## The fix: a switch bar above the lock floor

`PARTIAL_LANG_SWITCH_CONFIDENCE = 0.85` now gates every decision that would
CHANGE an established language:

- `StickyLanguage.update`: the first confident window still locks at 0.6;
  switching to another language needs two consecutive readings at 0.85 or
  above. Borderline contrary readings neither start nor advance the streak.
- `MlxEngine._language(final=True)`: a whole-buffer vote that contradicts the
  tracker must clear 0.85; agreeing votes and a tracker-less first pick keep
  the 0.6 floor. The forced lock and single-language selection are untouched.
- `MlxEngine._detect_vote`: the `mixed` flag (which opens the per-segment
  repair pass) counts a window as confident at 0.85, so borderline readings of
  a quiet monolingual take do not mark it mixed.
- `MlxEngine._validate_and_correct_segments`: a segment must read 0.85 or above
  before it can be re-encoded into another language.

Replaying `565.wav` with the fix: the tracker stays `en` through the middle,
all committed pieces and the tail preview stay English, the tail final decodes
in English, and because the incremental group probe had also read `fr`, the
end-of-take consistency check falls back to a full-take decode, which comes
back `en` end to end. `used_incremental` goes false on this take and costs one
full decode; the text is right.

## The full-take path had a second hole, found by the synthetic harness

The synthetic eval (below) exposed an older, separate code-switch failure on
the non-incremental path. A mixed take shorter than 30 s has ONE vote window,
so `_take_mixed` is always false and `_validate_and_correct_segments` returns
early. The single dominant token then decides the whole take; when it picked
`fr` on an English/French/English clip, the English clauses were dropped or
rephrased away (0/4 English anchors on the full arm while the incremental arm
kept 6/6).

`MlxEngine.transcribe` now checks pause-delimited chunks at the switch bar
(`_language_runs`): only chunks at 0.85 or above can establish a language, a
take needs at least two confident languages to split, and unconfident chunks
inherit the nearest confident run. When a split exists, each run is decoded
in its own language and the word timings are shifted and stitched
(`_transcribe_runs`). The incremental path calls `transcribe_group` for
committed prefixes and the tail so live commits do not pay the chunk sweep;
its full fallback still uses the split path. On `565.wav` the chunk sweep
finds English above 0.85 twice (0.865) and French no higher than 0.789, so it
does not split: the tracker fix still decides and the result stays English.

## Multi-scale voting and the acoustic arbiter (2027-01-02)

Three evidence channels now vote instead of one hard threshold:

- **Multi-scale LID vote** on the full decode: 30 s, 10 s and 4 s windows
  (capped at 2, 4 and 5 windows; 11 encoder passes for a 46 s take). Each
  scale votes; if the scales disagree on a winner, the combined probability is
  halved, which always lands below the 0.6 conditioning floor. The decision
  then falls to the tracker or the acoustic arbiter instead of conditioning
  on one brittle reading. Incremental groups and 1 Hz previews keep the fast
  single-window vote, so the live latency budget is unchanged.
- **Acoustic arbiter** (`_decode_quality`, `_arbitrate_decode`): mean per-word
  probability of the decode, `exp(avg_logprob)` when word probabilities are
  absent. When an auto/multi-selected decode is below 0.80, even after a
  confident LID, the other selected language(s) are decoded and kept if they
  beat the current decode by 0.05 absolute and 1.05x relative. A wrong
  conditioning token translates with visibly lower confidence (565 whole:
  fr 0.765 vs en 0.90; quiet middle: 0.62 vs 0.93), while same-text decodes
  stay within ~0.03. The correction is adopted into the sticky tracker
  (`StickyLanguage.adopt`) so later previews and committed groups follow it;
  this is the background correction channel during capture. Results also
  carry `Transcription.confidence`.
- **Pause-chunk runs** (earlier section) remain the short-scale boundary
  detector for the full path.

Measured on the real take: a fresh whole-take transcribe with NO preview
tracker now returns English, confidence 0.90, instead of a French translation
(the arbiter corrected the 0.765 fr decode). The incremental replay stays
English end to end. The synthetic eval keeps 0 gated failures and 72/76
anchors on both arms. The accent trap is still diagnostic at 1/4: on the
4-clause clip the French decode scores 0.782 against 0.688 for English, so
the arbiter keeps fr (the acoustic channel is also fooled by the strongest
accent; it does not claim to fix that). Cost: the multi-scale vote adds up to
about a second of detection on a 46 s full decode; the arbiter spends one
extra decode only when quality is below 0.80, and the incremental group path
skips the multi-scale sweep.

## Synthetic verification

`scripts/eval_language_robustness.py` builds pause-delimited EN / FR /
code-switch / quiet-tail clips with the bundled Piper voices and scores
per-language anchor retention on both the full path (with the 1 Hz preview
tracker replayed first) and the incremental path. A segment with zero anchors
retained is a missing segment; gated cases fail on any missing segment.
Metrics live in `docs/research/data/2027-01-01-language-robustness.json`
(seven gated cases across both arms: 0 gated failures, 0 missing segments,
72/76 anchors retained; the four misses are ordinary mishears such as
"carte vert" in French). The French-voice-reading-English accent trap is
reported as diagnostic: it retains 1/4 anchors per arm because the detector
reads it `fr` at 0.99, the known limit below.

Run it locally on AC power: `poetry run python
scripts/eval_language_robustness.py --strict`. Portable checks in
`tests/test_language_robustness.py` pin the scoring, the self-test and the
sticky-switch property sweep; `tests/test_language_robustness_mlx.py` (marker
`mlx`, deselected by default) runs the real-model eval.

## Tests

- `tests/test_partials.py`: `test_borderline_other_language_cannot_switch`
  (0.775 twice stays en), plus the existing switch/streak tests moved to 0.9.
- `tests/test_engine_mlx.py`:
  `test_final_borderline_contrary_vote_defers_to_sticky` (fr 0.66 after an
  en 0.96 lock stays en); `test_quiet_monolingual_timeline_keeps_english`
  replays the full 0.679 / 0.727 / 0.775 / 0.865 / 0.658 timeline;
  `test_mixed_pause_chunks_decode_each_run_in_its_language` and the
  unconfident-chunk / forced-lock / group-skip tests pin the run splitter;
  `test_multiscale_vote_samples_three_scales` and
  `test_multiscale_vote_drops_confidence_when_scales_disagree` pin the
  multi-scale vote; `test_arbiter_picks_more_confident_decode_and_adopts` and
  `test_arbiter_stands_down_when_decode_is_confident` pin the acoustic
  arbiter.
- `tests/test_partials.py`: `test_adopt_corrects_the_lock` pins the tracker
  correction hook.
- `tests/test_language_robustness.py`: scoring, diagnostic gating, and a
  50-timeline property sweep that below-0.85 contrary readings never flip a
  locked language.

## What this does not fix

Language ID on quiet, accented speech remains unreliable in the 0.6-0.8 band.
The acoustic arbiter rescues cases where the wrong language decodes with
clearly lower confidence, but when both candidate languages look equally
confident (the French-accent trap scores 0.782 fr against 0.688 en on the
eval clip; a genuine quiet switch under 0.85 can also keep the old lock) the
system still has to choose, and it keeps the tracker or the LID winner. A
take where no previews ran and both candidate decodes fall below 0.80 now
gets a quality-based decision at stop, but a short take with a confidently
wrong LID and confident-looking decode can still pass. A code-switch inside
one pause-delimited chunk, with no pause or energy valley between languages,
cannot be split by the full path and falls back to one language. Corrections
happen during capture (committed groups, tracker adoption) and at final
assembly before delivery; text already delivered is never revised
retroactively. Synthetic TTS reads language at 0.9-0.99 and cannot reproduce
the real quiet voice's 0.65-0.8 borderline band, so the recorded replay and
the fake-detector timelines stay part of the regression story. A better LID
model (accent-robust language identification on short windows) is the next
external dependency worth evaluating if the accent trap matters.
