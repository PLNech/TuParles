# The lexical layer: SOTA survey for the corpus store (2026-11-02)

Follow-up to `2026-11-01-oss-sota-report.md` and the corpus landing (`bf07c57`). The
store exists (`packages/tuparles-core/src/tuparles/corpus.py`: SQLCipher-encrypted
`vocabulary`/`postings`, TF-IDF via `features.py`'s
`TfidfTransformer(sublinear_tf=True, norm=None)`); this note grounds what goes ON
top: lemmatization feeding weights, phonetic "it sounded like" retrieval, edit-distance
fuzzy lookup, and better weighting than raw TF-IDF — all local, all laptop-scale,
mixed Fr/En.

Repo license is **MIT** (checked `LICENSE`; the GPL-3.0 framing floating in earlier
notes is stale). That matters for two candidates below (phonemizer/espeak-ng,
abydos) and it makes DoubleMetaphone's Artistic-2.0 unproblematic.
**Correction 2026-11-02, same day:** the owner relicensed the repo GPL-3.0
(sole author, commercial use now requires double-licensing). The phonemizer
open question therefore inverts: GPL-3.0 dependencies are compatible, and the
subprocess-vs-group decision reverts to a pure engineering call.

All package facts verified against PyPI JSON / GitHub API on 2026-11-02; repo seams
verified on disk. Where a number comes from an ad-hoc probe on this box rather than a
dataset, it says so.

## TL;DR — the rung ladder

Per axis: cheap rung (lean install pays ~nothing) → medium (behind the new
`lexicon` optional group) → heavy (eval harness only, never a daemon dep). Rationale
one line each; details in the per-axis sections.

| Axis | Cheap rung | Medium rung | Heavy rung |
|---|---|---|---|
| Lemmatization | Snowball fr stem (`PyStemmer`/`snowballstemmer`, ≤0.25 MB) as aggregation key only | `simplemma` 2.0.0 (19 MB wheel, ~50 MB RAM with `low_memory=True`, chained fr→en mode, 0.96 fr lemma acc) | spaCy `fr_core_news_sm/md` or Stanza — context-aware but monolingual + heavy; dev-env comparator only |
| Phonetic keys | Accent-fold + Jaro-Winkler (jellyfish — already in the lock via yake) | jellyfish Metaphone buckets; DoubleMetaphone 1.2 (Artistic-2.0) for dual keys; vendored Daitch-Mokotoff | espeak-ng IPA via `phonemizer` 3.4.0 + `espeakng-loader` (~10 MB bundled) — third-stage ranker only |
| Fuzzy lookup | `rapidfuzz` 3.14.6 (one C++ wheel, zero Python deps) — `process.extract` + structural gates | SQLite FTS5 `trigram` tokenizer for camelCase/substring candidates (stdlib, verified on this box) | `bm25s` — only if a scan ever approaches ~10^6 chunks |
| Weighting | Keep sublinear-TF peak; lemma-keyed aggregation in `features.py` (no new dep) | FTS5 built-in `bm25()` over an external-content table inside the encrypted store | `bm25s`/`tantivy` — scale insurance, not today's problem |

The one-sentence version: **rapidfuzz + jellyfish + simplemma behind a `lexicon`
group, fold/elision as stdlib functions in core, FTS5 as the in-store BM25, and
nothing ships past a structural gate until the mishear pair set exists.

## 1. Lemmatization

### Candidates

**simplemma** — <https://github.com/adbar/simplemma>
*What:* pure-Python dictionary lemmatizer, 54 languages with full fr+en data
bundled; chained multi-language mode (try fr, fall to en per token) built for
code-switch text; plus `langdetect()`/`in_target_language()` for cheap LID.
*Weight:* 18.95 MB wheel, zero deps, requires-python >=3.10. RAM per README:
~175 MB default, **~50 MB with `low_memory=True`**, ~30 MB/language with
`marisa-trie` (`pip install simplemma[marisa-trie]`).
*Maintenance:* 2.0.0 on PyPI 2026-08-12; repo pushed 2026-10-29; MIT; 219 stars.
README accuracy table (2026-08-04): French 0.96 on UD FR-Sequoia (250k forms).
*License:* MIT.
*Fit:* the default rung and the only lemmatizer that survives a mid-sentence
fr→en switch without language-ID plumbing. No POS — lemma is context-free
('visite' noun/verb resolved only by frequency); returns unknown jargon and code
tokens unchanged, which is exactly the conservative behaviour we want.

**Snowball French stemmer** (`PyStemmer` 3.1.0 C++, `snowballstemmer` 3.1.1 pure-Py)
*What:* the cheap rung — French suffix stripping ('-ances', '-ations', '-ements').
*Weight:* 0.25 MB (PyStemmer cp313 mac-arm64) / 0.1 MB pure wheel; both released
2026-05/06, BSD(-3)/MIT-BSD.
*Fit:* stem-as-merge-key for TF-IDF aggregation is legitimate — stemming is for
*collapsing* counts, never display. A French stemmer is not a lemmatizer:
'dictation'→'dictat', 'venez'→'ven', over-merges ('sent'/'sans', 'cours/court/cour').

**spaCy + fr_core_news_{sm,md,lg,trf}** — <https://github.com/explosion/spaCy>
*What:* POS-conditional contextual lemmatization + NER (a direct feed for the
proper-noun problem, no ASR bias). *Weight:* spaCy ~50 MB + model: sm 16.3 MB,
md 45.8 MB, lg 571.8 MB. *Maintenance:* spaCy 3.8.18 (2026-10-26) very active;
fr_core_news 3.8.0 models 2024-09-30 — frozen data, normal cadence.
*License:* MIT (library); fr models **LGPL-LR** (not CC BY-SA as once claimed);
en_core_web_md is MIT.
*Fit:* quality ceiling short of an LLM, but: (a) heavy for a daemon — lazy-load
behind the optional group at best; (b) **its French lemmatizer in sm/md is
lookup-table driven** (`spacy-lookups-data` 1.0.5, 98.5 MB all-language wheel,
last cut 2023) — the contextual edge over simplemma is genuinely unproven on our
text; (c) monolingual pipeline: English tokens inside a French sentence get
garbage POS → garbage lemmas unless routed first.

**Stanza (French)** — <https://github.com/stanfordnlp/stanza>
*What:* UD-quality neural pipeline (1.15.0, 2026-10-01, Apache-2.0, pushed
2026-11-01). *Weight:* torch + hundreds of MB of charlm/CamemBERT embeddings.
*Fit:* violates GPU-or-CPU economics for a lemma signal simplemma delivers at
0.96. Eval-harness curiosity, not a shipped default.

**Negative results:** LemmInflect (En-only, stale 2022, hard numpy dep) — out.
'`laseremmaux`' from the brief does not exist on PyPI (404) — garble of
LemmInflect + Lefff/lookups. `spacy-lefff` (last release 2022, pinned against old
spaCy APIs) — treat as unmaintained. Abydos — dormant (PyPI 0.5.0 2020-01-11, repo
last push 2022-11-10, GPLv3+, numpy).

### Realities

- **Placement (decided):** simplemma goes in a new desktop optional group
  `lexicon` (the `trim`-group pattern), NOT tuparles-core. The core's pyproject
  declares `python-stdnum` "the only non-stdlib runtime dep in the portable
  subtree" and `tests/test_core_boundary.py` enforces it; the Chaquopy/Android
  target makes a 19 MB data wheel strictly worse; and the lemmatization work lives
  in the desktop `nlp/` layer that already rents sklearn.
- **RAM, not wheel size, is the real cost.** Never import simplemma on the decode
  path: lazy module-level singleton, loaded at seed-build/scan time only,
  `low_memory=True` default (~50 MB), `[marisa-trie]` as user opt-in.
- **Code tokens must bypass.** camelCase/snake_case/digit tokens go around the
  lemmatizer — `vocab.py`'s `_TECHNICAL` regex is the gate.
- **Elision is ours to own.** simplemma's docs flag elided forms
  ('l'', 'd'', 'qu'') as tokenization-sensitive; split host and remainder
  (regex on both `'` and `'`), lemmatize separately, re-attempt joined.
- **French-vs-English asymmetry:** a French lemmatizer on an English token is
  worse than none. Per-token fallback (try fr, on lookup failure try en) beats
  per-sentence language ID for short takes — any LID error poisons every
  downstream lemma. Unverified on 1–3-word takes; see open questions.
- **Mishear-vs-typo:** lemmatization is orthogonal to both, but lemma keys must
  be computed on the *folded* form (see phonetic section) so 'Tests'/'tests'/
  'test' pool, while the display surface keeps its case via the existing
  `_surface_votes` pattern in `features.py`.

## 2. Phonetic matching ("it sounded like")

### Candidates

**jellyfish** — now hosted at <https://codeberg.org/jpt/jellyfish> (GitHub mirror)
*What:* Rust-backed string-matching: Jaro-Winkler, Damerau-Levenshtein, Jaro,
Match Rating + Soundex/Metaphone/NYSIIS codexes. **1.3.0 has NO
Daitch-Mokotoff** — verified by grepping the cp313 mac-arm64 wheel and the Rust
source tree; the earlier "DM landed in 1.x" claim was wrong and no correction of
it survives. *Weight:* ~0.32 MB (cp313 mac-arm64), zero Python deps, requires
>=3.11 (matches our floor exactly). *Maintenance:* 1.3.0 released 2026-10-16,
active. *License:* MIT. *Fit:* already in the lock — `yake` (root `nlp` group)
depends on it, so Jaro-Winkler/Metaphone cost zero added weight today. Its
Metaphone is the 1990 original, anglocentric: French silent endings and
'gn'/'ai' digraphs mis-encode. One signal, never the gate.

**DoubleMetaphone** — <https://github.com/dedupeio/doublemetaphone>
*What:* Philips' 2000 dual-key algorithm (primary + secondary for plausible
foreign pronunciations) — the standard phonetic bucket key in the
entity-resolution world. 1.2 (2025-05-11, cut by fgregg under dedupeio; the
'darkgreener' attribution seen earlier is wrong), repo pushed 2026-01-12.
*Weight:* all 89 wheels are compiled C++ (cp38–cp313, mac arm64/universal2,
manylinux) — there is no pure wheel; tiny, zero Python deps. *License:*
Artistic-2.0, FSF-listed GPL-compatible — fine under MIT, attribution kept.
*Fit:* explicit French rules (CH→X, final-E elision, 'EAU'); dual keys absorb
fr-en spelling drift. Ad-hoc 21-pair probe on this box: DM caught 13/21
mishears, JW>=0.9 caught 7/21, DL<=1 caught 6/21 — no single metric wins, the
stack wins. Use as prefilter, token length >=4 ('fais'→F matches far too much).

**Vendored Daitch-Mokotoff** (the European-tuned soundex jellyfish lacks)
Two clean sources to port from: Apache Commons Codec's `DaitchMokotoffSoundex.java`
(498 lines, Apache-2.0) or abydos `_daitch_mokotoff.py` (444 lines pure-Python,
GPL-3.0 — clean for a port with attribution, but GPL is unnecessary weight given
the Apache option). DM natively emits multiple codes per word — exactly the
"multiple keys per term, vote, never single-key" genealogy lesson. Port the rule
table as data + a compact encoder; no runtime dependency on either project.

**phonemizer + espeakng-loader** — <https://pypi.org/project/phonemizer/>
*What:* real IPA phonemes for fr AND en via espeak-ng — the phonetic ceiling,
matching in phoneme space instead of grapheme hacks. *Weight:* phonemizer 3.4.0
(2026-07-31, bootphon, pushed 2026-09-30 — the fork's dormancy excuse is gone;
bind upstream, `phonemizer-fork` 3.3.2 is stale) + espeakng-loader 0.2.4
(**MIT** loader by thewh1teagle, pushed 2025-11-01, wheels mac x86_64+arm64 /
linux x86_64+aarch64, ~10 MB each, espeak-ng library + data bundled — no system
install). *License:* phonemizer GPL-3.0; espeak-ng itself GPLv3. In an MIT
project: keep it optional-group-only, or shell out via subprocess to avoid
linkage questions — decide before the tier lands. *Fit:* only phonemize the
glossary + the suspect token, cache at ingest, never at query time. espeak's
IPA for proper nouns/jargon is itself a guess — the very tokens we want to fix
are where it is weakest; hence third-stage ranker, never sole matcher.

**Skipped:** abydos (dormant, above — but its `_phonem.py` is 119 lines and is
the reference for a small pure-Python French phonetizer if the bake-off shows we
need one); `pyphonetics` (2020, dead); `metaphone` (2016, dead);
`textdistance` (1–3 orders slower than rapidfuzz on shared algorithms; EDA-only
value); `doublemetaphone` alternative wrappers with unclear license lineage.

### Realities

- **Whisper mishears are acoustic, the stock algorithms are orthographic.**
  Soundex/Metaphone/DM encode English pronunciation habits; French silent letters
  inflate orthographic distance ('beaucoup'→'bocoup': DL=3, trivial acoustically)
  while epenthetic insertions break phonetic keys (flagship probe failure:
  'cassoulet'→'castolet', KSLT vs KSTLT — fails DM, passes JW 0.919 and DL<=2).
  So: orthographic JW catches insertions, DM buckets catch foreign-pronunciation
  variants, IPA distance catches silent-letter errors. Stage them, cheap first.
- **Accent-fold everything before any metric** (never the display surface):
  stdlib `unicodedata` NFKD → strip combining marks, then explicit map
  `œ→oe, æ→ae, ß→ss, ø→o, đ→d, ł→l, ð→d, þ→th`. Kills the 'Œuvre'/'uvre' DMX
  failure class uniformly. Regression-test as a literal fold table in a new
  `tests/test_phonetic.py`.
- **A 30-line French grapheme-fold beats Metaphone-on-French badly:** drop final
  silent consonants, 'eau/au/o'→o, 'ai/ei/é/er/ez'→e, 'gn'→ny, nasal class
  'in/ain/ein/un', 'ph'→f, 'c'→k/s by context. [inferred: rule set, not yet
  implemented or evaluated]
- **The conservative doctrine is load-bearing.** A free-running phonetic matcher
  auto-rewrites ordinary French: 'fais'→'fé', 'trois'→'troid', 'poutine'→'putin'
  all score phonetically identical. Structural interlocks (#41/#53 style, not
  confidence scores): candidate must be a glossary/Corpus term (count>=2),
  length >=4, exactly ONE candidate above threshold, and suggestion-only by
  default — auto-rewrite only for a pair already caught red-handed once (the
  rule `lexicon.py`'s docstring already states). When in doubt, it's text.
- **Code-switch hazard:** espeak-ng takes one language per call — phonemize
  token-wise with per-token language detection, or the mixed sentence garbles
  one half.
- **No single-key anything:** every term carries its key SET (DM emits several);
  match if any key hits, gate with a conservative cutoff.

## 3. Fuzzy lookup / edit distance

### Candidates

**rapidfuzz** — <https://github.com/maxbachmann/RapidFuzz>
*What:* THE edit-distance layer: `rapidfuzz.distance.{Levenshtein (weighted),
DamerauLevenshtein/OSA, Indel, Jaro, JaroWinkler, Hamming, LCSseq, Prefix}`,
`fuzz.{ratio, partial_ratio, token_sort_ratio, token_set_ratio, WRatio, QRatio}`,
and `process.{extractOne, extract, extract_iter, cdist}` with `score_cutoff`,
`processor`, `workers=-1`. *Weight:* zero Python deps; requires-python **>=3.11**;
the 3.14.6 matrix is cp311–cp315 C++ builds only (102 wheels, 8 mac-arm64,
16 manylinux incl. musllinux) — there is NO pure-python wheel in 3.14.6 and no
cp3.9 (earlier claims corrected). *Maintenance:* 3.14.6 released 2026-08-30,
pushed 2026-10-26, 4.2k stars, MIT. *License:* MIT.
*Fit:* near-perfect. Scale verified on this box (M-series, 3.14.6, 100 queries ×
100k vocab, workers=-1): JaroWinkler cutoff 0.85 = 50 ms total; OSA cutoff 0.75 =
16 ms — full-glossary rescans are background-tick cheap. 'kubernets' recovered
'Kubernetes' at 0.896. Drawbacks: per-op global weights only (no keyboard-layout
costs — irrelevant, our errors are acoustic, not typing); no phonetic codex at
all (pair with jellyfish/DM keys); `token_set_ratio` assumes whitespace
tokenization — run through an NFKD+casefold processor, keep the accented
canonical for replacement (`_match_case` pattern in `lexicon.py`).
Skip `python-Levenshtein`/`Levenshtein` 0.27.5 (shims over the sibling
`Levenshtein` package; the python- one is GPL-2.0+ anyway).

**SQLite FTS5 (stdlib `sqlite3`)** — <https://www.sqlite.org/fts5.html>
*What:* full-text index inside the corpus store, built-in `bm25()`, external
content tables. Verified live on this box (sqlite 3.51.0): FTS5 + bm25() +
trigram all work; **the default unicode61 tokenizer does not split camelCase**
(MATCH 'facet' misses 'getFacetValues') and the trigram tokenizer fixes it
(verified: the row comes back) plus gives substring/prefix search free.
*License:* public domain. *Fit:* the integration pick at our scale (corpus.db is
52 KB today; FTS5 wins by orders of magnitude below ~10^6 chunks). Caveats:
(1) FTS5 under SQLCipher needs `SQLITE_ENABLE_FTS5` — coleifer/sqlcipher3 master
defines it in setup.py (0.6.4) but a live `sqlite_compileoption_used('ENABLE_FTS5')`
probe on a real sqlcipher3 wheel connection is still owed before betting on it;
fall back to a hand-rolled inverted `(term, row_id, tf)` table (~40 lines) —
the CPU-path house style. Note sqlcipher3-binary has no macOS-arm64 wheel at all
(the pyproject already markers it linux-only; darwin uses sqlcipher3 >=0.6.0).
(2) trigram indexes ~3x bigger than unicode61 — fine for glossaries; per-take
text can stay unicode61.

**bm25s / rank-bm25 / tantivy** — <https://github.com/xhluca/bm25s>
bm25s 0.3.16 (2026-10-28, MIT, repo pushed 2026-11-02, arXiv:2407.03618): eager
scipy-sparse BM25, very fast — but numpy is a required dep and scipy rides in the
indexing extras; correct tool only if a feature crosses ~10^6 chunks. rank-bm25
0.2.2 (2022) — **numpy is a hard dependency** (requires_dist verified), no
release since 2022; listed to close the axis honestly, not to adopt: hand-rolled
BM25 is ~15 lines and we already hold the doc-term Counters. tantivy 0.27.0 —
scale insurance, skip.

### Realities

- **Mishear vs typo are different error models.** Whisper errors are phoneme
  substitutions and juncture/segmentation errors ('Rollbar'→'rolbar',
  'getFacetValues'→'get facet values'), not keyboard slips. OSA/Damerau
  (transposition-tolerant) is the right base scorer; phonetic-key blocking is
  the highest-value prefilter (O(1) dict hit), then rapidfuzz scores the
  shortlist. Jaro-Winkler is prefix-weighted — good where Whisper keeps the
  onset and drifts at the coda — but blind to whole-prefix errors; second
  signal, not the gate.
- **Length discipline:** distance-1 on tokens <=4 chars is noise ('é' vs 'et',
  'la'/'las', 'car'/'cart'). Require len>=4 (phonetic suggestions), len>=5–6 +
  relative-distance for pure fuzzy, and the `whisper_risk` gate on top —
  structural guards, the #41/#53 philosophy applied to fuzzy matching.
- **Identifier-split shape:** for `is_camel`/`is_snake` surfaces, generate the
  token split, fold, and match against the take's token sequence via
  `partial_ratio` on joined folded text — as its own tested matcher, never
  perturbing global thresholds. TermStats already carries the flags.
- **N-best is dead as an idea (for now):** faster-whisper `transcribe()` exposes
  `initial_prompt` and `hotwords` but no beam-alternatives return, and
  `Transcription` (core/transcription.py) has no n-best field. Substitute with
  zero decode changes: gate fuzzy retrieval on per-word `Word.probability`
  (already plumbed via `word_timestamps=True` on the GPU path); qwen/whisper.cpp
  paths degrade to no gate (house GPU-or-CPU style).
- **No mishear journal exists.** history.py's `dictations` table keeps final
  text + a redacted `partial` preview only — the (canonical, misheard) pair
  dataset must be built (see architecture) before any threshold or codec
  bake-off is calibrated. The 13/21, 7/21, 6/21 probe numbers stay provisional.

## 4. Weighting beyond raw TF-IDF

### Candidates

**Keep + upgrade the existing TF-IDF (zero new deps).**
`features.py` already runs `TfidfTransformer(sublinear_tf=True, norm=None)` —
the `norm=None` peak-TF choice is sound for "which terms characterise this
corpus". The upgrades that cost nothing: (1) aggregate counts at lemma level
(simplemma) so 'données/donnée' and 'tests/test' pool before DF is counted;
(2) add BM25's saturation (`k1`≈1.2–1.5, **lower `b`≈0.3–0.5** than the default —
takes vary wildly in length and a long take must not dilute matches) as a small
hand-rolled pass in `compute_metafeatures()`.

**FTS5 built-in `bm25()`** — the in-store query-time ranker, inside the
encrypted DB via an external-content table. No new dep, stays transactional with
the main rows. Note the division of labour: TF-IDF answers "which terms
characterise the corpus" (weighting); BM25 answers "which lexicon entries match
this utterance" (query-time ranking). They compose; keep both.

**rank-bm25 / bm25s** — see section 3; adopt neither today.

**Usage/recency boost (personalization, formula provisional):**
`weight = corpus_weight * (1 + alpha * log1p(uses)) * 0.5^(age_days/half_life)`,
half-life ~14–30 d, alpha small, hard cap 2–3x. Needs a `term_usage` table in
history.db first (schema, then weeks of real takes before calibrating — the
2026-06-25 over-seeding ablation is the cautionary precedent: more prompt
characters made decode *worse*).

### Realities

- **Stems never surface.** Aggregation key yes; display, `initial_prompt`, and
  rewrite no. 'initial_prompt' wants the actual surface — the lemma never
  reaches the prompt; the winning surface comes from extending
  `_surface_votes.most_common(1)` up to the lemma key (tie-breaks: identifier
  surface > accented surface > most recent).
- **Prompt budget is a hard ceiling:** `seed_prompt.py` `_PROMPT_CHAR_BUDGET=400`.
  Every new weight signal enters as a *reordering* of the seed list through
  `fuse.py`'s RRF (which takes N ranked lists as-is — add lemma-merged BM25 and
  phonetic-ambiguity as ranked signals), never as more characters. Also:
  faster-whisper's `hotwords` parameter is verified present, unused in the repo
  (grep: zero hits), never ablated — add a HOTWORDS regime to
  `scripts/measure_seed_ablation.py` before any new signal ships into the seed.
- **`whisper_risk` has no acoustic axis today — that is the real gap the
  phonetic stack fills.** A term whose phonetic key bucket collides with many
  common fr/en words is a genuine mishear magnet; one with a unique skeleton is
  not. Read the collision density from TermStats' phonetic keys.
- **Stopwords: never union fr+en** — 'son', 'est', 'main' are content words in
  one language and stopwords in the other. Tag terms by language from sentence
  context; for two languages, simplemma dictionary voting + structural cues
  (accents, clitics, `_TECHNICAL`) is zero-dep and auditable. `lingua` v2
  requires >=3.12 (verified) vs repo floor 3.11 — out; `py3langid` 0.4.0
  (BSD-3, 2026-09-02) is the fallback if sentence-LID is ever measured as
  necessary and cheap.
- **Derived tables stay inside the encrypted store.** IDF values, phonetic
  buckets, usage boosts are as sensitive as the corpus — compute at load time
  from the encrypted DB, persist nothing derived outside it.
- **MWEs are greenfield.** `candidates()` is unigram-only. An n-gram pass gated
  on `count>=2 AND pmi>0 AND phrase_tfidf > max(part_tfidf)` (hand-rolled PMI
  over `postings`, ~15 lines of SQL; yake already in the root `nlp` group for
  salience) is the conservative gate — but it must be built and eval'd before
  any MWE enters the lexicon.

## 5. Proposed architecture

Layering rule (explicit): **only stdlib-pure transforms may enter
tuparles-core** (its boundary test pins one runtime dep); everything with a
wheel dep lives in the desktop, heavy things behind a new `lexicon` optional
group following the `trim`/`cuda` pattern (lazy import, typed degrade error
naming `poetry install --with lexicon`).

### Component ownership

```
tuparles-core (stdlib only)
  new _fold()                 — NFKD accent-fold + ligature map (all keys, not display)
  new elision split/join      — l'|d'|qu'|… hosts; tests/test_elision.py
  lexicon.py                  — UNTOUCHED as auto-rewrite layer (exact regex only);
                                fuzzy/phonetic stays on the suggestion side
  corpus.py                   — SCHEMA_VERSION bump: vocabulary gains
                                lemma_key TEXT, phon_key TEXT (PRAGMA-guarded ALTER,
                                one-time in-place re-derivation inside _init_schema;
                                postings untouched). External-content FTS5 table if
                                the sqlcipher3 ENABLE_FTS5 probe passes; else a
                                hand-rolled inverted (term, row_id, tf) table.
  history.py                  — new tables via the proven ALTER idiom:
                                mishear_pairs(heard, intended, ts, engine, source,
                                share_ok)  ← PII-tier: pairs ARE speech
                                term_usage(term, count, last_ts)

desktop nlp/ (sklearn already rented here)
  features.py                 — TermStats gains lemma_keys: set[str], phon_keys,
                                and fold-first aggregation; _surface_votes extended
                                to lemma keys; compute_metafeatures() gains the
                                BM25 (k1,b) pass beside the sublinear-TF peak
  signals.py                  — two new ranked views: rank_bm25, rank_phonetic
                                (phonetic-neighbourhood density = confusability)
  fuse.py                     — ZERO changes; RRF takes the new ranked lists
  engines/dictseed.py         — whisper_risk() gains the acoustic-ambiguity term
  new engines/phonetic.py     — "sounded like" suggestion engine for the #54
                                review UI and the hotwords/initial_prompt path (#68)
```

### The pipeline, end to end

1. **Ingest/scan** (`features.py`): fold → elision-split → bypass `_TECHNICAL`
   tokens → simplemma lemma keys → phonetic key SET (folded JW baseline;
   Metaphone/DM/DMX buckets per the bake-off) → surface votes. Nothing here runs
   on the decode path.
2. **Store** (`corpus.py`): `vocabulary.lemma_key`/`phon_key` columns + FTS5
   (or fallback inverted table) built from chunks, all inside the encrypted DB.
3. **Query time** (suggestion engine, seeded by a low-confidence token from
   `Transcription.words`): phonetic-key block (O(1)) → rapidfuzz shortlist →
   structural gates (glossary member, count>=2, len>=4, single candidate) →
   "did you mean" in the review UI, or a hotword for the next window — never a
   silent rewrite.
4. **Weighting**: lemma-keyed counts → BM25(k1=1.2–1.5, b=0.3–0.5) ranking →
   fused with symbol/tfidf/embed via RRF → reordered seed list under the 400-char
   budget.
5. **Measure**: mishear_pairs seeded from the 4 LEXICON entries,
   partial-vs-final disagreements, and `scripts/review_takes.py`; bake-off
   harness `scripts/measure_phonetic_bakeoff.py` (arms: fold+JW, jellyfish
   Metaphone, DM, DMX, espeak IPA) once n>=50; every threshold stays behind the
   structural gates until then.

### Migration & ordering

Order of work: fold table + tests → `mishear_pairs` schema + seeding → bake-off
harness → DM port → lemma aggregation in `features.py` → LID gating eval →
HOTWORDS ablation regime → usage/recency constants. Migration for existing
stores is cheap: schema_version bump + PRAGMA-guarded ALTERs + re-derive
lemma/phon keys over `SELECT term FROM vocabulary` (µs–ms per term; seconds at
50k terms, once, in-transaction).

## 6. Open questions

1. **Phonetic bake-off unmeasurable until `mishear_pairs` is seeded to n>=50** —
   arms are fixed (fold+JW / Metaphone / DM / DMX / espeak IPA), harness
   specified, data does not exist yet. All French-phonology folklore claims
   (DM's French rules, Soundex collisions) await their verdict from this harness.
2. **Fuzzy-threshold FP rate on ordinary French** (JW>=0.9, cutoff 85, len>=4) —
   uncalibrated; structural gates ship in the meantime.
3. **Per-token LID on 1–3-word takes** — simplemma `in_target_language()` voting
   is the zero-dep first arm of the designed eval; not run. Until then: take-level
   `Transcription.language` with the other language as fallback on lookup failure.
4. **simplemma vs spaCy fr lemma quality on code-switched takes** — the
   36-case corpus (`tests/data/codeswitch/corpus.json`) is too small to
   arbitrate; grow it from real misfires and add a LEMMA regime to the
   seed-ablation harness. Note spaCy's fr lemmatizer is lookup-only in sm/md,
   which weakens its case for the weight.
5. **`hotwords` vs `initial_prompt` interaction** — parameter verified upstream,
   unused here, never ablated; HOTWORDS regime designed, run needs the GPU box.
6. **FTS5 inside sqlcipher3** — verify `sqlite_compileoption_used('ENABLE_FTS5')`
   on a real sqlcipher3 (>=0.6.0, darwin) wheel connection before building the
   in-store BM25 on it; fallback inverted table is designed.
7. **phonemizer GPL-3.0 in an MIT project** — optional-group-only vs
   subprocess-espeak-ng decision before the IPA tier lands. (Also: license of
   espeak-ng *data* inside espeakng-loader wheels not independently verified.)
8. **Usage/recency constants** (alpha, half-life, cap) — schema designed;
   calibration inherently needs weeks of real takes.
9. **MWE gate efficacy** — extractor and PMI/max-of-parts gate specified,
   unbuilt, uneval'd.
10. **qwen-as a rewriter: dead idea.** `QwenCpuEngine` (engine.py:628–682) is a
    vendored qwen-asr C binary, speech→text, "takes no prompt" — there is no
    text→text CPU rewrite rung. The honest CPU fallback for the lexical stack is
    simplemma + the stdlib fold/phonetic machinery.
11. **Corpus row count** — one-line `stats()["terms"]` after the next scan;
    52 KB file bounds it far below any scale that changes a decision here.

## 7. Sources

- PyPI JSON API + GitHub/Codeberg API for every package fact (versions, release
  dates, wheel matrices, requires_dist, licenses), 2026-11-02:
  simplemma 2.0.0, rapidfuzz 3.14.6, jellyfish 1.3.0, DoubleMetaphone 1.2,
  phonemizer 3.4.0, espeakng-loader 0.2.4, symspellpy 6.10.1, py3langid 0.4.0,
  lingua-language-detector 2.2.0, bm25s 0.3.16, rank-bm25 0.2.2, spaCy 3.8.18,
  spacy-lookups-data 1.0.5, Stanza 1.15.0, PyStemmer 3.1.0,
  snowballstemmer 3.1.1, abydos 0.5.0, pyahocorasick 2.3.1, tantivy 0.27.0.
- Repos: adbar/simplemma, maxbachmann/RapidFuzz, jpt/jellyfish (codeberg),
  dedupeio/doublemetaphone, bootphon/phonemizer, thewh1teagle/espeakng-loader,
  xhluca/bm25s, explosion/spacy-models, stanfordnlp/stanza, chrislit/abydos
  (`_daitch_mokotoff.py` 444 lines, `_phonem.py` 119 lines, read raw),
  Apache Commons Codec `DaitchMokotoffSoundex.java` (498 lines, read raw),
  coleifer/sqlcipher3 (setup.py: `SQLITE_ENABLE_FTS5`).
- SQLite: <https://www.sqlite.org/fts5.html> (bm25(), trigram tokenizer).
- STT post-correction literature (context, not adopted): HyPoradise
  (arXiv:2309.15701), Whispering-LLaMA (arXiv:2310.06434) — LLM n-best
  rescoring; DeRAGEC (arXiv:2506.07510) — the 2025-26 retrieval-shaped pattern
  (phonetic-similarity retrieval + conservative rewriting); bm25s (arXiv:2407.03618).
- Repo seams read on disk 2026-11-02: `packages/tuparles-core/src/tuparles/`
  {corpus,history,lexicon,transcription,vocab}.py,
  `packages/tuparles-desktop/src/tuparles/nlp/` {features,signals,fuse}.py and
  `engines/dictseed.py`, root + package `pyproject.toml`, `LICENSE`,
  `tests/data/codeswitch/corpus.json`, `scripts/measure_seed_ablation.py`.
- Empirical probes on this box (2026-11-02): 21-pair mishear rates (DM 13/21,
  JW 7/21, DL 6/21 — provisional); rapidfuzz cdist timings; FTS5 trigram
  camelCase verification; jellyfish wheel grep (no Daitch-Mokotoff).**
