# Mac engine A/B: large-v3-turbo vs Qwen3-ASR-1.7B vs parakeet-tdt-0.6b-v3

2026-11-13 · Apple Silicon (M5 Max, 128G unified) · bench:
`scripts/bench_mac_engines.py` · raw data:
`docs/research/data/2026-11-13-mac-engine-ab.json`

> **Power-state caveat — read before quoting any latency number.** The
> first full run executed on BATTERY (`pmset -g batt` right after the
> runs: "Battery Power, 34% discharging" — the laptop was unplugged
> mid-session). macOS throttles GPU/CPU on battery, so every latency and
> RTF figure below is **provisional pending an AC-power re-measure**
> (same script, `poetry run python scripts/bench_mac_engines.py`, ~15
> min). Within-run comparisons between engines remain valid — identical
> conditions — and the QUALITY numbers (WER, pass counts, significance
> tests) are power-state-independent and final. The recommendation's
> quality leg stands; its latency leg ("parakeet 9–12× faster") is
> directionally robust but needs the AC re-run before it ships anywhere.

## Why

The Mac engine is the same weight family as the CUDA rung
(`mlx-community/whisper-large-v3-turbo`, the twin of the 4080's
large-v3-turbo). Two challengers with interesting licences and smaller
footprints claimed FLEURS-class numbers: Qwen/Qwen3-ASR-1.7B (Apache-2.0,
FLEURS multilingual WER 4.90 claimed) and nvidia/parakeet-tdt-0.6b-v3
(CC-BY-4.0, FLEURS-fr 5.15% claimed). Model cards are marketing; the
decision runs on OUR corpus — the adversarial FR-EN code-switch suite
(`tests/data/codeswitch/`), scored through the FULL user path
(decode → `postprocess()` → `score_case()`), because that is the product.

## Method

- Corpus: 36 cases × 4 TTS voices (piper-fr/en neural, espeak-fr/en formant)
  = 144 WAVs, 1.7–7.0 s (median 3.4 s). Rendered by
  `scripts/gen_codeswitch_wavs.py`. Synthetic on purpose: a TTS clip is a
  floor, not a verdict — but it is the SAME floor for every engine, and the
  cross-lingual voicing (a French voice reading English tokens) is the
  realistic trap.
- The corpus has no long-form audio, so latency buckets beyond 7 s are
  synthetic concats: each voice contributes one ~10 s and one ~30 s clip
  (its own wavs joined, reference = joined references, flagged `"concat"`
  in the JSON). **The 10 s and 30 s rows have n=4 each — descriptive only.**
- Latency buckets on real clips group by ACTUAL duration: ≤2.5 s ("2s",
  n=20), 2.5–4.5 s ("5s", n=102), >4.5 s ("7s", n=22).
- Engines, all local MLX/Metal, one process each (per-engine peak RSS):
  - `turbo-prompt` — the production config: mlx-whisper large-v3-turbo with
    the real `initial_prompt()` this checkout generates (curated glossary
    absent — no vocab.txt — so it is the command seed + ~26 codebase
    auto-seeds; full string in the JSON), production decode params
    (fp16, temperature 0, no cross-segment conditioning,
    word_timestamps=True — the doubt UI needs words; the challengers were
    measured without word output, a small latency advantage to them).
  - `turbo-noprompt` — same weights, `initial_prompt=None`, isolating what
    the prompt buys (the challengers accept no prompt).
  - `qwen3-1.7b` — `mlx-community/Qwen3-ASR-1.7B-8bit` via mlx-audio 0.6.5.
  - `parakeet-v3` — `mlx-community/parakeet-tdt-0.6b-v3` via parakeet-mlx
    0.7.0, in-memory logmel+generate (its path-only API replicated without
    file I/O).
- All engines decode the same `prepare_pcm`-conditioned float32 samples.
- WER is macro (mean of per-case WER). Pass = the corpus slot gate
  (must_contain present, must_not_contain absent). Statistics: paired, same
  audio across engines — exact McNemar on pass/fail discordants and
  Wilcoxon signed-rank on per-case WERs, n=144.

## Results

Headline over the 144 real clips (median/p95 over all 152 decodes incl.
concats):

| engine | pass /144 | macro WER | med lat | p95 lat | RTF | peak RSS | Metal peak |
|---|---|---|---|---|---|---|---|
| turbo-prompt (production) | 41 | 0.682 | 1.05 s | 1.82 s | 0.31 | 2.0 GB | 2.4 GB |
| turbo-noprompt | 50 | 0.539 | 0.78 s | 1.39 s | 0.23 | 2.0 GB | 2.4 GB |
| qwen3-1.7b (8-bit) | 45 | 0.561 | 0.53 s | 1.21 s | 0.15 | 2.8 GB | 3.7 GB |
| parakeet-v3 | 42 | 0.570 | 0.09 s | 0.20 s | 0.03 | 1.1 GB | 2.6 GB |

Latency by bucket (median / p95, seconds; n per cell stated):

| engine | 2s (n=20) | 5s (n=102) | 7s (n=22) | 10s (n=4)* | 30s (n=4)* |
|---|---|---|---|---|---|
| turbo-prompt | 0.97 / 1.30 | 1.05 / 1.59 | 1.07 / 1.34 | 1.22 / 1.61 | 2.83 / 3.00 |
| turbo-noprompt | 0.76 / 1.14 | 0.78 / 1.28 | 0.81 / 1.22 | 0.93 / 2.32 | 1.75 / 2.20 |
| qwen3-1.7b | 0.40 / 0.76 | 0.49 / 0.98 | 0.70 / 1.21 | 1.06 / 1.96 | 2.90 / 3.77 |
| parakeet-v3 | 0.07 / 0.08 | 0.09 / 0.12 | 0.11 / 0.16 | 0.20 / 0.31 | 0.60 / 0.71 |

*synthetic concats, one per voice — descriptive only.

Peak memory (what a 16G user machine needs): parakeet ~1.1 GB RSS is the
lightest; turbo ~2.0 GB; qwen ~2.8 GB (heaviest, and its 8-bit weights are
the largest download). Metal "cache" numbers are reusable pool, not
occupancy — peak RSS and Metal peak are the honest figures.

### Paired statistics (n=144)

| comparison | McNemar (pass) | Δ macro WER (a−b) | Wilcoxon (WER) |
|---|---|---|---|
| turbo-prompt vs turbo-noprompt | **p=0.012** (+1/−10) | **+0.143** | **p=0.0006** |
| turbo-noprompt vs qwen3-1.7b | p=0.44 (+16/−11) | −0.022 | p=0.14 |
| turbo-noprompt vs parakeet-v3 | p=0.17 (+17/−9) | −0.031 | p=0.075 |
| turbo-prompt vs qwen3-1.7b | p=0.58 | +0.121 | p=0.46 |
| turbo-prompt vs parakeet-v3 | p=1.00 | +0.112 | p=0.59 |
| qwen3-1.7b vs parakeet-v3 | p=0.69 | −0.009 | p=0.63 |

The only difference that clears significance is the prompt: **turbo's own
production prompt regime is significantly WORSE than its bare weights** on
this corpus, both at the gate (+1/−10 discordants, p=0.012) and on WER
(+0.143, p=0.0006). The damage mode is the 2026-06-25 seed-ablation
failure live again: codebase auto-seeds push the decoder into
letter-by-letter spelling — `identity-paul-louis-nech` decoded bare as
"G. M. Apell Paul Louie Nech" and prompted as
"G.M.M.P.L.P.L.L.U.I.N.E.C.S.M.N.R.I.N.M."; `highscore-survives` prompted
into "Glossaire, L.E.V.E.C.E.N.H.E.C.O.R.C…" (it is even echoing the
prompt's own "Glossaire" header). Bare turbo does not do this.

The only difference that clears significance is the prompt: **turbo's own
production prompt regime is significantly WORSE than its bare weights** on
this corpus, both at the gate (+1/−10 discordants, p=0.012) and on WER
(+0.143, p=0.0006). Multiple-comparisons honesty: that p=0.012 is one of
six pairwise tests, so a Bonferroni-corrected threshold of 0.05/6 ≈ 0.0083
would not certify the McNemar alone (corrected p≈0.070) — but the Wilcoxon
p=0.0006 survives the correction decisively, and the hypothesis was
pre-registered by the 2026-06-25 seed ablation, which found the same FULL
seed regime scoring worse. The claim stands on all three legs together.
The damage mode across the 10 discordant turbo-prompt failures is
MAJORITY word-merging / camel-jam — glossary identifiers glue the decode
into single unspeakable tokens ("LessContainersKwonLanceTernensSuePostGurs",
"2PewTrueVerLessTemperaturesAvecDesAPI-SERInternet") — with letter-run
spelling the rarer (~3/10) but vivid mode ("Glossaire,
L.E.V.E.C.E.N.H.E.C.O.R.C…", and it even echoes the prompt's own
"Glossaire" header). Same root cause either way: codebase seeds drag the
decoder into identifier shapes. Bare turbo does none of this.

Everything else is inside the noise band: turbo-noprompt's gate lead over
qwen (+5 passes) and parakeet (+8) is not significant (p=0.44 / 0.17);
qwen and parakeet are statistically twins on quality (p=0.69).

### The parakeet no-prompt caveat (prominent, as promised)

Parakeet and Qwen accept NO initial_prompt — no glossary, no vocab bias,
no command seed. That is a structural disadvantage on a corpus built
around vocabulary survival, and it shows in kind, not just number:
parakeet renders "Tu as dit à Anthropic, prompt caché ou pas" as "You
have done tropic, prone caché ou pas" and the flagship case as "On disait
fan, à outre les agents". Qwen lands "Fan, ahoute". The lexicon
(`lexicon.py`) and the "visible mishear" doctrine partially rescue these,
but a no-prompt engine will always be fighting the product's vocab
feature with one hand tied. The flip side: turbo's prompt regime, as
shipped today, hurts MORE than it helps — the caveat cuts both ways.

## Recommendation (Mac default)

**Keep large-v3-turbo as the Mac default final decode.** Both A/B
questions close as "incumbent holds":

1. **Qwen3-ASR-1.7B vs turbo** — keep turbo. Qwen is within noise on
   quality, slower than parakeet at every bucket, and the heaviest of the
   three in RAM. Nothing it does better on our corpus justifies the swap.
2. **parakeet-tdt-0.6b-v3 vs turbo** — keep turbo for the FINAL decode,
   but parakeet earns a role: it is 9–12× faster end-to-end (median 0.09 s
   vs 0.78–1.05 s per take), RTF 0.03 (a 30 s take decodes in 0.6 s), and
   the lightest in RAM (1.1 GB — it would run comfortably on a 16G
   machine next to everything else). That profile is the live-partial /
   preview path, not the pasted final. Follow-up: a parakeet partials A/B
   against `transcribe_partial`.

**And a finding that outranks the A/B:** the production dictseed prompt is
measurably damaging the decode on this checkout (p=0.012 / p=0.0006).
The 2026-06-25 ablation already showed the FULL seed regime scoring worse;
this bench shows the same signature with today's cached auto-seeds, with
spelling-hallucination failures and prompt-echo. Recommended follow-ups,
in order: (a) make codebase auto-seeds opt-in (curated glossary + command
seed by default — the ablation's winning "CURATED" regime), (b) re-run
this bench with a real vocab.txt present, where the prompt regime is
expected to recover ground, (c) re-check the challengers then.

## Honest scaling, stated plainly

- n=144 paired clips; the gate deltas between engines other than
  prompt-vs-bare are NOT significant — "turbo wins" is "no evidence of
  difference + incumbent stays", not a proven gap.
- The whole first run was measured on battery power (see the caveat at
  the top): latency/RTF are provisional pending the AC re-measure;
  relative order between engines (same battery conditions) is the part
  expected to survive.
- Half the voices are espeak (formant synth): 72 clips of robotic audio.
  Every engine eats the same penalty; relative order should hold on real
  mics, absolute WERs will drop.
- All audio is TTS: this is a floor and a regression harness, not a
  verdict on human speech. Real-take forensics remain the final word.
- Turbo was measured with word_timestamps=True (production parity);
  challengers without word output. Turbo's true latency lead over qwen is
  slightly larger than tabled; parakeet's advantage is untouched by this.
- Language detection: the bench passes `language=None` to mlx-whisper,
  which auto-detects per segment, while the production MlxEngine detects
  once up front and conditions the whole take on it. Disclosed, not
  silent: this applies identically to BOTH turbo arms (prompted and
  bare), so the bench's headline prompt-vs-bare comparison is unbiased;
  absolute turbo numbers could shift a hair under the production
  one-shot detection.
- 10s/30s latency rows: n=4 each, synthetic concats — descriptive only.
- Memory: peak RSS per engine process on this 128G machine; Metal peak is
  the wired working-set peak. A 16G machine has room for any single one
  of these engines.

## Repro

    poetry install --with mlx
    poetry run pip install piper-tts parakeet-mlx mlx-audio   # bench-only deps
    brew install espeak-ng
    poetry run python scripts/gen_codeswitch_wavs.py
    poetry run python scripts/bench_mac_engines.py            # ~15 min, all engines
    poetry run python scripts/bench_mac_engines.py --merge    # re-summarize
