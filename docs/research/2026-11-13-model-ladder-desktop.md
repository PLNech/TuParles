# The desktop model ladder — porting the Android catalog (2026-11-13)

The Réglages « Modèle » page is a port of the Android download picker
(`android/.../model/ModelCatalog.kt` + `ModelStore.kt`): same shape, same
invariants. What transferred verbatim and what deliberately didn't — so the
next ladder edit (the bench lane's) knows which seams are load-bearing.

## What transferred

- **Pure-data catalog.** `model_catalog.py` holds no I/O and no Qt; a bench
  that revises the lineup edits `MODELS` alone, and
  `tests/test_model_catalog.py` asserts the shape rules (unique ids, exactly
  one recommended, digest format, sane sizes, remote names resolving).
- **Verify before activate.** `model_store.py` streams to `<name>.part`
  inside the models dir, then size-checks, sha256s, and only then renames —
  the same-filesystem atomic move. A failed verify deletes the bytes. A model
  counts as installed only at the EXACT catalog size.
- **The ggml digests are the Android ones.** Same mirror, same files — and a
  real download of `ggml-tiny-q5_1.bin` confirmed the mirrored digest matches,
  so the two catalogs cross-validate.

## What deliberately didn't

- **No xRT hints.** Android's numbers are Fairphone-6-measured; printing them
  on a Mac or a Pi would be honest-looking fiction. The desktop bench (if the
  lane runs one) can add a `xrt` field — the catalog is data.
- **A "relance" line, not "prise suivante".** The decode page promises
  next-take effects because `ResilientEngine` re-reads its preferences per
  take. The model is different: `load_engine()` runs once at daemon boot, so
  a switched model only loads on relaunch. The page says that, because a UI
  line that lies is worse than one missing.
- **No selection-without-download restriction.** Android must download before
  use; the desktop engine already resolves bare names (`base`, a HF repo id),
  so the page lets you select immediately and treats the verified local copy
  as the upgrade path. `ModelStore.selection_value()` states the rule: local
  absolute path when installed, remote name otherwise.
- **Conflict = refuse, not separate-path-write.** The store never overwrites
  a model file silently; it fails with `CONFLICT` and the page offers an
  explicit replace that still deletes the old file only after the new bytes
  verified. Writing the new model to a sibling path would create bytes the
  engine never reads — worse than refusing.

## Wiring

`mlx_model` and `whispercpp_model` are the same settings the engine already
read; nothing in `engine.py` moved. A downloaded MLX rung lands in
`models/<id>/` (`config.json` + weights — the layout mlx-whisper's
`load_model` reads; both files carry hard-coded digests, the config's hashed
at authoring time since HF doesn't publish LFS oids for non-LFS blobs). A
downloaded ggml rung sits flat, Android-style. The UI runs the download on a
worker thread and polls a plain dataclass from a timer — the worker never
touches a widget.
