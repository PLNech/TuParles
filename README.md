# TuParles

[![CI](https://github.com/PLNech/TuParles/actions/workflows/ci.yml/badge.svg)](https://github.com/PLNech/TuParles/actions/workflows/ci.yml)
[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)

Local, private, push-to-talk dictation for people who code-switch entre le
français and English mid-sentence — and need their tech vocab (`max_tokens`,
KPIs, la contingence) to survive transcription.

Tap **Right Ctrl+Alt** → a small floating bubble appears with a live waveform
and the transcript streaming in as you speak → release (or tap again) → the
text lands in whatever window has focus. Everything runs on-device.

<p align="center">
  <img src=".github/bubble-recording.png" alt="Recording: live waveform, transcript streaming in, freshest words kept visible"/>
</p>

| Vue complète (toggle dans le menu) | Le perchoir |
|:---:|:---:|
| <img src=".github/bubble-full.png" alt="Full view: the whole take, word-wrapped, growing as you speak"/> | <img src=".github/tray-menu.png" alt="Tray menu: start/stop, copy last, history, settings, view toggle, about, quit"/> |

| Réglages › Langues | Réglages › Décodage | Réglages › Modèle |
|:---:|:---:|:---:|
| <img src=".github/settings-langues.png" alt="Settings, Languages page: searchable checklist of 100 languages, selected first"/> | <img src=".github/settings-decodage.png" alt="Settings, Decoding page: prefer-CPU toggle to leave the GPU free, live preview, pre-decode audio, quiet-take rescue"/> | <img src=".github/settings-modele.png" alt="Settings, Model page: the download ladder with sizes and honest one-liners, sha256-verified, custom-path override"/> |

*(screens rendered from the actual widgets by `scripts/readme_screens.py` —
regenerate with `QT_QPA_PLATFORM=offscreen poetry run python scripts/readme_screens.py`)*

## Features

- **Live transcript** — while you speak, the bubble previews a rolling
  audio window about once a second. By default the engine decodes the whole
  take again on stop. NVIDIA uses batched beam search on speech chunks. Apple
  Silicon uses MLX Whisper with a whole-take language vote and checks
  individual segments when they could need repair. Long takes can take
  several seconds to paste, especially when you switch languages. The live
  preview shows spoken punctuation, slashes and known mishears *as they'll
  land* ("slash impeccable" reads "/impeccable" while you speak), not the raw
  decoder words the final would then quietly fix.
  Preview audio copies stay bounded to that window even on long recordings,
  and starting a new take cannot revive the previous take's preview worker.
- **Picks up the mic you're actually wearing** — the mic list is read from
  the sound server (PipeWire/PulseAudio), not from PortAudio, which on a modern
  desktop can only see `pulse` and `default` and never enumerates a Bluetooth
  source at all. So your headset is in the list, under the name you know it by
  ("Bose QC Ultra 2 HP") rather than
  `alsa_input.pci-0000_00_1f.3-platform-sof_sdw.HiFi__hw_sofsoundwire_4__source`.
  Queried live, so a headset paired thirty seconds ago is already there; the
  chosen mic is stored by name, and a headset that walks out of range degrades
  to the system default instead of killing the take. On a bare-ALSA box or in
  CI, the old PortAudio list is still the fallback.
- **Trims the silence for you** — if you leave the mic keyed after the last
  word, the dead lead/tail is trimmed off before decode, so a forgotten-mic
  take doesn't pay to decode empty seconds. The win is biggest without a GPU
  (the CPU engines decode every silent second — a 30 s tail can halve a qwen
  decode). Conservative by design: it only ever trims the ends, keeps a margin,
  and hands the engine the whole take at the least doubt. On by default; toggle
  in *Réglages › Décodage* (*« Couper les silences en début/fin de prise »*).
- **Lifts a far-away mic (experimental, off by default)** — a meeting-room or
  laptop-array mic that records you at about -48 dBFS can get one automatic,
  linear boost (up to +36 dB, output clipped at 0.99) before decode. Turn it on
  in *Réglages › Décodage* (*« Micro lointain (gain automatique) »*). It checks
  level and signal-to-noise only: the audio must be quiet and stay over the
  noise floor for at least 0.3 s; normal audio is never touched. It does **not**
  tell speech from other sound, so a drifting fan, door slams or typing over a
  quiet room can be lifted too (up to about +30 dB in our tests); that is why it
  is off until it has been validated on real room recordings. A loud
  push-to-talk clack does not stop the lift; the clack itself is clipped, which
  does not hurt decoding. The silence trim judges speech on the lifted audio
  when it is on. See `docs/research/2026-10-20-far-field-gain.md`.
- **A bubble that tells you what's happening** — the waveform tracks your
  voice on a perceptual scale, so even quiet speech visibly moves the bars
  ("I hear you"); the bars are **green on GPU, blue on CPU**, so you always
  know which silicon is decoding (and a red flash for errors). That hue holds
  from first frame to last — while it decodes, a bright pulse sweeps across the
  bars ("I'm working"), and the take lands on a *brighter* flash of the **same**
  colour (so green only ever means GPU). By default the bubble shows your **live preview**
  as a **ribbon** that grows *wide* along the bottom edge before it ever adds a
  line. The freshest words stay bright and right-anchored. Older preview
  text wraps above them, up to a third of the screen by default. Tune
  « Largeur du bandeau » (0 = the discreet fixed pill), « Lignes du bandeau »
  and « Taille du texte » in *Réglages*, or switch to the one-line *minimal*
  pill. Drag the bubble while recording or processing to move it for that
  take. The **tray glyph** sits still at rest (zero icon updates, so the
  desktop shell never pays for it) and comes alive only during a take —
  livelier bars while recording, a travelling pulse while decoding, at 2 Hz, in
  the engine colour (toggle the animation off in *Réglages*). Optional soft **start tick**
  (*Réglages*, off by default) confirms recording has begun. A slow decode
  (past ~3 s) shows a quiet **`(Ns)` counter** so it reads as *working*, not
  frozen; and if a final is ever lost after a preview was shown, the bubble
  **never recants** — it holds the salvaged words in **amber** with a `Ctrl+V`
  hint (`Cmd+V` on Mac) because the preview was copied. If the GPU drops to
  CPU mid-session, a one-time note says so (the bars go green→blue anyway), and
  the **tray glyph stays a muted blue** the whole time you're on the CPU rung —
  even at rest — so a wedged GPU never hides behind a neutral idle icon.
  On multi-monitor,
  pick which screen the bubble uses in *Réglages* — pin it to a monitor
  (default: primary), follow the mouse, follow the active window (where your
  text lands; on Wayland, where the focused window isn't queryable, it falls
  back to the mouse's screen), or **mirror it on every screen** at once.
- **Code-switching first-class** — by default the model auto-detects among
  100 languages per take. In *Réglages* you can confine detection to your
  own set: one language forces it; several turns on **per-segment**
  detection, so the language is re-detected segment by segment and a
  mid-sentence switch from français to English survives intact ("can I
  switch to English" stays English, instead of becoming "peux-je changer en
  anglais"). No more random Cyrillic cameos when you mumble, either.
  When a noisy room keeps flipping whole takes into the other language
  (Whisper conditioned on the wrong language *translates* — it trained on
  translated subtitles), you can pin the decode structurally with
  `language_lock` in `settings.json`: `"fr"` or `"en"` forces the language
  for the take and the live preview on every engine, bypassing detection
  entirely. It is honoured only when it names one of your selected
  languages; empty (the default) stays auto.
- **The model ladder** — *Réglages › Modèle* picks which weights each rung
  loads, ported from the Android download picker: one honest line per model
  ("le plus rapide, le plus brouillon"), exact download size, and exactly one
  recommended default (large-v3-turbo MLX, the shipped one). Downloads land in
  `models/` only after their **sha256 matches the catalog** — a truncated or
  altered file is deleted, never activated. Selecting without downloading
  still works exactly as before (the HF repo id / whisper.cpp name is resolved
  by the engine itself); an absolute path field keeps the total override
  advanced users already had. The model loads at launch, so a switch takes
  effect after relaunching TuParles.
- **Fast delivery, X11 and Wayland** — takes are pasted into the focused window
  (Ctrl+V, or Ctrl+Shift+V in terminals): on X11 via xsel + xdotool, on Wayland
  (GNOME) via wl-copy + ydotool. Never typed — `xdotool type` remaps the keymap
  per off-layout character and storms gnome-shell into re-grabbing all its
  bindings (a desktop freeze), and ydotool assumes a US keymap; paste sidesteps
  both. Long/multi-line takes paste progressively so an editor keeps them
  rereadable. The clipboard is
  always set as backup — and *Réglages* can **preserve and restore** it around
  a take (off by default), so a dictation doesn't clobber what you'd copied. It
  only ever restores genuine text: an image or file list on the clipboard is
  left untouched rather than destroyed by a text-only write-back. Auto-paste is
  on by default and can be turned off in *Réglages › Écriture* (*« Coller
  automatiquement après la dictée »*): TuParles then only copies the transcript
  to the clipboard and sends no keystroke, so you paste it yourself.
- **Cleanup that knows its place** — spoken punctuation ("virgule",
  "point", "new line") in both languages, a personal lexicon for your
  jargon, and deterministic collapse of Whisper repetition loops. No AI
  rewriting: a visible mishear beats a confident wrong autocorrect.
- **Drive a REPL by voice** — say "slash" and get `/`, a path separator that
  glues like one: "slash compact" → `/compact`, "endpoint slash habits" →
  `endpoint/habits`, "code slash slash comment" → `code//comment`. A prefix
  mention keeps its space when the word after it is a known command or skill
  ("let's use slash impeccable" → `let's use /impeccable`, "la slash memory" →
  `la /memory`), while prose separators still glue ("day slash night" →
  `day/night`). Installed Claude Code commands and skills are discovered
  automatically; the ontology also fixes the spelling when the decoder splits or
  accents a name ("slash pré tiret compact" → `/pre-compact`), and
  `slash_commands` adds your own.
- **Voice macros (quick-chat)** — a short spoken trigger expands to a canned
  text: say "lgtm" and get your full review sign-off, "standup billing" and get
  a filled template. Triggers fire only on an exact whole-take match (never
  inside a sentence), and the pack is a hand-editable JSON file you own. Pick a
  **role** in onboarding (eng / product / design / marketing / strategy) and a
  curated built-in pack activates instantly — your own macros always take
  precedence. Everything you've got shows in `tuparles cheatsheet`. *(Radial
  activation still coming.)*
- **Le Carnet, the durable notepad** — a frameless glass sibling of the bubble,
  opened from the tray (*Carnet*). Click in it and dictate with the same
  shortcut: the text lands directly at your caret — no clipboard, no paste, one
  undo step per take — even if you click away while it decodes. Each carnet is
  a plain Markdown file (a default « Bloc » plus named documents), styled inline
  as you write (`**bold**` still shows its asterisks, dimmed, while the words
  are bold) with a « Lire » toggle for the rendered view. Autosaved; `Esc`
  buries it; notebook folder, opacity and always-on-top live in *Réglages ›
  Carnet*. See [the design note](docs/research/2026-12-20-carnet-design.md).
- **History & stats, local forever** — every take lands in SQLite with
  its telemetry (duration, decode time, words/min, detected language).
  `tuparles history "query"` searches it; `tuparles stats` shows your
  dictation profile (débit, decode speed, language mix).
- **Analytics dashboard, all on your box** — a tray *Analytics…* window
  with three views: *Ton usage* (which voice commands and syntax features
  you actually use, and which you've never discovered), *Ta voix* (a tag
  cloud + keyphrases over your dictation history), and *Ton code* (the
  cached codebase analysis that seeds the decoder). Feature usage is
  tracked **locally and opt-out** — nothing leaves the machine; toggle it
  off or wipe it in *Réglages › Vie privée*.
  Tabs load on demand in the background, so opening Analytics keeps the
  interface responsive; reopening it picks up fresh data.
- **PII firewall — minimize before persist** — what you dictate is always
  pasted verbatim, but the *stored* copy is cleaned first: secrets and
  checksum-validated identifiers (IBAN, n° de sécu, credit card, API keys)
  are masked with a `<KIND>` placeholder before they ever reach
  `history.db`. High-precision detection only, so it destroys ~zero real
  text; on by default, a toggle in *Réglages › Vie privée*. The
  analytics tag cloud also honours a frequency floor so a once-spoken name
  can be kept from surfacing. A *Pare-feu PII* editor adds your own terms
  in two tiers — **block** (masked, for confidential project/client names)
  and **alert** (surfaced, never auto-erased) — case- and accent-insensitive.
  A **dev-capture** toggle (off by default, *Réglages › Dev*) can
  save each take's *raw, unredacted* audio locally for replaying a fix — and
  while it's on, the tray shows a **steady red dot** so it never records you
  silently (`TUPARLES_DEV` overrides the toggle either way).

## Architecture

```
            hotkey (Right Ctrl + Right Alt · Mac: Right Option + Right Command)
                          │
   mic ── 16 kHz mono ────┤
    │                     ▼
    │              ┌─────────────┐   final: batched beam   ┌─────────────────────┐
    ├─ levels ───► │   daemon    │ ──────────────────────► │ faster-whisper      │
    │              │  (Python)   │ ◄────────────────────── │ large-v3-turbo fp16 │
    ▼              └─────────────┘   partials: ~1 Hz greedy │ (GPU, persistent)   │
 waveform              │      │                            └─────────────────────┘
  bubble UI ◄──────────┘      ├─► punctuation → lexicon → repeat-collapse
  (live transcript)           ├─► paste into focus (X11 xsel+xdotool · Wayland wl-copy+ydotool · macOS NSPasteboard+Cmd+V) + clipboard
                              └─► history + telemetry + usage events (SQLite)
```

- **Primary engine, NVIDIA**: [faster-whisper](https://github.com/SYSTRAN/faster-whisper)
  `large-v3-turbo` in float16, persistent on the GPU (~29x realtime
  measured on an RTX 4080). Finals go through the batched pipeline;
  partials are cheap greedy decodes of a sliding window. The CUDA wheels
  are an optional group (`poetry install --with cuda`); they have no macOS
  build.
- **Primary engine, Apple Silicon**: the same `large-v3-turbo` weights through
  [mlx-whisper](https://github.com/ml-explore/mlx-examples/tree/main/whisper)
  on Metal (`poetry install --with mlx`). The chord there is **Right Option +
  Right Command** (a built-in Mac keyboard has no right Control). TuParles
  writes to NSPasteboard and sends Cmd+V through Quartz when permitted.
  The fallbacks are UTF-8 `pbcopy` and System Events. If TuParles cannot confirm the destination or send
  the keystroke, the transcript stays on the clipboard. Accessibility
  permission is required for the chord and automatic paste. Missing grants or
  tools are probed at boot and called out with a native notification, the
  bubble and the log (`readiness:`); *Réglages › Dev › Diagnostic de la
  dictée* re-tests access live and offers **Demander les autorisations…**
  (which opens the exact System Settings pane even after a Deny).
  Spotlight finds it after `bash scripts/install_macos_app.sh`
  (writes `/Applications/TuParles.app`). See
  `docs/research/2026-10-28-mlx-apple-silicon.md`.
  For timing, look for `stop_to_delivery` on a delivered take in
  `~/Library/Logs/TuParles/daemon.log`. It runs from the stop toggle through
  the paste attempt, including queue time. The matching `deliver:` entry
  separates clipboard writing from key dispatch. The destination app may paint
  later. See the [Mac benchmarks and hardware recommendations](docs/research/2026-12-18-dictation-latency.md).
- **Experimental incremental decoding on Apple Silicon**: with the MLX
  engine active, turn on *« Décodage incrémental sur Mac (expérimental) »*
  in *Réglages › Décodage*. It takes effect on the next take and uses the
  live MLX preview loop. No separate preview setting is needed. The engine
  runs full-quality decodes of passages bounded by pauses while you speak, then
  decodes the remaining audio when you stop. Short takes, takes without a
  suitable pause, and takes whose audio or settings cannot be matched fall
  back to a whole-take decode. So do takes that use context from the previous
  dictation. Phrase boundaries can change the wording compared with a
  whole-take decode. The option is off by default. See the
  [method and measurements](docs/research/2026-12-18-incremental.md).
- **CPU fallback**: used automatically when no GPU answers. Two rungs, chosen
  by what's installed:
  - [whisper.cpp](https://github.com/ggml-org/whisper.cpp) via
    [pywhispercpp](https://github.com/abdeladim-s/pywhispercpp) — *preferred*
    when present (`poetry install --with whispercpp`). It takes an
    `initial_prompt`, so the personal glossary + carryover context bias the CPU
    decode exactly as they do on the GPU — the bias qwen structurally can't take.
    And ggml's runtime SIMD dispatch makes one source run on no-AVX2 x86 and ARM
    NEON, so the same rung serves a Pi-class home host
    (`docs/research/2026-06-28-stt-host-decision.md`). Model via
    *Réglages › Modèle* (`whispercpp_model`, `base` default).
  - [Qwen3-ASR-0.6B](https://huggingface.co/Qwen/Qwen3-ASR-0.6B) via
    [antirez/qwen-asr](https://github.com/antirez/qwen-asr), a pure-C engine
    (OpenBLAS) — the deeper fallback when whisper.cpp isn't installed.
- **CPU live partials**: qwen can't stream, so the preview text on a CPU
  session comes from a separate small whisper on CPU (`base` by default,
  greedy, bounded window) — faster-whisper's CT2 CPU backend, no CUDA. The
  qwen final decode still rules; partials just paint provisional text as you
  speak. Opt-out in *Réglages* (« Aperçu en direct sur CPU ») on a low-power
  box, where the bubble falls back to waveform-only.
- **Lend the card back**: *Réglages › Décodage › « Préférer le CPU »* keeps
  dictation off the GPU entirely, for when someone else wants it — training a
  model, a game, a render. It is a choice, not a fallback, and the difference
  matters: with it on the CUDA engine is never *constructed*, so no context and
  no VRAM, rather than allocating and then standing down. Set before launch,
  TuParles holds **0 MiB** and never even maps `libcudart`; toggled mid-session
  it returns the ~2.3 GB of model weights from the next take, leaving ~190 MB of
  CUDA context that only a restart can reclaim. `tuparles transcribe` honours it
  too on `--device auto`, while an explicit `--device cuda` still wins. The
  trade-off is stated plainly in the dialog: slower, and the CPU rung can't
  follow code-switching segment by segment.
- **Battery-aware** (on by default): *Réglages › Décodage › « Économiser la
  batterie (CPU sur batterie) »*. While the laptop is discharging, the engine
  behaves exactly as if « Préférer le CPU » were ticked (no CUDA engine, CPU
  decode, blue tray) and goes back to the GPU on mains. It is checked again at
  every take, with no restart. The power source is read from
  `/sys/class/power_supply` (cached 5 s). The machine's own battery decides: if
  it reports *Discharging*, that's "on battery", even when a weak USB-C charger
  or dock reports itself online. A desktop with no battery, or a box where that
  tree can't be read, keeps the GPU. Unplugging switches at the next take, but
  mains must hold steady for 30 s before the GPU comes back, so a flaky charger
  can't bounce every take through a ~1.6 s CUDA rebuild. That holds while
  takes are under 5 min apart. After 5 min or more without a take, the next
  reading is trusted at once, so the first take after a long idle on mains is
  back on the GPU. `tuparles transcribe --device auto`
  follows it too.
  With GPU idle unload on (the default), the switch also ends the GPU child
  process, so no CUDA context lingers; a daemon started on battery never
  touches CUDA.
- **GPU idle unload** (`gpu_idle_unload_s`, 60 s by default, 0 = keep resident):
  the CUDA engine runs in a small child process (`gpu_worker`); after a minute
  without a GPU decode the child exits, which is the one release the driver
  cannot refuse — VRAM, CUDA context and every `/dev/nvidia*` fd go with it
  (an in-process unload frees only the VRAM and leaves the card awake). The
  next take respawns it in the background while you speak (≈ 2 s; the final
  decode waits for it, never silently drops to CPU). Pair it with
  `sudo prime-select on-demand` on a hybrid laptop so the dGPU can sleep
  between dictations. If the card still reads `active` in
  `/sys/bus/pci/devices/<gpu>/power/runtime_status`, something else holds it:
  `lsof /dev/nvidia0` names it (a Wayland compositor, a browser).
- **Self-healing GPU**: if the CUDA context dies mid-session — a laptop
  suspend/resume is the classic culprit, leaving `nvidia-smi` happy but
  CUDA unusable — the engine rebuilds the context on the next take, and
  only drops to the CPU fallback if that also fails. A take never silently
  yields nothing.

## Mobile (in rebuild)

TuParles runs on Android too — the same privacy story, on the phone in your
pocket. The privacy invariant is exact: **your voice, recordings, and notes
never leave the device.** The one thing that crosses the network is *inbound
only* — downloading a speech model from huggingface.co so the app need not ship
hundreds of megabytes. Nothing about you is ever uploaded. As of 2026-07 the app
is a **fresh Kotlin/Compose rebuild**, shipped in phases:

- **Phase A — the dictaphone**: a single-activity Compose app that records to a
  foreground service (a take survives screen-off / app-switch), keeps every note
  in a Room database (date + duration), and shares a note's WAV out via the
  system share sheet. Hilt DI, minSdk 26.
- **Phase B — on-device STT**: the vendored native whisper.cpp engine
  (`android/whisper`) behind the `TranscriptionEngine` interface decodes a note
  after recording, `language=auto`, `-O3` native build.
- **Lean APK + first-run model download (#13)**: the app installs at **~25 MB
  and ships no model**. On first run it records straightaway; a dismissible card
  offers the bench-recommended default (`small`, ~465 Mo) or the full picker in
  *Réglages → Modèles* — five rungs on a speed↔quality ladder, each with its size
  shown before you commit (no silent large downloads). A model is verified by
  sha256 **before** it is ever activated, then any notes that were waiting decode
  automatically. Downloads use the system `DownloadManager` (resumable, survives
  process death). **Offline behavior**: with no model, the app is a pure
  dictaphone — recording is never blocked; notes sit as *en attente d'un modèle*
  and decode once one is present. Everything after the download runs on-device.
- **Phase C — search**: Room FTS over transcripts.
- **Rolling committed transcript**: for a long note, the transcript is built *as
  you speak* rather than in one all-or-nothing decode after stop. Completed,
  silence-bounded segments decode and persist the instant they land, so what you
  watch settle is what you keep — a phone that dies mid-recording still keeps every
  committed segment. Under the growing settled text runs the dim italic tail preview
  (the last unsettled seconds), so *settled vs provisional* reads from the
  typography, never a colour. On stop only the remainder is decoded, never the whole
  take again. It's on by default, with a *Réglages → Transcription en continu*
  toggle that restores the single post-hoc decode; with no model, recording is never
  blocked — the note waits for one exactly as before.

Build, architecture, and install notes are in
[`android/README.md`](android/README.md); the design decision in
[`docs/research/2026-07-17-android-dictaphone-rebuild-design.md`](docs/research/2026-07-17-android-dictaphone-rebuild-design.md).

### The POC it replaces

The first Android proof-of-concept (Chaquopy-embedded CPython + whisper.cpp)
validated the full loop **mic → native whisper.cpp → embedded `postprocess()` →
text** on a Fairphone 6, and is preserved in the git tag
[`android-poc-0.1`](https://github.com/PLNech/TuParles/releases/tag/android-poc-0.1)
(~212 MB, model bundled). It proved two things that carry into Phase B: the
native build **must** be `-O3` (a debug `ggml` build is ~50× slower), and
whisper's language **must** be `auto` (a hardcoded `"en"` silently translated
French to English). Its Chaquopy embed was perfect for validating the engine
and nothing else — so the app itself is a clean-slate Kotlin rebuild, while the
`whisper` module (fixed CMake + JNI) is kept as-is for Phase B.

Epic: [#2](https://github.com/PLNech/TuParles/issues/2). The embed-vs-port
research fan-out lives in `docs/research/2026-06-27-android-*`.

## Install

One-liner (Linux — apt / pacman / dnf / zypper, X11; needs git + poetry.
Wayland adds one step, below):

```bash
curl -fsSL https://github.com/PLNech/TuParles/releases/latest/download/install.sh | bash
```

This pulls the repo, installs system + Python deps (mapping package names to
your distro), builds the CPU fallback engine, downloads the model weights, and
registers TuParles in your desktop's app launcher.

<details>
<summary>Manual setup</summary>

```bash
# system deps — pick your distro:
sudo apt install libopenblas-dev xdotool xsel libportaudio2 ffmpeg   # Debian/Ubuntu
sudo pacman -S --needed openblas xdotool xsel portaudio ffmpeg       # Arch
sudo dnf install openblas-devel xdotool xsel portaudio ffmpeg        # Fedora

git clone https://github.com/PLNech/TuParles && cd TuParles
# Linux: CUDA wheels + Wayland chord. On a Mac, `poetry install --with mlx`.
poetry install --with cuda --with wayland
git clone --depth 1 https://github.com/antirez/qwen-asr vendor/qwen-asr
make -C vendor/qwen-asr blas
# model weights: see install.sh for the five Qwen files to fetch into models/
#   (the whisper.cpp / MLX rungs: Réglages › Modèle downloads and
#   sha256-verifies them from inside the app)
cp vocab.example.txt vocab.txt           # then add your own names/jargon
bash scripts/install_desktop.sh          # Linux launcher (optional)
bash scripts/install_macos_app.sh        # macOS: /Applications/TuParles.app
poetry run tuparles
```

</details>

GPU (any recent NVIDIA card) is detected automatically and used for the
primary faster-whisper engine; without one, the C fallback engine
transcribes on CPU.

### Wayland

Same install, then this once — and log out and back in afterwards:

```bash
bash scripts/setup_wayland.sh   # input group · uinput rule · wl-clipboard/ydotool · daemon · GNOME extension
```

It adapts to your ydotool: Ubuntu's daemon-less 0.1.8 needs nothing more, while
modern ydotool (≥1.0, Arch/Fedora) gets a `ydotoold` **user service** + socket
env so delivery can inject keys. On GNOME it also installs a focus-window
extension for terminal paste detection (Ctrl+Shift+V); other compositors
(KDE, etc.) detect terminals by window title and otherwise fall back to Ctrl+V.

The daemon renders the bubble through **XWayland** on a Wayland session
(`QT_QPA_PLATFORM=xcb`, set automatically): native Wayland compositors ignore
a client's request to place itself, so the frameless bubble would otherwise be
centred and unable to pin to all desktops. The X11 path also works under
XWayland. If you force native Wayland (`QT_QPA_PLATFORM=wayland`), the daemon
still runs but the compositor controls the bubble's position and stickiness.

### Run as a background service

Rather than launching it by hand, let systemd run TuParles as a *user* service:
it comes up with your graphical session (X11 or Wayland), stops at logout,
returns at the next login, restarts if it crashes, and logs to the journal.

```bash
tuparles service install          # writes ~/.config/systemd/user/tuparles.service — starts nothing
tuparles service install --now    # …and enable + start it (every session from now on)
tuparles service install --enable # …or enable it from the next login only
tuparles service status           # systemctl --user status tuparles
tuparles service logs             # journalctl --user -u tuparles -f
tuparles service uninstall        # disable --now, then remove the unit if you never edited it
```

Plain systemd works just as well: `systemctl --user enable --now tuparles`,
`systemctl --user disable --now tuparles`, `journalctl --user -u tuparles -f`.

- **Install is install-only.** The daemon takes the microphone and the global
  hotkey, so nothing starts until you say `--now` (or `--enable`).
- **Your edits are safe.** If a `tuparles.service` already exists and differs,
  it is left alone and the fresh one is written beside it as
  `tuparles.service.new` for you to compare. `uninstall` only deletes a unit
  that is still exactly what it would render.
- **Battery:** the service is the normal daemon, so `battery_aware` and
  « Préférer le CPU » still decide: on battery it decodes on CPU and never
  touches the GPU. The unit itself sets nothing about the engine.
- **Quit stays quit.** Quitting from the tray exits cleanly and systemd leaves
  it stopped until the next login; only a crash restarts it (5 tries in 2 min,
  then it gives up). Starting a second copy from the app launcher is harmless:
  the single-instance lock makes it step aside.
- **Session environment.** GNOME and KDE hand `DISPLAY`, `WAYLAND_DISPLAY`,
  `XAUTHORITY` and `XDG_SESSION_TYPE` to the systemd user manager at login. A
  bare X11 session (`~/.xsession`, `startx`) may do neither. Without the
  display variables the unit refuses to start, with a journal line saying so;
  without `graphical-session.target` it never autostarts. Put both in your
  session start-up script:
  `systemctl --user import-environment DISPLAY WAYLAND_DISPLAY XAUTHORITY XDG_SESSION_TYPE`
  then `systemctl --user start tuparles`.
- Wayland: after `setup_wayland.sh` added you to the `input` group, log out of
  *every* session (or reboot) once. The user manager keeps the groups it
  started with, so a service started before that can't read the hotkey.

### Compatibility & troubleshooting

TuParles probes what your box can do at boot and logs a one-line capability
report (`tuparles diag` prints it any time). **`tuparles doctor`** verifies the
install itself — bundle, boot-script paths, TCC grants, login item, recent
crash reports, and on Linux the mic (muted, volume 0, card on the `pro-audio`
profile; add `--listen` to check a real signal arrives) — the "the app doesn't start and nothing explains why" checklist
in one command. A macOS launch without a terminal (login item, Finder) writes
its boot story and any death to `~/Library/Logs/TuParles/daemon.log`; start
there when the tray icon is missing. For the full picture — a per-setup
tool matrix, the X11/Wayland fallback chains, and fixes by symptom (nothing
pastes, accented-take freeze, queued take in the wrong window) — see
**[docs/CROSS_ENV.md](docs/CROSS_ENV.md)**. Accents that paste as `√†`
instead of `à` mean the app is running without a UTF-8 locale — current
builds force one at boot, and `tuparles doctor` prints the effective
`locale` row. Hitting a bug? `tuparles report "summary"` opens an issue
pre-filled with your environment + capability line.

## Personal glossary

Copy `vocab.example.txt` to `vocab.txt` and put your recurring names and
jargon there — it biases decoding toward your vocabulary. The file stays
local (gitignored), like everything you dictate.

Better: let your own dictations grow it. `tuparles vocab suggest` mines
your history for recurring technical tokens and proper nouns;
`tuparles vocab review` walks you through them one by one (oui/non) and
appends the keepers. You approve every word — suggestions never auto-apply,
because a glossary that grows on its own is just autocorrect with extra
steps. Changes take effect on the next take, no restart.

Your glossary rides first, and a **curated tech lexicon** fills what's left
of the prompt budget: a versioned list of 326 tech terms (AI labs, companies,
products, dev jargon, French tech) that ships with the app and fixes the
shared mishears — "Algolier" → Algolia, "GORUCK" → Grok, "Huggie Place" →
Hugging Face. It's bias-only (it nudges decoding, it never rewrites your
text) and on by default; untick `tech_lexicon` in `settings.json` to turn it
off. Contributions welcome at
[`data/lexicon/tech_lexicon.json`](data/lexicon/tech_lexicon.json) — see
[docs/research/2026-11-13-tech-lexicon-config-as-code.md](docs/research/2026-11-13-tech-lexicon-config-as-code.md)
for how the list is curated and reseeded.

## CLI

```bash
tuparles                  # start the daemon (or launch from your app launcher)
tuparles transcribe FILE… # batch-transcribe audio/video → FILE-transcript.{txt,json}
tuparles history          # last 20 takes
tuparles history "tokens" # search your dictations
tuparles stats            # local telemetry: takes, débit, decode speed, language mix
tuparles vocab suggest    # mine your history for glossary candidates
tuparles vocab review     # accept/reject them interactively
tuparles report "bug…"    # open a prefilled GitHub issue (no account data sent)
tuparles diag             # this box's capability report (paste into a bug report)
tuparles service install  # background service (systemd user unit); --now to start it
tuparles update           # check GitHub for a newer release (no token)
tuparles whatsnew         # the latest changelog section
tuparles cheatsheet       # every voice command & syntax phrase (searchable)
tuparles cheatsheet quote # …filtered (accent/case-insensitive)
                          # …or just dictate "que peux-tu faire ?" hands-free
tuparles onboarding       # « Comment tu parles ? » — personalize (text view)
tuparles onboarding --replay  # …re-run it even once configured
```

Everything lives in `~/.local/share/tuparles/history.db` and
`~/.config/tuparles/settings.json` — yours, on disk, never synced anywhere.

### Transcribe files

The same engine that powers push-to-talk also transcribes files offline — a
Zoom recording, a voice memo, anything ffmpeg can read (m4a, mp3, wav, even a
video's audio track):

```bash
tuparles transcribe meeting.m4a          # → meeting-transcript.txt (next to it)
tuparles transcribe a.m4a b.m4a          # several at once, one model load
tuparles transcribe --device cpu talk.wav   # force CPU (battery-friendly)
tuparles transcribe --model medium x.m4a     # heavier model for a kept transcript
tuparles transcribe --turn-gap 0 x.m4a       # disable turn seams (one block per segment)
tuparles transcribe --no-json x.m4a          # skip the JSON sidecar (txt only)
tuparles transcribe --no-silence-gate x.wav  # decode even a file with no speech detected
tuparles transcribe --no-repetition-guard x.wav  # keep a decode loop as decoded
```

Each file becomes a sibling `<name>-transcript.txt` of `[mm:ss] text` lines,
so you can skim and jump to a moment. It uses the RTX 4080 when one answers and
falls back to a CPU model otherwise (never GPU-or-nothing), decodes batched with
VAD (a 30-minute recording in a couple of minutes on the GPU), and follows your
language selection so a code-switched meeting stays code-switched. The transcript
is **faithful**: known-mishear fixes from your lexicon, but no spoken-punctuation
rewriting or command parsing — a meeting is not a dictation. An existing
transcript is never overwritten without `--force`. Like everything else, the
audio never leaves your box.

**Turn seams.** Whisper often fuses several speakers' turns into one unbroken
paragraph, which reads (to a human or an LLM) as a single person's train of
thought — and once cost a real quote its true author. So a silence longer than
`--turn-gap` seconds (default 1.2, a conversational hand-off beat; intra-sentence
pauses rarely exceed ~1 s) splits the block and marks the new turn with a visible
`— ` at its own `[mm:ss]`. This is not diarization — no names, no speaker
identity — just a boundary you can see, so fused turns stop reading as one voice.
It's a setting (smart default on): `--turn-gap 0` turns it off, or set
`turn_gap_s` in your config.

**JSON sidecar.** Alongside the `.txt`, each file also gets a
`<name>-transcript.json` (schema v1) carrying what the human transcript throws
away: per-word probabilities, per-segment QC (`avg_logprob`, `no_speech_prob`,
`compression_ratio`), a computed `words_per_s` and a `low_confidence` flag, and
the turn-seam boundaries — at the **same block granularity** as the txt, so the
two files tell one story. It invents nothing (`null` where the decode was
silent) and reserves a `speakers` placeholder for future diarization. Handy for
`jq`, a QA pass, or any downstream tooling:

```json
{ "schema_version": 1, "source": "meeting.m4a", "duration_s": 1693.2,
  "model": "small", "device": "cpu", "language": "fr", "speakers": null,
  "messages": [ { "start": 0.0, "end": 12.3, "content": "…",
    "annotations": { "turn_seam": false, "avg_logprob": -0.31,
      "low_confidence": false, "words": [ { "w": "mot", "s": 0.0, "e": 0.4,
      "p": 0.97 } ] } } ] }
```

Default on; `--no-json` (or `transcribe_json: false` in your config) skips it.

**Near-silence.** Whisper fed a file with no speech can invent a language and
loop one phrase for the whole file (#54). Two guards, both settings (default
on), each with its own bypass flag:

- **Silence gate** (`silence_gate`, bypass: `--no-silence-gate`). A file is
  skipped only when the decoder's own VAD finds no speech AND the audio has no
  energy structure (under 160 ms of frames 6 dB over the noise floor). Either
  one alone means it is decoded. A skipped file prints « Aucune parole
  détectée », the model is not loaded for it, and both sidecars still get
  written: the txt says `# aucune parole détectée`, the JSON has
  `"messages": []`, `"language": null` and a `no_speech` object with the
  reason and the measured levels.
- **Loop guard** (`repetition_guard`, bypass: `--no-repetition-guard`). A
  phrase repeated verbatim **8 or more times in a row, over 16 or more
  words**, is cut to one copy. A visible `[…×N]` marks the cut in the txt,
  right after the surviving copy, and anything said after the loop stays. The
  JSON carries `repetition: {phrase, copies}` on that message and
  `truncated_repetition: true` at the top. Ordinary emphasis repeats are left
  alone: a phrase said four times, a PIN read as "one two" six times, "zero"
  twelve times.

Caveats, plainly: the reported loop **did not reproduce** on synthetic audio
(the decoder's VAD already returned nothing on every near-silent test file),
so these are guards, not a confirmed fix. Every threshold comes from
**synthetic signals only**, with no real-recording eval yet. The **silero-vad
package tier is untested here**: only the silero model bundled inside
faster-whisper was run.
