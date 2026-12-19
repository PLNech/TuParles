# Faster dictation on Mac and model choices by hardware

18 December 2026 · Desktop engineering review

**Keep Whisper large-v3-turbo as the default for now.** For faster pasting,
the first change is to avoid repeated work in the existing engine. The
[incremental experiment](2026-12-18-incremental.md) also moves recognition
into recording time. A preview alone saves no time if the final starts over.

## Why the wait grows

With incremental decoding off, the desktop controller follows these steps.

1. During capture it decodes up to the last 20 seconds about once a second
   on MLX. The displayed preview is provisional. The language tracker can
   influence the final, but the recognized words and encoder work are discarded.
2. On stop, a worker drains the recorder, trims the ends and queues the audio.
   One worker delivers in order. A running preview can hold the engine lock.
3. MLX samples up to six 30-second windows to pick a language, runs Whisper
   over the entire take with word timing, then considers segment repairs.
   CUDA uses a different, batched implementation. A CUDA throughput claim
   cannot predict Mac stop latency.
4. The daemon formats text, may retry quiet speech, parses commands, writes
   the clipboard and asks macOS to paste. History is recorded afterwards.

The bounded preview, ordered delivery, generation checks, warm weights and
separation between preview and executable commands are worth preserving.
Avoid promoting a rolling preview directly to a final. It can omit the
beginning and it has never gone through the command safety checks.

### The expensive no-op

With English and French selected, MLX returns a distribution over all language
tokens. `pick_language` restricts it to the selection. If the take's confident
windows agree, the existing repair policy keeps every in-selection result,
including a conflicting segment. Previously, it still ran the encoder on each
segment to reach that decision. An out-of-selection result in a sparse test
double can hide this property of the real model.

We now skip this loop only when the model covers the selection and the vote
is unmixed. Mixed votes, unrestricted detection and unknown vocabularies keep
the repair path. A single-language lock already bypassed detection. Audio
conditioning is shared between detection and decoding of the same buffer.
We retain word alignment because MLX can use word boundaries to advance its
long-form decode and the file path consumes timings.

| Synthetic input | Detection calls before → after | Final before | Final after |
|---|---:|---:|---:|
| 25 s, English voice | 2 → 1 | 0.595 s | 0.471 s |
| 65 s, French voice | 20 → 2 | 3.519 s | 1.325 s |
| 95 s, English voice | 24 → 3 | 4.261 s | 1.679 s |
| 90 s, English then French | 12 → 12 | 2.643 s | 2.582 s |

One warm run each on an Apple M5 Max, with the same model and glossary.
Concatenate sorted Piper fixtures by voice and cut to length. The mixed
case uses 30 seconds of English voice followed by 60 seconds of French voice.
The complete returned transcription, including word times and probabilities,
hashed identically before and after on each input. About 2.59 seconds of
the original 95-second case went to segment validation. Small differences
on the mixed clip are timing noise. These are decode measurements only.

### What the user can see

The multiline ribbon previously returned before painting the counter. Both
views now show elapsed seconds after three seconds and the recovery shortcut.
The ribbon reuses the layout calculated when text or state changes, avoiding
JSON settings reads during waveform repaints. A busy telemetry database can
drop a usage event without delaying a command or invalidating a quiet retry.

The new `stop_to_delivery` field uses a monotonic clock from the GUI stop
request through return from delivery. It includes thread startup, trim, queue,
lock wait, retries and formatting. `queue` isolates time awaiting the worker.
Neither field captures OS hotkey dispatch before the GUI slot, confirms a
successful paste, or measures when the editor draws it. The previous fields
were partial timings. Adding them together can understate the observed wait.

## Fresh model comparison

Apple M5 Max on AC, Hugging Face offline, one warm-up per model, one run
per clip. We used the same 36 adversarial cases read by four synthetic
voices (144 clips). A pass preserves all required phrases and avoids every
forbidden one after production postprocessing. Macro WER is the mean of
the per-clip word error rates. Times cover the engine call only.

| Engine | Passes / 144 | Macro WER | Median | p95 |
|---|---:|---:|---:|---:|
| MLX Whisper turbo, current local prompt | 49 | 59.4% | 308 ms | 383 ms |
| Same engine, no prompt | 50 | 53.9% | 325 ms | 524 ms |
| Qwen3-ASR 1.7B, 8-bit MLX | 45 | 56.1% | 131 ms | 380 ms |
| Parakeet TDT 0.6B v3, MLX | 42 | 57.0% | 46 ms | 59 ms |

| Longer input, decode seconds / WER | Current | No prompt | Qwen | Parakeet |
|---|---:|---:|---:|---:|
| 84.9 s English voice | 1.77 / 47% | 1.43 / 49% | 5.03 / 39% | 0.63 / 54% |
| 60.1 s French voice | 1.50 / 18% | 1.24 / 19% | 1.50 / 17% | 0.51 / 85.5% |
| 76.8 s French then English voices | 3.71 / 49.5% | 3.51 / 51.4% | 0.94 / 53.7% | 0.63 / 44.9% |

The long rows are single concatenations of Piper clips in manifest order.
The last repeats ten cases across voices. The voice labels describe the
synthesizer, and the text itself contains code-switches. A high WER on this
deliberately difficult material does not estimate everyday dictation quality.
The numbers show why a single speed ranking is risky. Parakeet won on time
but did poorly on the long French sample. Removing the prompt gained one
short pass and slightly hurt WER on all three longer inputs. Keep the
glossary and test shorter, context-specific seeds against proper names.

Run `poetry run python scripts/bench_mac_dictation.py current` and repeat in
fresh processes with `bare`, `parakeet-v3` and `qwen3-1.7b`. This requires
generated WAVs, cached weights and the respective optional backends. The
current and bare runs exercise `MlxEngine`, including voting and repair.
The other runners use the [November harness](2026-11-13-mac-engine-ab.md)
without matching prompt or alignment requests. They are candidate integrations.
The November raw Whisper runner bypasses the production vote. Do not mix
its battery-powered latencies with this run. Local settings and glossary
can change the results. Qwen used mlx-audio 0.6.5 with Transformers 5.23.0,
huggingface-hub 1.33.0 and tokenizers 0.23.3 in an isolated benchmark process.
It is a different implementation from the CPU fallback.

## What belongs in the model picker

The [incremental suite](2026-12-18-incremental.md) provides a second check
on the ranking above. A full pass on the same five generated clips, with
production text cleanup, gave the following word error rates on the M5 Max.
These are warm runs. The English and French voices are different speakers.

| Speech | Whisper Turbo | Parakeet TDT v3 | Qwen3-ASR 1.7B, 8-bit |
|---|---:|---:|---:|
| English | 0% | 0% | 0% |
| French | 4.4% | 7.8% | 3.3% |
| English → French | 56.3% | 14.6% | 1.0% |
| French → English | 121.8% | 16.9% | 0% |
| Alternating, 138 seconds | 50.6% | 32.7% | 0% |

On the alternating sample, full-pass decode and cleanup took 1.85 seconds
for Whisper, 0.79 for Parakeet and 2.57 for Qwen. Incremental Whisper
reached 1.5% WER on this clip and needed 185 ms of final decoding after
working during recording. Do not rank finalization and full-pass timings
as equivalent costs. Test the same incremental policy with each engine.

### Recommended rollout for Apple Silicon

1. **Balanced — Whisper large-v3-turbo.** Keep the current default and
   glossary support. Improve pause detection in noisy rooms and validate
   against single-speaker language switches before enabling incremental
   decoding by default.
2. **Fast — [Parakeet TDT 0.6B v3](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3).**
   Offer a separate download for short takes and test it for live previews.
   The [Unified English model](https://huggingface.co/nvidia/parakeet-unified-en-0.6b)
   does not cover French. Label the actual language support in the picker.
3. **Accuracy — [Qwen3-ASR 1.7B](https://huggingface.co/Qwen/Qwen3-ASR-1.7B).**
   Start with an explicit re-transcription option for bilingual material
   when audio is available. The broader technical corpus above shows why
   a clean score on these five clips is insufficient to make it the default.

These are proposed choices. The current Apple Silicon catalog loads Whisper
weights through mlx-whisper. Parakeet and Qwen need their own loaders,
verified file manifests, compatibility checks and fallbacks. Keep the existing
model choice intact on upgrade. Show the effective engine, supported languages,
download size, live preview availability and local benchmark results. Include
an explicit option to choose a model manually. Changing the engine mid-take
can change the transcription and requires a separately validated policy.

## Hardware choices and the December literature

Only the M5 Max was tested here. These are starting configurations and
challengers to measure on the other machines.

| Target | Current choice | First experiment |
|---|---|---|
| M5 Pro or Max | Resident MLX Whisper turbo, selected FR + EN | Cohere Transcribe 2 2B for final accuracy, Parakeet v3 or streaming Nemotron 3.5 for responsiveness |
| 2018 Intel MacBook | Resident whisper.cpp multilingual base, tiny Q5 if needed | TranscribePsy2 250M EU Q5, then small Whisper if the CPU keeps up |
| Linux CPU | whisper.cpp base or small, matched to hardware | Compare faster-whisper INT8 and TranscribePsy2 250M or 0.6B |
| Linux NVIDIA | Batched faster-whisper turbo FP16 | Compare Cohere 2B for accuracy and cache-aware Nemotron 3.5 for streaming |

- **Final quality.** [Cohere Transcribe 2](https://huggingface.co/CohereLabs/cohere-transcribe-2.0)
  reports 7.05% WER across eight SwitchLingua language pairs with English
  versus 14.91% for Nano. It supports French, automatic language selection
  and word timing. The 2B model is offline and has Apple Silicon and GPU
  runtimes. This is stronger evidence for a bilingual trial than a monolingual
  leaderboard. The aggregate does not establish a win on French technical dictation.
- **Mac streaming.** [FluidInference's Core ML evaluation](https://huggingface.co/FluidInference/Nemotron-3.5-ASR-Streaming-Multilingual-0.6b-CoreML)
  reports 105× real time and 9.44% French FLEURS WER at its 1.12 s tier
  on an M5 Pro. It supplies the language. Throughput does not predict
  key-up delay or how well a mid-sentence switch survives. [Kyutai's bilingual
  STT](https://huggingface.co/kyutai/stt-1b-en_fr) offers a separate streaming
  baseline with a 0.5 s model delay and semantic voice activity detection.
- **Linux streaming.** [Nemotron 3.5](https://huggingface.co/nvidia/nemotron-3.5-asr-streaming-0.6b)
  reuses encoder state. [Nemotron Labs Unified](https://huggingface.co/nvidia/nemotron-labs-unified-asr-0.6b)
  supports both streaming and offline modes. Its advertised 160 ms is an
  algorithmic minimum. Its current streaming implementation recomputes left
  context, and its reported tests use explicit language prompts. Evaluate auto
  mode separately, especially the first few words.
- **Older machines.** [whisper.cpp](https://github.com/ggml-org/whisper.cpp)
  supports Intel Macs and quantization. The [December 10 QVAC release](https://huggingface.co/blog/qvac/transcribepsy2)
  includes [250M EU](https://huggingface.co/qvac/TranscribePsy2-250M-EU-sub-ggufs)
  and [0.6B](https://huggingface.co/qvac/TranscribePsy2-0.6B-ggufs)
  batch models. Both cover French and English. The smaller Q5 file is
  211.2 MiB. It needs QVAC's separate runtime. Check Intel builds, memory
  and sustained speed before distributing it. Test 2 and 4 CPU threads
  before using the current fixed 14 on a low-power laptop. Measure previews
  on and off, since two CPU recognizers can compete.
- **Existing alternatives.** [Parakeet v3](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3)
  and [Qwen3-ASR](https://huggingface.co/Qwen/Qwen3-ASR-1.7B) merit retention
  as benchmarks. The latter's official streaming support does not make
  TuParles' per-take Qwen binary persistent. [faster-whisper](https://github.com/SYSTRAN/faster-whisper)
  already supports CPU INT8 and CUDA batching. Compare at matched beam sizes
  and measure output quality alongside speed.

## Next experiments

1. **Handle speech without pauses.** Compare the experimental pause-based
   decoder with overlapping windows that require agreement between successive
   decodes before keeping a stable prefix. Evaluate
   [LocalAgreement](https://github.com/ufal/whisper_streaming) with
   [SimulStreaming](https://github.com/ufal/SimulStreaming). On stop, flush
   immediately, repair uncertain boundaries and run formatting and command
   recognition once on the assembled text. Keep the whole-take fallback for
   disagreements. Never execute a preview command.
2. **Measure delivery independently.** Compare the new Quartz path with
   System Events in a controlled editor. Check visible insertion, focus
   changes, key release, overlapping takes and clipboard fallback.
3. **Choose by paired human tests.** Use opt-in, locally scored 5, 30, 90
   and 180 second recordings with both switch directions, corrections,
   identifiers and spoken commands. Track p50/p95 stop-to-delivery, preview
   churn, missing or duplicated boundary words, translation flips, exact
   technical terms, false commands, peak memory and sustained battery use.
   Keep the same audio, power state, prompts and timing requirements for
   each comparison. Test cold launch separately.
