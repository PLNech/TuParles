"""Load the curated tech lexicon bias list (config as code).

The file `tech_lexicon.txt` is a RENDERED ARTIFACT, never edited by hand: the
seed source `data/lexicon/tech_lexicon.json` is the truth, and
`scripts/reseed_lexicon.py` is the only thing that writes this file. One
canonical term per line, priority order — the head is what the prompt builder
consumes first, the tail is what a tight prompt budget trims.

This is the BIAS lane (Whisper initial_prompt context, advisory only). The
post-decode rewriting lane lives in `lexicon.py` / `postprocess-data.json`;
the two must never be confused — here a term can only nudge decoding, never
silently rewrite a landed transcript.
"""

from __future__ import annotations

from importlib import resources

DATA_FILE = "tech_lexicon.txt"


def load() -> list[str]:
    """The curated terms, comments and blanks stripped, priority order kept.

    Fails soft to [] (no curated bias, the pre-lexicon behaviour) — a missing,
    broken or non-UTF-8 artifact must degrade dictation, never take it down
    (TERMS loads at import, so a raised error here would kill the engine).
    Validity is the reseed script's job; this reader only refuses to crash on
    it.
    """
    try:
        resource = resources.files("tuparles.data").joinpath(DATA_FILE)
        raw = resource.read_text(encoding="utf-8")
    except (OSError, ValueError):  # UnicodeDecodeError is a ValueError
        return []
    return [
        line.strip()
        for line in raw.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


TERMS = load()
