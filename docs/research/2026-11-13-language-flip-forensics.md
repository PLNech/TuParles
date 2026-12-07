# The 2026-11-13 language flip: forensics and fix design

**Symptom.** One real session, one 153.9-second take, the user dictating
English end to end. The final decode landed as coherent French — not a
mishearing, not a word-level slip: *wholesale translation*. The live partials
had already been flickering between languages during the take.

## Root-cause chain (all verified in `engine.py`)

1. **mlx-whisper conditions the whole buffer on one language.** Its transcribe
   loop detects a language once per buffer (the mel is `pad_or_trim`'d, so
   effectively the first ~30 s decide) and offers nothing like faster-whisper's
   per-segment `multilingual`. One wrong window → one wrong conditioning token
   → the whole take.
2. **And Whisper conditioned on language A while you speak language B
   TRANSLATES.** The model trained on translated subtitles; "transcribe in the
   token's language" is exactly its translation behaviour. This is not a
   mishear — it is the task being executed faithfully on the wrong premise.
3. **The MLX engine's detection never actually ran.** This is the finding that
   makes (1) bite instead of self-correct: mlx-whisper's package `__init__`
   re-exports the `transcribe` *function* over the submodule of the same name
   (`from .transcribe import transcribe`), so the engine's route to the loaded
   model — `mlx_whisper.transcribe.ModelHolder.model`, the only way to run a
   standalone `detect_language` — raised AttributeError, swallowed by the
   take-must-not-crash guard. `_language()` therefore always returned the
   tracker's state (or None), `language_prob` was None on every take (the
   `lang_prob` NULL column in history.db — the writer was innocent), and every
   take was silently left to mlx-whisper's own unrestricted first-30 s
   detection: the whole-translation lottery, once per take.
4. **The partials' sticky tracker decided for the final.** The final decode
   inherited the tracker state the noisy partial windows had fed — two
   confident mis-detections during a noisy preview locked the take's language
   before the final decode ran.
5. **No post-decode guard on MLX.** The CUDA `GpuEngine` validates each
   segment's language after decoding and re-encodes flipped segments with the
   dominant language forced; `MlxEngine` had no equivalent.
6. **The carryover snowballed across takes.** The previous take's tail rode
   into the next take's `initial_prompt` with no language check, so a French
   mistranslation biased the next English take's onset.

## The fix — structural, in layers

- **Detect honestly** (`engine.py`): the transcribe *module* is resolved via
  `importlib.import_module("mlx_whisper.transcribe")`, which goes through
  `sys.modules` and cannot be shadowed by the function re-export. Detection,
  the sticky tracker and `language_prob` all come alive again.
- **The final owns its language.** A fresh whole-buffer detection restricted to
  the user's selection conditions the final decode whenever it is confident
  (the shared `PARTIAL_LANG_CONFIDENCE` floor — no parallel threshold system);
  an unconfident read defers to the tracker, stickier than one doubtful window.
  The partials' tracker still guards the preview exactly as before.
- **Per-segment flip validation on MLX**, mirroring the CUDA guard adapted to
  dict-based segments: each segment's chunk is re-detected; one confidently
  decoded outside the user's selection and ≠ the take's dominant language is
  re-encoded with the dominant forced (try/except keeps the original — a
  correction never costs the take). Skipped when configuration *forces* the
  language: the conditioning token is the thing that flips, and re-encoding
  with the same forced language reproduces the same text. The fr↔en wholesale
  case is *not* caught here — with both languages selected, a legitimate
  mid-take code-switch is indistinguishable from a flip without judging
  meaning — it is caught upstream by the final's own confident detection
  conditioning the decode correctly in the first place. **Update 2026-12-07:**
  that upstream detection was only the take's first 30 s, and a real 160 s
  French take read `en` at 0.98 there; see
  `2026-12-07-long-take-language-vote.md` for the multi-window vote and the
  within-selection segment correction that now cover it.
- **Language-gated carryover** (`carryover_context`): the tail only rides into
  a take whose pre-decode language matches the carried text's. The take's side
  is whatever is knowable before decoding — the lock, a single selected
  language, else the partials' sticky pick for *this* take (exposed as
  `engine.partial_language`, never building a lazy engine to answer). Anything
  unknowable drops the hint: a lost context hint costs an onset fumble
  ("on vient" → "rien"), a poisoned one costs a whole take. Cost: on CPU setups
  with live partials disabled the hint never fires — bias-only by design.
- **`language_lock` setting** (`""` auto | `"fr"` | `"en"` | …): when set and
  inside the user's selected languages, it forces the decode language for
  final AND partials on every engine with a language surface (CUDA, MLX,
  whisper.cpp, the CPU partials model). Detection is bypassed entirely — a
  structural interlock, not a confidence score, per the house principle that
  safety is structural. qwen's binary takes no language argument, so the lock
  cannot reach that deepest rung's final decode (its partials honour it); the
  documented ceiling of that rung.

## What would have caught it earlier

`lang_prob` NULL on every row was the tell, visible in one SQL query — the
column existed for exactly this kind of forensics and nobody had looked since
the MLX rung shipped. The code-switch eval (`tests/test_codeswitch_eval.py`)
exercises the GPU path; the MLX rung's language surface had no equivalent
assertion. The new engine tests pin the fake `mlx_whisper.transcribe` *module*
(the shadowing trap itself), the final's own vote, and the flip re-encode.
