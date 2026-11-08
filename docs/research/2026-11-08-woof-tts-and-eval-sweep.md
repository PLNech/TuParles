# Woof (Underdog) review — what a 31.7 MB TTS model teaches a dictation app

Date: 2026-11-08. Trigger: underdog.ai/woof (announced 26 Oct 2026), reviewed for
anything worth adopting on desktop and/or mobile. Method: the Woof page and HF
repo were fetched directly; the surrounding SOTA sweep ran as three small scout
agents (arXiv API + HF model cards + vendor pages). **WebSearch was unavailable
that day**, so scout numbers come from self-reported model cards and paper
abstracts, not independent benchmarks — treat every WER as a card claim. Items
marked [inferred] are reasoning, not measurement.

## What Woof is

A text→speech model, the mirror direction of TuParles. 30.7M params / 31.7 MB
(one voice) or 38.2M / 40.6 MB (two voices), int8, Mimi-style decoder, pure-numpy
runtime, 7.2–29× real-time on one Apple CPU thread, ~852 MB peak process memory.
Round-trip WER (TTS→ASR→compare) 1.42–2.06%. Trained on LibriTTS-R and
Emilia-YODAS. Open weights, **not** CC-BY-NC as the page's summary suggests: the
actual license is a custom `underdog-non-commercial-1.0` (personal/research free;
companies 30-day trial; mandatory in-app attribution; no fine-tuning). Languages:
**English only** (HF API `languages: ["en"]`, verified 2026-11-08).

The headline flex: within ~0.6% WER of Fish Audio Drama 3 (35.9B params, 41.5 GB)
at ~1/1000th the size, benchmarked on 500 "hard sentences" packed with numbers,
dates, prices, codes and URLs.

## TL;DR — adopt / hold

| Idea | Verdict | Why |
|---|---|---|
| LLM-judge scoring in the codeswitch eval | **Adopt** (~1 day) | Established 2026 methodology; LLM candidate-selection hits 92–94% human agreement vs 63% for WER (arXiv 2604.21928). Keep WER as regression floor. |
| Fr-En "hard sentences" eval set, 100–500 items | **Adopt** (~1 day) | No public Fr-En numbers/codes/URLs stress set exists — it is a gap we fill for ourselves. DF-ASR's REQUIRE-ITN / FORBID-ITN span schema (arXiv 2609.02901) is directly reusable: label spans that must normalize vs stay verbatim (codes stay codes). |
| Deterministic post-ASR written-form normalizer | **Adopt, scoped** (2–3 days) | ITN inverted: spoken→written. Stdlib-only rules for unambiguous, preference-bearing cases only (dates, times, money, digit grouping, URL-saying); never wholesale rewriting; optional LLM pass for messy prose only. Matches "a wrong autocorrect is worse than a visible mishear". |
| Engine A/B: parakeet-tdt-0.6b-v3 | **Queue behind the latency harness** | 0.6B, FLEURS-fr 5.15% (card), CC-BY-4.0, RTFx 3,333. Risk: 25-lang tokenizer vs intra-sentence En tokens — exactly what our eval measures. |
| Engine A/B: Qwen3-ASR-1.7B | **Queue** | FLEURS multilingual 4.90 (card), the only candidate with an explicit code-switching training story; batched path avoids its vLLM streaming dependency. |
| TTS read-back of transcripts (Piper/Kokoro fr) | **Hold** — accessibility option at most | No major dictation product ships TTS in 2026 (Wispr Flow, Superwhisper: none). Gadget risk; defensible only as an off-by-default accessibility setting. Piper fr voices or Kokoro-82M (fr-fr, Apache-2.0) if ever built. |
| Audible end-of-dictation confirmation | **Cheap adopt** (~2 h) | Pre-rendered WAV, no model, no license question; works screen-locked. |
| Woof itself | **Reject for us** | English-only + non-commercial custom license + no ONNX/mobile path. Wrong fit on all three, despite admiring the engineering. |

## 1. The eval lessons (the real transfer)

Woof's methodology transfers even though its model does not:

- **WER is the wrong sole metric when surface forms vary.** "14/03" can be
  transcribed correctly as "14/03", "le 14 mars", "quatorze mars" — a plain WER
  counts all but one as errors. Woof uses an LLM judge (gemma) to count errors
  against the source. The 2026 literature calls this established: SemDist /
  BERTScore-based metrics (arXiv 2609.21663, 2608.25574), LLM-judge ASR evals
  (arXiv 2604.09121, 2605.29430), SN-WER (2606.02548).
- **Numbers/dates/codes are where small ASR models actually fail**, hence their
  hard-sentences set. Our eval measures code-switching but not
  normalization-sensitive content; a 100–500 sentence Fr-En set with
  REQUIRE/FORBID-ITN spans closes that, and judge scores only those spans.
- **Our corpus is the only Fr-En speech code-switching benchmark found.** SEAME
  is Mandarin-English; the arXiv sweep surfaced only Arabic-Fr-En (CAFE,
  arXiv 2411.13424), Tunisian LinTO (2504.02604), and SpeechJBB (2606.06037,
  En-Fr code-switched probes of audio LLMs — usable as an eval resource). Vendor
  cards claim "code-switching supported" (Qwen3-ASR, Nemotron 3.5) but publish
  no Fr-En CS number. Consequence: any engine A/B is decided on our corpus, and
  that corpus is worth documenting — possibly publishing (seeds blog #42).

## 2. The normalizer lesson

Woof normalizes text deterministically, stdlib-only, *before* the model. The
dictation-side mirror is inverse text normalization (ITN): dictated
"quatorze mars" → written `14/03` per user preference, in
`pipeline.postprocess()`. Prior art: NVIDIA NeMo-text-processing (WFST/Pynini —
**uninstallable on macOS/Windows**, per its README), and the 2025–26 trend of
neural ITN (arXiv 2505.24229, 2501.05948, 2610.19492). For a local app the
practical design is the Woof pattern with the direction inverted: a deterministic,
testable, offline rules module scoped to unambiguous cases, with a per-user
preference layer ("it's a setting"), and anything ambiguous left visible.

## 3. Engine landscape (Nov 2026, card numbers only)

| Model | Size | French (card) | License | Note |
|---|---|---|---|---|
| whisper large-v3-turbo (incumbent) | 0.8B | ~5–6% FLEURS-fr [inferred] | MIT | the devil we measure |
| parakeet-tdt-0.6b-v3 | 0.6B | 5.15% FLEURS-fr, 4.97% MLS-fr | CC-BY-4.0 | RTFx 3,333; batched + streaming |
| Qwen3-ASR-1.7B | ~2B | 4.90 FLEURS multilingual | Apache-2.0 | code-switch augmentation in training; streaming needs vLLM |
| Nemotron-3.5-Transcribe-30B-A4B | 34B MoE | 3.16% FLEURS-fr | OpenMDW-1.1 | H100-class; marginal on a 4080 [inferred] |
| Voxtral-Mini-4B-Realtime-2602 | 4B | 6.42% | Apache-2.0 | <500 ms streaming, worse French than ours |
| canary-qwen-2.5b / Moonshine v1 / Kyutai stt-1b | — | — | — | rejected: English-only or no published French WER |

No "Whisper v4" exists as of 2026-11-08. For push-to-talk (transcribe after
key-release), batched decoding is the right mode; streaming only buys live
partials. **Prerequisite to any swap: a latency harness** (end-to-end ms per
utterance bucket on the 4080) plus FLEURS-fr/Common Voice-fr grounding — the
2026-07-08 CPU ASR note made the same point and it still stands.

## 4. Mobile

sherpa-onnx already ships on-device TTS (Kokoro, Piper, VITS, Matcha) on Android
and iOS with shipping example apps — tiny TTS on phones is solved plumbing, not
an unlock. If an Android build ever wants a voice: Piper fr voices or Kokoro
fr-fr via sherpa-onnx, permissive licenses, ~60 MB voice files. NeuTTS Air
(~360M active, Apache-2.0) also targets phones via GGUF/ONNX but is
English-first.

## 5. Licensing trap worth remembering

NC licenses (Woof's custom one, CC-BY-NC for peers) poison GPL distribution of
weights: the app can ship, the weights cannot, and any future paid/store release
is dead. For anything we integrate: Apache-2.0 / MIT / CC-BY-4.0 only. That
alone eliminates Woof and every NC peer regardless of quality.

## Method and confidence

- Woof facts: verified directly against underdog.ai/woof (fetched 2026-11-08)
  and the HF README/LICENSE/API.
- Scout findings: model cards and paper abstracts, 2026-11-08. No WebSearch was
  available; no independent benchmark was run. Card WERs are self-reported and
  not comparable across models without care (sets, tokenizers, judges differ).
- Not checked: Talon/Wilbur TTS status; Aqua Voice (site down); MacWhisper
  (bot-gated); stt-2.6b-en-fr (HF 401).
