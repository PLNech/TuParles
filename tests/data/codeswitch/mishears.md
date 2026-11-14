# Mishear journal

Confirmed mishears from real dictation: what was (probably) said, what the
decoder produced, and the context that should disambiguate. This file is the
seed of the mishear pair set — the gate the lexical SOTA report (2026-11-02)
puts in front of every correction mechanism: *nothing ships past a structural
gate until the mishear pair set exists.*

Rules for an entry: real audio from real use (not TTS), the pair must be
real-word confusable (both sides legitimate — otherwise it's a lexicon fix,
see `lexicon.py`), and the context column names the signal a context gate
could vote on. Move an entry into the lexicon only when the fix is
unambiguous; entries here are candidates, not commitments.

| date | said (probable) | decoded | context |
|---|---|---|---|
| 2026-11-14 | "launch it" | "uncheck it" | sentence about starting the app; "uncheck" implausible without a settings referent |
| 2026-11-14 | ? (unknown — possibly "dictation close-up") | "Dictation Cloneship" | session opener; unresolved, source phrase not recovered |

Open question the journal should answer over time: how often does context
alone pick the right member of a pair (→ deterministic context gates), vs how
often only acoustic confidence would (→ those pairs are out of reach for the
post-decode layer by construction).
