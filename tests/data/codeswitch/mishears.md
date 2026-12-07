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
| 2026-12-07 | "le spectre" (of ages) | "le spread" | "l'âge, le … va de 25 à 80 ans"; a statistical English word is implausible after "l'âge" |
| 2026-12-07 | "pour chaque question" | "pour les deux" | voice answers enumerated per interview question; no prior "two" referent |

Two more findings from the same French session that are not confusable-pair
material, recorded so they don't get lost:

- **Proper nouns are a glossary problem, not a mishear.** `nech.pl` came back
  as "NEC.PL" and `did.nech.pl` as "DIN.NEC.PL" / "dit d'autres n'est
  qu'ils". Add them to `~/.config/tuparles/vocab.txt` (the bias lane); there is
  no deterministic rewrite that could know the right spelling.
- **A degraded tail, not a substitution.** "avantages et inconvénients de la
  voix" decoded as "avantages un peu. Comme ils ont la voix." at the end of a
  take — the model lost the phrase rather than hearing another one.

Open question the journal should answer over time: how often does context
alone pick the right member of a pair (→ deterministic context gates), vs how
often only acoustic confidence would (→ those pairs are out of reach for the
post-decode layer by construction).
