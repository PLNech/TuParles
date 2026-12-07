# The 2026-12-07 take: one 30 s window translated two minutes

**Symptom.** A 160.1-second dictation on the Mac (history row 288, 2026-12-07
23:43) came back as fluent English: "Okay, so let's have a lot of elements. I
don't really want to create a user account, honestly…". The speaker had been
dictating in French. The tail of the same take — and the four takes that
followed — were normal French with ordinary mishears ("le spread" for "le
spectre"). The user's paste of 588 words was the English block plus those
French takes, and the seam ("blish a physical object, a book that we will give
to each of the participants") is where the translation ends.

## The row that names the culprit

```sql
select id, engine, lang, lang_prob, audio_s, words, partial
from dictations where id = 288;
```

```
288 | MlxEngine | en | 0.9826 | 160.10 | 588 |
Le projet, c'est qu'on va récupérer ça dans cette phase 1, … Le but, c'est au
contraire même de publier un objet physique, un livre qu'on va donner à chacun
des participants.
```

The `partial` column is the live preview from late in the take: correct French.
The final decode's language, `en`, came with a 0.9826 probability. Both are
true. The take was translated, not misheard.

## Root-cause chain

1. **mlx-whisper conditions the whole buffer on one language.** There is no
   faster-whisper `multilingual=True` equivalent on the MLX rung. The 2026-11-13
   fix made the final decode "own its language" — but its detection was one
   `pad_or_trim`'d mel, i.e. **the take's first 30 seconds**. On a 160 s take,
   that is 19% of the audio deciding 100% of the conditioning.
2. **The first window read `en` at 0.98.** Whether the opening really was
   English before the speaker switched, or a confident misread of French with
   English loanwords, the rest of the take was French — the stored partial
   proves it. One wrong conditioning token makes Whisper do what it was trained
   on translated subtitles to do: translate the remaining two minutes.
3. **The per-segment guard could not catch it.** `_validate_and_correct_segments`
   re-encodes only a segment whose confident language is **outside the user's
   selection** and differs from the dominant. With `languages = ["en", "fr"]`,
   every French segment was inside the selection, so French audio decoded as
   English text passed validation untouched. And the old guard re-encoded toward
   the *dominant* — which is precisely the conditioning that produced the
   translation. The 2026-11-13 note said the fr↔en wholesale case "is not caught
   here"; this take is that case, with data.

## The fix — two layers, one principle

**The take votes.** `MlxEngine._detect()` now samples evenly spaced 30 s windows
across the buffer (one window for a short take; at most six, aligned to the
take's end) and takes a confidence-weighted plurality. The reported probability
is the winner's mean per-window probability, so the shared
`PARTIAL_LANG_CONFIDENCE = 0.6` floor keeps its meaning: a split vote falls
below it and defers to the partials' sticky tracker, as before. A single wrong
first window can no longer outvote the rest of the take.

**Each segment is decoded in the language its audio is in.** The per-segment
guard now distinguishes two cases:

- confident language **inside the selection** and ≠ dominant → a genuine
  mid-take code-switch, or the flip that translated it. Re-encode the segment
  in **its own language**. Forcing the dominant here reproduces the translation.
  This only fires on a **mixed take** — one whose own confident windows
  disagreed. On a monolingual take the same reading is far more likely a flaky
  window, and re-encoding on it would translate good text.
- confident language **outside the selection** → likely a hallucination into a
  language the user does not speak. Re-encode toward the dominant (unchanged).

Corrected segments drop their word timings: the old words describe the old text,
and handing the doubt UI spans that no longer line up is worse than no spans.

### Measured cost

On this Mac, one detection window is ~117 ms warm (515 ms for the first call in
a process). Five windows on a 160 s take add roughly 0.6 s to a decode that took
8.7 s — about 7%. The per-segment detection pass already existed; only the
re-encodes of mismatching segments are new, and a monolingual take produces
none.

## Tests

`tests/test_engine_mlx.py` pins the regression directly:

- `test_long_take_vote_outvotes_a_wrong_first_window` — first window en 0.95,
  the next two fr 0.97/0.96 → the take decodes **fr**.
- `test_long_take_split_vote_defers_to_sticky` — no clear plurality → the
  tracker decides, and `language_prob` stays honestly `None`.
- `test_selected_language_segment_is_re_encoded_in_its_own_language` — a French
  segment in an English-conditioned take is re-decoded **fr**, not `en`.

## What this does not fix

A take that genuinely changes language mid-stream still gets **one** language
for the first full decode; the guard repairs segments after the fact. True
parity with the CUDA rung's `multilingual=True` means detecting language inside
the decode loop, per window. That is a larger change (boundary-safe chunking,
timestamp stitching) and is not attempted here. What changed today: the initial
conditioning is now the take's own majority, and the minority-language segments
are recovered rather than translated.
