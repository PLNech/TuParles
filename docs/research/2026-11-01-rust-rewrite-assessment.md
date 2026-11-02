# Would a Rust rewrite pay? — measured assessment, 2026-11-01

Question from the owner: what is the actual performance profile of TuParles,
would a Rust rewrite buy meaningful performance, and what should we do instead?
This report measures the Mac/MLX path (Apple M5 Max, macOS 26.6, this box).
The RTX 4080 CUDA numbers are NOT re-measured here — they come from
`2026-09-29-performance-audit.md` and are labelled as such. Everything local,
synthetic fixtures (`say`-generated speech), no personal audio touched.

## 1. TL;DR

| Question | Answer |
|---|---|
| Is the app Python-bound? | **No.** Decode is MLX-on-Metal (native); Python orchestrates. Worst measured Python-glue cost on a take: ~2.7 ms (`postprocess`, 450 words) vs 700 ms decode. |
| Would a full Rust rewrite win? | **No.** 95 %+ of take latency is native compute already. The Python share of a 10 s take is ~1–2 %. You would re-buy Qt, pynput/event-tap, the TCC permission dance, and MLX bindings for a sub-100 ms win nobody can feel. |
| Would partial Rust pay? | **One niche only**: the idle path. The macOS focus watcher (`hotkey.py::_MacFocusWatcher`) spawns `osascript` ~5×/s forever — measured 160 ms wall / ~30 ms CPU per spawn in child processes. An event-driven fix in *Python* is still cheaper than a Rust component. |
| Real wins available | (a) kill the osascript poll; (b) make `word_timestamps` optional/lazy on MLX — 27 % of a 42 s final decode; (c) batch the language-detection mel pass into the decode pass (duplicate log-mel computed twice per take). |
| Recommendation | **Stay Python.** Three targeted optimizations, zero rewrite. See §5. |

Verdict in one line: the house principle "most perf wins come from removing
work, not adding cleverness" holds — the work to remove is an osascript spawn
loop and an unused word-alignment pass, not CPython.

## 2. Measured profile

Machine: Apple M5 Max, 18 cores, 128 GB RAM, macOS 26.6 (25G72), ARM64.
Engine: `MlxEngine` — mlx-whisper, `mlx-community/whisper-large-v3-turbo`
(fp16, resident). Python 3.13 in the existing poetry env. Every number below
is from this box unless marked RTX.

### 2.1 Boot-to-ready (process start → engine can decode)

| Stage | Time |
|---|---:|
| `PySide6.QtWidgets` import | 0.053 s |
| `tuparles.daemon` import (module graph) | 0.135 s |
| `QApplication()` construction | 0.056 s |
| `MlxEngine()` incl. warmup decode of 1 s of silence | 1.06–1.40 s |
| **Total offline boot-to-ready** | **1.65 s** |

The engine dominates: weight load + Metal compile + warmup is ~85 % of boot.
Measured warm (page cache). A cold boot after reboot will be a few seconds
worse; not measured (would have required evicting the cache).

### 2.2 Final decode latency vs audio duration (n=3 warm decodes each, median)

| Fixture | Audio | Decode | RTFx | Transcript head |
|---|---:|---:|---:|---|
| fr_2 | 2.0 s | 0.25 s | 8× | "Chez tu parles, on dicte en français…" |
| fr_5 | 5.0 s | 0.27 s | 19× | correct from "Chez TuParl…" |
| fr_10 | 10.0 s | 0.31 s | 33× | correct |
| fr_30 | 30.0 s | 0.61 s | 49× | correct |
| fr (full) | 42.3 s | 0.70 s | 60× | correct |
| en_10 | 10.0 s | 0.26 s | 38× | "Two pearls is a local…" (mishear, fine) |
| en (full) | 44.8 s | 0.56 s | 81× | "2Parls is a local…" |

Mac-specific and honest: **these are M5 Max MLX numbers.** For comparison, the
RTX 4080 turbo fp16 batched path measured 0.88–0.95 s pooled median over
12 consented takes averaging ~23 s (2026-09-29 audit) ≈ 25× RTFx — same
order as this Mac. The perceived latency on a typical push-to-talk take
(2–15 s audio) is 0.25–0.35 s of decode on both platforms; decode is not
where the user waits.


### 2.3 Partial (live preview) path

`MlxEngine.transcribe_partial` on a 10 s window (the GPU path keeps the long
context window): **0.226–0.227 s** per call, self-paced at ~1 Hz
(`PARTIAL_PERIOD_S`). A partial costs ~70 % of a same-length final because the
greedy window still pays language detection + a full encoder pass. Fine as is:
the loop self-paces, never backlogs.

### 2.4 Python-side per-take costs (the glue, measured directly)

| Stage | Cost | On a 42 s take |
|---|---:|---|
| `prepare_pcm` (normalize, 42 s buffer) | 1.68 ms | negligible |
| `trim_silence` (30 s buffer) | 0.35 ms | negligible |
| `pipeline.postprocess` (48-word take) | 0.276 ms | negligible |
| `pipeline.postprocess` (450-word take) | 2.67 ms | negligible |

`postprocess` — the path the daemon and eval harness share — is
sub-millisecond on realistic takes. Nobody should ever be tempted to rewrite
it in Rust.

### 2.5 Idle (no take in flight, running daemon sampled read-only)

- Daemon CPU (pid-sampled over 30 s): **~4 % of one core** (1.19 s CPU / 30 s
  wall), RSS 2.0 GB (Metal weights + arena), physical footprint 3.5 GB peak.
- A 3 s `sample(1)` attach of the live daemon shows every thread parked:
  GUI thread in `QEventLoop::exec`, workers in condition-variable waits. Zero
  spinning inside the process.
- Wakeups that do exist, from code: 200 ms no-op `QTimer` (interpreter
  keeper), 250 ms GUI-stall watchdog, 15 s heartbeat thread, and
  **`_MacFocusWatcher` at 0.2 s** — each tick spawns an `osascript -e 'tell
  application "System Events"…'` child (hotkey.py:100-120).
- Measured osascript spawn cost: **160 ms wall, ~30 ms CPU** per call. At 5
  spawns/s that is up to ~15 % of a core burned in short-lived children —
  invisible in the daemon's own CPU count, real in the Energy pane and on
  battery. This is the single worst idle offender in the codebase.
- No audio callback at idle: `Recorder.start()` runs per take, so PortAudio
  sleeps with everything else. (Correct by design.)

### 2.6 What is NOT measured here

- Cold-boot (cache-evicted) weight load.
- The RTX 4080 box (see the 2026-09-29 audit; its numbers are quoted, not
  re-run).
- Recorder hot-path per-block callback cost during a take — bounded by the
  2026-09-29 audit's bounded-snapshot fix (0.54 ms for a 10 s bounded copy).

## 3. Where the time goes

cProfile over one warm final decode, per fixture (cumulative, self-times named):

**fr_10 — 10.0 s audio, 0.315 s wall:**

| Component | Time | Share |
|---|---:|---:|
| Token decode loop (`mlx_whisper.decoding._main_loop` + `_step`) | 0.150 s | 48 % |
| of which Metal kernels via `decoding.apply` (MLX op dispatch) | 0.054 s | |
| `numpy.array` host copies (audio→MLX buffers, mel frames) | 0.153 s | 49 % |
| Word alignment (`add_word_timestamps`/`find_alignment`) | 0.079 s | 25 % |
| Language detection (`detect_language`, one extra encoder pass) | 0.082 s | 26 % |

**fr — 42.3 s audio (2× 30 s windows), 0.714 s wall:**

| Component | Time | Share |
|---|---:|---:|
| Token decode loop, 2 windows (217 steps) | 0.439 s | 61 % |
| of which `decoding.apply` (MLX op dispatch) | 0.202 s | |
| `numpy.array` host copies | 0.219 s | 31 % |
| Word alignment | 0.195 s | 27 % |
| of which scipy `medfilt`/`rank_filter` | 0.043 s | |
| Language detection | 0.073 s | 10 % |

Attribution, honestly stated:

- **Native compute dominates.** Metal kernels, mel transforms, memcopies and
  scipy filters are all native; Python orchestrates them. cProfile cannot see
  asynchronous GPU wall-time, so "decode loop" is an *upper bound* on the
  Python-side portion of it — the real Python share is smaller.
- **TuParles-owned Python glue is ~1–2 % of a take** (`prepare_pcm` 1.7 ms +
  `postprocess` ≤2.7 ms + word extraction, against 250–700 ms of decode).
- The Python that does sit in the hot path belongs to **mlx-whisper's
  per-token decode loop** (upstream library code), not to this repo. A rewrite
  would mean re-implementing mlx-whisper, not TuParles.
- Two genuine *removed-work* candidates surfaced: word alignment (27 % of a
  42 s final, 25 % of a 10 s one — and `_words_from_mlx` exists mostly for the
  doubt-span UI) and the doubled log-mel (once in `_language` detection, again
  inside `mlx_whisper.transcribe`).
- Qt: not measurable on a take. Boot: 56 ms for `QApplication()`. Idle: the
  GUI thread is parked in the event loop (§2.5).

## 4. The Rust question

What a rewrite buys, what it costs, measured against this app's actual shape:
I/O (hotkey, mic, paste) + native-SDK decode, with a Qt UI and an OS
permission gate.

### 4.1 Buy — where Rust would help, and how much

| Component | Rust gain | Verdict |
|---|---|---|
| Final decode | Only the *orchestration* layer is Python (mlx-whisper's token loop). Kernels are Metal; memcopies are native. Ceiling: a fraction of the 0.15–0.44 s loop overhead per take. Nobody feels 100 ms on a push-to-talk take. | Not worth it |
| Same on CUDA | faster-whisper is already CT2 (C++). Python overhead there is even lower than MLX's. | Nothing to buy |
| Audio capture | PortAudio callback is already C; per-block Python cost was bounded in the 2026-09-29 audit (0.54 ms / 10 s bounded snapshot). | Nothing to buy |
| postprocess / syntax / lexicon | 0.28–2.7 ms per take, pure Python, hot-reloadable, covered by ~1,000 tests. | Nothing to buy |
| Idle cost | The one real offender is the osascript spawn loop — and an *event-driven* Python fix (NSWorkspace frontmost-app notifications via pyobjc, already a dependency) removes it entirely. Rust does not make spawning cheaper than not spawning. | Python fix |
| Startup | Engine weights are 85 % of boot. Python import graph is 0.19 s. | Nothing to buy |

The only component where Rust is *structurally* right is a decode engine
itself — and that already exists natively: whisper.cpp (ggml) and
CTranslate2. If native speed were ever the binding constraint, *swapping*
engines beats rewriting them.

### 4.2 Cost — what a rewrite re-buys

| Line | What is at stake |
|---|---|
| Qt UI | The bubble (waveform, ribbon, partials, animations), tray glyph with its icon cache, Réglages, Analytics, onboarding — thousands of lines of working, tested PySide6. Rust Qt bindings (cxx-qt, slint) are nowhere near PySide6 maturity. |
| Hotkey | pynput's CGEventTap listener + the IS_TRUSTED/TCC Accessibility dance (recent commits d8ea0f8, e5c9010, aab3262 are all bruises from this area). Rust: rdev or hand-rolled CoreGraphics bindings — the same permission gate, less battle-tested. |
| Decode bindings | mlx-rs exists but is young; a Rust port of mlx-whisper's transcribe loop is a project, not a dependency. |
| macOS glue | pyobjc bits (NSApplication accessory policy, NSUserNotification, AX preflight, CFDictionary bridges) all re-done in objc2. |
| Packaging | scripts/install_macos_app.sh, adhoc signing, Spotlight launch — all against a new runtime. |
| The portable core | tuparles-core (pipeline, privacy firewall, history, eval) is shared with the CLI and Android-adjacent tooling; a Rust UI forks the one codepath the "daemon and eval harness must not diverge" principle protects. |
| Test estate | 1,036 passing tests. Rewriting the UI layer re-earns every one of them. |

### 4.3 The one niche where native code would pay

A **resident audio ring-buffer + VAD component** — if we ever move to
always-on-streaming (wake-word or continuous capture), the per-block Python
callback would sit on a 100 Hz-ish hot path and a small Rust (or even
C-extension) ring buffer feeding silero would be the right tool. Today's
push-to-talk design opens the stream per take, so this component has no
customer. Build it when the product changes, not before.

## 5. Recommended path

Ordered by (impact × triviality), all in Python, all reversible:

1. **Kill the osascript poll (idle, macOS).** `_MacFocusWatcher` (hotkey.py)
   spawns osascript 5×/s forever: ~30 ms CPU per spawn in child processes,
   160 ms wall each — a permanent Energy-pane presence for a feature that
   exists to catch one edge case (chord key-up lost to an app switch).
   Replace with an NSWorkspace `frontmostApplication` change notification via
   pyobjc (already installed), falling back to a 2 s poll if the observer
   can't arm. Idle CPU drops from ~4 %+spawn-children to near zero.
2. **Make `word_timestamps` lazy on the MLX final.** Alignment is 25–27 % of
   final-decode wall (0.079 s of 0.315 s at 10 s; 0.195 s of 0.714 s at
   42 s) and its only consumer is the rendered-doubt span model (#23) —
   which on MLX gets probability 1.0 anyway (`_words_from_mlx`: "no score").
   Add a setting (default: keep behaviour; off = skip alignment), measure on
   the codeswitch eval before flipping the default. On the CUDA rung the same
   knob already has a measured ~2.7 % paired median cost (2026-09-29 audit).
3. **Deduplicate the language-detection mel pass.** `MlxEngine._language`
   computes log-mel for detection, then `mlx_whisper.transcribe` computes it
   again (detection 0.07–0.08 s per final). Cheapest safe variant: when
   partials ran this take, reuse the sticky language instead of re-detecting
   on the final (the daemon already resets it per take). Needs the same
   eval-gate as (2) — language conditioning is the app's raison d'être.
4. **Do not rewrite in Rust.** Revisit only if the product moves to
   always-on streaming (see §4.3) — and then add a native component, don't
   port the app.

Expected end state after (1)–(3): idle ~0 % CPU, a 10 s take decodes in
~0.23 s instead of 0.31 s, and the repo stays one testable Python codebase.

## 6. Appendix — commands run and raw numbers

Machine: Mac17,6, Apple M5 Max (18 cores), 128 GB, macOS 26.6 (25G72).
Fixtures: `say`-synthesised French (Amélie) and English (Albert) speech,
42.3 s / 44.8 s, cut to 2/5/10/30 s, 16 kHz mono s16 WAV — no personal audio.

```
# boot-to-ready stages (poetry run python, inline script)
PySide6.QtWidgets import 0.053s | tuparles.daemon import 0.135s |
hotkey+tray+ui 0.005s | QApplication() 0.056s | MlxEngine() 1.400s
TOTAL 1.649s   (second run: MlxEngine 1.058s)

# decode bench (bench_boot.py, n=3 each, median)
fr_2 2.0s -> 0.25s | fr_5 5.0s -> 0.27s | fr_10 10.0s -> 0.31s |
fr_30 30.0s -> 0.61s | fr 42.3s -> 0.70s | en_10 -> 0.26s |
en 44.8s -> 0.56s | en_30 -> 0.49s
PARTIAL fr_10: 0.227s, 0.226s
prepare_pcm 42s: 1.68 ms | trim_silence 30s: 0.35 ms (no trim, dense speech)
postprocess 48w: 0.276 ms | postprocess 450w: 2.665 ms

# cProfile fr_10 (0.315 s): _main_loop 0.150 | numpy.array 0.153 |
# add_word_timestamps 0.079 | detect_language 0.082 | apply 0.054
# cProfile fr (0.714 s): _main_loop 0.439/2win | numpy.array 0.219 |
# add_word_timestamps 0.195 (medfilt 0.043) | detect_language 0.073

# idle (live daemon, pid read-only)
cpu delta over 30 s: 1:08.58 -> 1:09.77 (1.19 s CPU = ~4 % of a core)
RSS 2.0 GB, footprint peak 3.5 GB
sample(94711, 3s): all threads parked (QEventLoop exec / cvwait)
osascript spawn ('System Events' frontmost probe): real 0.16s, user 0.02s,
sys 0.01s per call; _MacFocusWatcher loop = 0.2 s (hotkey.py:102)
```

Raw decode table also in `/tmp/tuparles-perf/results.json`; bench script at
`/tmp/tuparles-perf/bench_boot.py`.
