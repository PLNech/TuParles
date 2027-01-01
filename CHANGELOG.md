# Changelog

## 0.9.0 — 2027-01-01 · a quiet voice keeps its language

### Fixed
- **A soft-spoken English take no longer turns into French halfway through.**
  On a quiet, French-accented take the language detector can read English as
  French at 0.65-0.83. Two borderline preview readings used to flip the sticky
  tracker to French, and a weak final tail vote (0.658) then overrode the
  English the tracker had locked from the tail's own previews (0.96). Whisper
  conditioned on the wrong language translates instead of transcribing, so the
  rest of the take landed in fluent French. Changing an established language
  now needs a 0.85 switch bar: two consecutive readings for the sticky tracker,
  a contradicting final vote, the mixed-take flag, and per-segment repair.
  Design note:
  [docs/research/2027-01-01-quiet-voice-language-switch.md](docs/research/2027-01-01-quiet-voice-language-switch.md).
- **A short mixed-language take keeps both languages on the whole-take path.**
  Under 30 s the take had one vote window, so the mixed-take flag was always
  false and the dominant language could drop or translate the other
  language's clauses. MLX now checks pause-delimited chunks at the 0.85 bar
  and, when two confident languages appear, decodes each run in its own
  language and stitches the timings. Incremental commits keep the fast
  group-level decode.
- **The language decision votes at several scales and gets an acoustic second
  opinion.** The full decode votes across 30 s, 10 s and 4 s windows; scales
  that disagree drop below the conditioning floor instead of forcing a
  token. When the decode's mean word probability is below 0.80, the other
  selected language(s) are decoded and the more confident transcript wins
  (it also corrects the sticky tracker, so later previews and groups follow
  the correction). On the 2027-01-01 take a fresh no-tracker decode now
  returns English at 0.90 confidence instead of French.
  `Transcription.confidence` carries the measured score.

### Infra
- **Synthetic language-robustness eval** (`scripts/eval_language_robustness.py`):
  Piper-rendered EN / FR / switch / quiet-tail clips scored by per-language
  anchor retention on the full and incremental paths, with a `--strict`
  gate. Portable checks and a 50-timeline switch property sweep run in CI;
  the real-model run is the opt-in `mlx` test. Baseline:
  [docs/research/data/2027-01-01-language-robustness.json](docs/research/data/2027-01-01-language-robustness.json).

## 0.8.2 — 2026-12-22 · the slash keeps its space

### Fixed
- **Spoken slash commands keep the space before them.** A prefix mention
  ("let's use slash impeccable", "la slash memory") now lands with its space
  intact (`let's use /impeccable`, `la /memory`) when the token on the right is
  a known command or skill; prose separators still glue ("day slash night" →
  `day/night`, "qualité slash prix" → `qualité/prix`). The decision is a token
  lookup on the right-hand side, never a language or verb rule, so it behaves
  the same across languages. Installed Claude Code commands and skills under
  `~/.claude` (or `$CLAUDE_CONFIG_DIR`) join the command ontology automatically
  (`slash_discover_commands: false` pauses discovery; `slash_commands` extends
  it by hand). Design note:
  [docs/research/2026-06-28-spoken-slash-commands.md](docs/research/2026-06-28-spoken-slash-commands.md).

## 0.8.1 — 2026-12-21 · the GPU comes back

### Added
- **A desktop notification when the GPU is wanted but not used.** If the CUDA
  card is absent or dead while you have not chosen CPU (no « Préférer le CPU »,
  no battery saving), TuParles now says so with a system notification
  (`notify-send` on Linux, a native notification on macOS) at startup or on the
  first CPU take, repeats at most once an hour while it lasts, and sends a
  « GPU de retour » note when the card is back. A deliberate CPU session never
  warns. It follows the `backend_toast` setting.

### Fixed
- **A GPU that was absent at launch no longer pins the daemon to CPU until a
  restart.** When the CUDA engine could not be built at startup (hybrid laptop
  in `prime-select intel`, nvidia driver not loaded yet), `load_engine` handed
  back a bare CPU engine with no way back: one daemon sat on CPU for 2.9 days
  after the card became available. `ResilientEngine` now survives the failed
  start on CPU and, on later takes, retries the GPU once the kernel driver is
  loaded (a `/proc` read, no CUDA touched), at most once a minute. A box with
  no GPU pays nothing.
- **Every GPU failure is retried, not just the one at startup.** A context
  that died after a suspend and could not be rebuilt used to pin the session to
  CPU for good. The engine now looks again on later takes (driver loaded, at
  most once a minute) and returns to the GPU on its own.
## 0.8.0 — 2026-12-21 · le Carnet

### Added
- **Le Carnet: a durable notepad beside the bubble.** Open it from the tray
  (*Carnet*). Click in it and dictate with the same shortcut: when the Carnet
  holds focus, the take is inserted straight into the document at the caret
  captured at take-start — no clipboard, no paste, one undo step per take —
  even if you click elsewhere while a slow take decodes. Selecting text before
  speaking replaces it, as typing would. The bubble still previews above.
  Each carnet is a plain Markdown `.md` file in a notebook folder (default
  `~/.local/share/tuparles/carnet`, overridable in *Réglages › Carnet*), with
  a default « Bloc » plus named documents (title edited in place, autosaved).
  The writing surface styles Markdown inline: markers stay visible but dimmed
  while the words they wrap are already styled (bold, headings, inline code,
  lists, links); underscore emphasis is left alone so `snake_case` survives.
  A « Lire » toggle shows the fully rendered document. Frameless dark glass in
  the bubble's palette, draggable by the header, resizable, geometry
  remembered, `Esc` buries it (saved), restores on launch if it was open.
  Always-on-top by default; background opacity 75–100 % (default 93 %), body
  text always opaque. Landing takes still go through `history.db`. Summoning
  is the tray entry for now — no second global shortcut yet. Design record:
  [docs/research/2026-12-20-carnet-design.md](docs/research/2026-12-20-carnet-design.md).
- **Auto-paste is a setting.** *Réglages › Écriture › « Coller automatiquement
  après la dictée »* (on by default), backed by `auto_paste` in
  `settings.json`. Off copies the transcript to the clipboard and sends no
  paste keystroke — no clipboard snapshot/restore either, since the clipboard
  is then the delivery.
- **« Demander les autorisations… » in the tray's Autorisations menu.** It
  re-runs the macOS prompts (Input Monitoring, microphone, Accessibility) and,
  for a grant already denied — which macOS will not prompt for again — opens
  the exact System Settings pane instead, so a reflex Deny stays recoverable
  without editing settings by hand.
- **Readiness probe and visible setup warnings.** At boot the daemon now
  probes live permissions + `capability.probe()` (`readiness.py`), logs
  `readiness:`, and surfaces each blocking gap with its exact fix through a
  native macOS notification and the bubble — not only the tray tooltip, which
  a menu-bar manager can hide. *Réglages › Dev* gets a live **Diagnostic de
  la dictée** panel (Revérifier, Demander les autorisations…, Copier le
  rapport). `tuparles doctor` now verifies the bundle's `codesign` seal and
  stable TCC requirement, and stops presenting the terminal process's grants
  as the app's.
- Added opt-in **incremental decoding on Apple Silicon** in *Réglages ›
  Décodage*. MLX decodes passages between pauses while recording and finishes
  the remaining audio on stop. Pause detection adapts to room noise and
  checks for speech on both sides. It uses a whole-take decode when it cannot
  safely reuse those passages or needs to confirm an edit command.
  See the [method and measurements](docs/research/2026-12-18-incremental.md).
- MLX skips redundant segment checks when the language vote is unmixed
  and the model covers the selected languages. Preview and final decodes
  each prepare their input once. CUDA gets fresh VAD options on every take.
- The multiline ribbon now shows elapsed seconds and the recovery shortcut
  (`Cmd+V` on Mac). Drag it while recording or processing to move it for that
  take. Waveform repaints reuse the measured layout.
- On Mac, paste uses NSPasteboard, native focus checks and a single Quartz
  Cmd+V tap when permitted. The fallbacks are UTF-8 `pbcopy` and System Events.
  If the destination cannot be confirmed, the transcript stays on the clipboard.
  Timing logs separate the clipboard write from key dispatch.
- Delivery logs include queue and total stop-to-delivery time. A busy or
  read-only history database can drop a usage event without interrupting
  dictation. See the [measurements](docs/research/2026-12-18-dictation-latency.md).

### Fixed
- **A failed macOS paste logs the real reason.** The System Events fallback
  now surfaces `osascript`'s stderr (missing Accessibility, target no longer
  frontmost) instead of a truncated `CalledProcessError` repr that hid the
  cause.
- **The macOS installer now signs the finished bundle with a stable TCC
  identity.** It used to run `codesign` before writing `Info.plist`,
  `tuparles-boot.py` and the icon, so the seal was invalid
  (`codesign --verify`: "a sealed resource is missing or invalid"), and its
  adhoc signature's designated requirement was just the binary's cdhash. When
  the binary changed, TCC kept the old grant (`Failed to match existing code
  requirement … cdhash H"…"`) while System Settings still showed Accessibility
  on — so paste silently fell back to the clipboard. Signing last and pinning
  `designated => identifier "pl.nech.tuparles"` makes the grant survive
  rebuilds. Existing installs must remove and re-add TuParles in Accessibility
  once after reinstalling.
- **Tray « Redémarrer » works from the macOS app bundle.** The bundle's
  embedded-Python stub leaves `sys.argv[0]` empty, so restarting raised
  `ValueError: execv() arg 2 first element cannot be empty` and the daemon
  kept running the old code. When `argv[0]` is missing, restart now resolves
  the real bundle executable (`_NSGetExecutablePath`, falling back to
  `sys.executable`); CLI launches are unchanged.

## 0.7.1 — 2026-12-18 · the GPU really lets go

### Changed
- **GPU idle unload now ends a child process instead of dropping the model.**
  Measured on the RTX 4080: dropping the model in-process freed the VRAM
  (2.3 GB → 215 MiB) but left the CUDA context and 21 `/dev/nvidia*` fds, so
  the dGPU could never power down (ctranslate2 links its CUDA runtime
  statically, so there is no `cudaDeviceReset` to call). With
  `gpu_idle_unload_s` > 0 (default 60) the CUDA engine now lives in
  `gpu_worker` and the daemon holds only a pipe: after the idle delay the child
  exits and the daemon holds **0** nvidia fds, 0 compute apps, 14 MiB VRAM.
  The next take respawns it while you speak (reload ≈ 1.8 s, final decode
  ≈ 0.9 s). `gpu_idle_unload_s = 0` keeps the old resident in-process engine.
  The same release now also frees the card for « Préférer le CPU » and
  battery mode — the old "leftover ~190 MB context" caveat is gone.
  Caveat, verified on the dev laptop: the card only reaches D3 if nothing else
  holds it. Under Wayland `gnome-shell` kept `/dev/nvidia*` open and the PCI
  usage count at 1, so the card stayed `active` even with TuParles fully
  released. `lsof /dev/nvidia0` tells you who.

### Fixed
- `test_prune_evicts_oldest_past_budget` was a coin-flip: five takes written
  inside one filesystem tick tie on mtime, so "oldest" was arbitrary.

## 0.7.0 — 2026-12-18 · the mic tells you, the GPU naps

### Added
- **Dead-mic detection.** A mic that delivers digital silence used to look exactly
  like a user who mumbled: the take decoded to '' and the bubble said « Je n'ai
  pas bien saisi », while the tray stayed blue and animated. Now an empty take
  whose audio is digital zero (peak ≤ 2 LSB) says « Micro muet : aucun signal »,
  a near-silent one says « Micro presque muet — monte le gain », and the journal
  lists the likely causes with the exact fix command (`pactl set-card-profile …`,
  unmute, volume at 0 %, unplugged port). The field case: a soundwire card stuck
  on the `pro-audio` profile, whose raw inputs read all zeros. We name the fix,
  never run it. Setting `mic_watch` (Réglages, on by default).
- **`tuparles doctor` checks the mic** (Linux, via pactl, read-only) and
  `tuparles doctor --listen` opens it for 1.5 s and reports the real signal.
- **GPU idle unload** (`gpu_idle_unload_s`, default 60, 0 = keep resident). After a
  minute with no GPU decode the CUDA engine is dropped; arming the next take
  reloads it in the background while you speak, and the final decode waits for
  it rather than falling to CPU. Meant for hybrid laptops on prime *on-demand*.
  Caveat: whether the dGPU then reaches D3 depends on the CUDA primary context
  actually being released — check `nvidia-smi` / `runtime_status` after a minute.

### Changed
- **The whisper.cpp CPU rung now defaults to `small` (was `base`).** Measured on a
  20 s FR/EN code-switch clip, 20-thread CPU: `base` 0.09× real time but mangles
  technical words (« au nâgle », « capillet », « poule requeste »); `small-q5_1`
  0.27× and gets « KPIs », « bypass la CI », « pull request »;
  `large-v3-turbo-q5_0` is best but 1.39× (slower than real time). It needs the
  optional group: `poetry install --with whispercpp`, else the rung is qwen.

## 0.6.0 — 2026-12-07 · leanify and the encrypted corpus

### Added
- **`tuparles doctor` — the post-install test, runnable any time.** Bundle
  present, the boot script's borrowed paths all alive (the moved-checkout
  breakage named before it bites), TCC grants with their live state, login
  item registration, crash reports of the last 7 days, the instance lock and
  its holder. Read-only, so it is safe to run while the daemon is up. Born of
  the 2026-11-05/06 session: three round-trips of "the app doesn't start"
  with zero evidence per round.
- **A boot log for headless macOS launches.** A bundle launch (login item,
  Finder, Spotlight) has no terminal, so a boot that dies before drawing the
  tray left no crash report and no trace — the silent-death class. Any
  launch without a TTY now tees stdout/stderr to
  `~/Library/Logs/TuParles/daemon.log`, opened at the first line of the
  daemon boot, banner first (timestamp, pid, launch context, version). The
  install script's generated boot script wraps the `tuparles.cli` import the
  same way, so even a pre-Python death is witnessed. Terminal launches keep
  the console; Linux keeps the journald story.
- **The encrypted vocabulary corpus (`tuparles corpus`).** Point TuParles at
  folders of your own writing and it indexes a vocabulary — terms, document
  frequencies, TF-IDF search — into a store that is **encrypted at rest or
  nothing at all**: SQLCipher with the 32-byte master key in the OS keychain,
  generated on first use. Incremental by content hash, exclusions persist in
  the store, the schema stores the index and never the document text, and a
  missing optional dep raises a typed error naming
  `poetry install --with corpus` — never a silent plaintext fallback.
  Grounded in `docs/research/2026-11-01-oss-sota-report.md` (§4).
- **An LLM judge as a third, report-only eval signal.** The code-switch eval
  gains `eval_judge.py`: point it at any OpenAI-compatible endpoint
  (`TUPARLES_JUDGE_BASE_URL` + `TUPARLES_JUDGE_MODEL`, optional
  `TUPARLES_JUDGE_API_KEY`) and each case also gets the judge's verdict and
  error list recorded — code-switching and alternate number/date spellings
  ("14/03" vs "le 14 mars") are never errors, so it counts real errors where
  plain WER overcounts. Unset env, no HTTP call, the eval behaves exactly as
  before; the verdict is never asserted on, same standing as WER. Method:
  arXiv 2604.21928 (`docs/research/2026-11-08-woof-tts-and-eval-sweep.md` §1).

### Changed
- **The macOS hotkey left the CGEventTap for NSEvent monitors.** Global +
  local observers on `flagsChanged` ride the run loop the Qt event loop
  already pumps: the only TCC grant they need is Accessibility (already
  required for the paste), left/right modifiers stay distinct by keyCode,
  and pynput's silently-deaf untrusted tap — the bug behind the 0.5.2 debug
  session — is retired to a fallback behind the `hotkey_mac_backend`
  setting.
- **The focus watcher stopped spawning osascript 5×/s forever.** NSWorkspace's
  activation notification, on its own thread's run loop; the poll survives
  only as a 2 s fallback. Idle CPU drops from a permanent Energy-pane
  presence to near zero. Found by the Rust-rewrite assessment
  (`docs/research/2026-11-01-rust-rewrite-assessment.md`), which recommends
  staying Python — the wins were removed work, not a rewrite.

### Added (tray)
- **An Autorisations menu.** The three TCC grants with their live state, a
  missing one a one-click jump to its exact System Settings pane, and
  Revérifier to re-probe after granting — because a permission gate that
  only speaks at boot is a gate you can't see.

### Fixed
- **Accented takes pasted as mojibake from the shipped app.** macOS gives a
  GUI launch (Spotlight, Finder, login item) and a launchd daemon no
  `LANG`/`LC_CTYPE`; `pbcopy` then decodes its stdin with the C locale's
  fallback charset — Mac Roman — so `à même, plutôt` landed on the pasteboard
  as `√† m√™me, plut√¥t`. Terminal smoke tests never saw it: the shell
  supplies a UTF-8 locale, the shipped app does not. The paste path now gives
  every child a UTF-8 env (`locale_env.py`, precedence-correct for
  `LC_ALL`/`LC_CTYPE`/`LANG`), the daemon installs one at first breath, and
  text crosses the Python boundary as explicit UTF-8. `tuparles doctor` gains
  a `locale` row, and a real `pbcopy`→`pbpaste` round-trip under an empty
  environment runs on the macOS CI cell — the test a terminal smoke test
  could not be.
- **`tuparles doctor` no longer asks for your password.** Its login-item
  probe ran `sfltool dumpbtm`, which needs admin on recent macOS and raises
  an authorisation dialog when unprivileged — a read-only diagnostic hung a
  test suite behind a GUI prompt. It now runs `sudo -n` and fails soft to a
  warning pointing at Réglages → Général → Ouverture.
- **The boot log killed the boot it was built to witness.** Under launchd
  the environment has no `LANG`/`LC_CTYPE`, so the headless redirect's
  re-wrapped stdout defaulted to ASCII — and the first banner with an
  em-dash (`TuParles 0.5.2 — headless boot`) died on `UnicodeEncodeError`
  before the daemon imported anything (2026-11-14 boot). The redirect now
  wraps both streams utf-8 with `errors="replace"`: no byte can kill a
  headless boot again.
- **The tray menu offered Réglages twice, the first one dead.** An orphan
  `addAction` whose reference was reassigned on the next line — a second
  click target wired to nothing. One entry remains, the connected one.

### Infra
- **One version, checked, never remembered.** `VERSION` at the repo root is
  now the single source of truth. `scripts/version.py set|bump` writes both
  `pyproject.toml`s and the packaged `VERSION` the app displays, and
  refreshes the lock; `check` proves the lock's path entries, the macOS
  bundle's substitution and the CHANGELOG header all agree. A pytest pin runs
  `check` in CI, and the release workflow runs `check --tag` before
  publishing — a tag that does not match the code cannot ship. The tray now
  reads the packaged `VERSION` (the running code), not `importlib.metadata`,
  whose dist-info lags until `poetry lock` + `poetry install`. This cut is
  overdue: four `## Unreleased` sprints had accumulated after v0.5.2, which
  is why the app still said v0.5.2.

### 2026-11-13 · the language-flip fix

#### Fixed
- **A 154-second all-English take decoded entirely into French — wholesale
  translation, not mishearing.** Four compounding defects, all found in the
  forensics and all fixed (`docs/research/2026-11-13-language-flip-forensics.md`):
  - **The MLX engine's language detection never ran.** mlx-whisper re-exports
    the `transcribe` *function* over its submodule of the same name, so the
    engine's `mlx_whisper.transcribe.ModelHolder` route to the detection model
    raised AttributeError and was swallowed — every take silently left to
    mlx-whisper's own first-30 s detection, and `language_prob` NULL on every
    history row. Detection now resolves the actual module; the final decode's
    own confident whole-buffer detection also **wins over the partials' sticky
    tracker**, so two flaky preview windows can no longer decide a long take.
  - **Segment-level translation flips are now corrected on MLX**, mirroring
    the CUDA engine's post-decode guard: a segment confidently decoded in a
    language outside your selection and ≠ the take's dominant is re-encoded
    with the dominant language forced (failure keeps the original).
  - **The carryover context is language-gated.** The previous take's tail rode
    into the next take's `initial_prompt` with no language check — the
    snowball that let one French mistranslation bias the following English
    takes. The tail only rides into a take whose pre-decode language (lock,
    single selection, or the partials' sticky pick) matches the carried
    text's; anything unknowable drops the hint.
- **`lang_prob` was NULL on every history row** even where the decode knew its
  confidence — a side effect of the dead detection above; the writer was
  already persisting what the engines supplied.

#### Added
- **`language_lock` setting** (`""` auto by default, `"fr"`/`"en"`/…): forces
  the decode language for the take AND the live preview on every engine that
  has a language surface, bypassing detection entirely — a structural
  interlock for noisy rooms, not a confidence score. Honoured only when it
  names one of your selected languages. Hand-edit `settings.json` for now
  (the Réglages page is another lane's); see the README's code-switching
  section.

### 2026-12-07 · the take's own vote

#### Fixed
- **A 160-second French take was decoded end to end as English.** The Mac
  engine conditions the whole buffer on one language, and its "confident
  whole-buffer detection" was really the take's first 30 seconds — one window
  read `en` at 0.98 and Whisper translated the remaining two minutes (the
  stored live partial, correct French from late in the take, is the proof).
  The per-segment guard could not help: with en+fr selected it only re-encoded
  segments whose language was *outside* the selection, and it re-encoded
  toward the dominant — the very token that caused the translation. Detection
  now samples evenly spaced 30 s windows across the take (capped at six) and
  takes a confidence-weighted plurality, so one wrong window cannot outvote
  the rest; on a mixed take, a segment confidently in another *selected*
  language is re-encoded in its own language, preserving a genuine code-switch
  instead of translating it (a monolingual take is left alone — there a
  within-selection reading is far more likely a flaky window). Measured cost:
  ~0.6 s on a 160 s take (+7%). Forensics and evidence:
  `docs/research/2026-12-07-long-take-language-vote.md`.

### the lexicon sprint

#### Added
- **A curated tech lexicon biases decoding toward the right spellings.**
  The recurring proper-noun mishears ("Algolier" for Algolia, "GORUCK" for
  Grok, "Huggie Place" for Hugging Face) now meet a versioned lexicon of
  326 tech terms — AI labs, companies, products, dev jargon, French tech —
  folded into the `initial_prompt` as advisory context, bias-only: it nudges
  decoding, it never rewrites a landed transcript. Config as code: the seed
  source `data/lexicon/tech_lexicon.json` is the only truth; the runtime
  artifact (`packages/tuparles-core/src/tuparles/data/tech_lexicon.txt`) is
  rendered and ONLY writable by `scripts/reseed_lexicon.py`, which validates
  strictly (schema, categories, cross-category duplicates, sloppy terms) and
  renders deterministically — `--check` enforces freshness, and a pytest pin
  keeps the checked-in artifact honest. The prompt budget is now layered:
  your personal `vocab.txt` wins it first (never trimmed, rides at the
  tail), then the built-in command seed, then the curated lexicon (trimmed
  from its tail only after the machine-mined auto-seeds have yielded), so
  the most-trusted terms survive Whisper's ~224-token tail-keep. Behind a
  new `tech_lexicon` setting, default on, independent of `dictseed_bias`
  (static curated intent, not the dynamic feed); a missing/empty artifact is
  a byte-identical no-op. Design notes:
  docs/research/2026-11-13-tech-lexicon-config-as-code.md.

### the model ladder

#### Added
- **Réglages › Modèle: the download ladder on the desktop.** The pattern the
  Android app shipped (`ModelCatalog.kt`), ported: one honest line per model
  ("le plus rapide, le plus brouillon"), exact byte sizes, and exactly one
  recommended default — large-v3-turbo MLX, the shipped `mlx_model`. The
  ladder covers both rungs that read a model setting: the Apple Silicon GPU
  rung (MLX, `mlx_model`) and the whisper.cpp CPU rung (`whispercpp_model`),
  each selectable without downloading (the engine resolves the HF repo id /
  whisper.cpp name itself, as it always has) or from a **sha256-verified**
  local copy in `models/` (`model_catalog.py` is the pure-data ladder,
  `model_store.py` the download → verify → activate gate, ported from the
  Android `ModelStore`). Bytes stream to a `.part` next to their destination
  and are renamed into place only after the catalog digest matches — an
  interrupted or altered download is deleted, never activated. An existing
  model file is never overwritten silently: the page asks, and even a
  confirmed replace removes the old file only after the new one verified.
  The absolute-path field keeps the total override the desktop always had.
  Switching a model applies **after relaunching TuParles** — the engine
  loads once at boot, and the page says so rather than promising a next-take
  switch it can't deliver. Known limitation: the Linux CUDA rung keeps its
  fixed large-v3-turbo (no ladder yet); the MLX entries were verified against
  the Hugging Face API at authoring time (sizes + git-LFS digests), and the
  ggml sizes/digests are mirrored from the Android catalog — the same files,
  cross-checked by a real download of `ggml-tiny-q5_1.bin`.

## 0.5.2 — 2026-11-01 · the Mac sprint

### Added
- **A macOS permission gate at boot.** Rebuilding TuParles.app swaps the
  executable, and macOS TCC keys its grants to that binary: a reinstall
  can silently reset Input Monitoring (the chord goes deaf) and
  Microphone. The daemon now preflights both at every launch
  (`permissions.py`), shows the system dialog only when a grant is
  missing — before the hotkey listener starts, so a grant given on the
  spot is used that boot — and names what to re-grant when the answer is
  no. Accessibility (the auto-paste) is preflighted silently and named in
  the tray note; missing pyobjc bindings degrade the gate to a no-op.
  Toggling a grant in System Settings kills the running event tap: only
  a fresh launch revives it, so quit and relaunch after touching
  permissions.

- **Android dictation, the three doors other Whisper apps use.** A voice
  IME (HeliBoard switches to it, ABC returns), a system RecognitionService
  (Settings → Saisie vocale), and ACTION_RECOGNIZE_SPEECH, which is what
  SwiftKey's mic starts. Gboard ignores all three and calls Google. FUTO
  and whisperIME are the references. No second model runtime: the existing
  whisper.cpp engine decodes.

### Released
- **Android 1.0.2 (versionCode 8).** Same notes-list fix as the debug
  install, signed with the upload key so it can replace the Play copy
  without wiping notes. versionCode 7 was already on the device.

### Changed
- **The Mac bubble reads a long take.** Bars no longer peg on ordinary
  speech, and a soft voice still lifts them (full scale 700, gamma 0.55). The ribbon grows upward
  from the bottom of the screen, up to a third of it, so the whole phrase
  stays visible: the live tail large, the earlier words a little smaller
  above it. `bubble_lines` 0 is that growth; 1–3 still pin the short ribbon.

### Fixed
- **The AX permission preflight segfaulted the bundle at boot — the tray
  never appeared.** `AXIsProcessTrustedWithOptions({})` handed PyObjC's
  un-bridged Python dict to CoreFoundation: under launchd (Spotlight,
  `open -a`) the call dereferences it and dies with SIGSEGV ~1 s after
  boot. From a terminal the trusted short-circuit never reads the
  options, which is why the same code ran fine there. The preflight now
  passes a toll-free-bridged `NSDictionary` with
  `kAXTrustedCheckOptionPrompt: False` — silent, as intended, and alive.

- **The tray says when the event tap is born dead.** pynput's macOS
  listener fails silently without Accessibility: it starts, hears
  nothing, and logs a warning nobody configured. The boot now surfaces
  pynput's own `IS_TRUSTED` verdict with the System Settings path when
  it is False — the diagnosis that took a debug session is one boot
  line away next time.

- **TuParles.app signs with an explicit adhoc identifier.** clang's
  linker-signed stub carried `Identifier=TuParles` (it ignores
  CFBundleIdentifier) and no usable designated requirement, so TCC keyed
  grants to the cdhash: permissions reset on relaunch and every rebuild,
  and the chord went deaf. The install script now re-signs with
  `--identifier pl.nech.tuparles` — grant once, survives relaunches and
  rebuilds. One re-grant after upgrading to this version.

- **TuParles leaves the Cmd-Tab switcher.** The generated Info.plist said
  `LSUIElement false`, so the tray daemon registered as a regular
  application: Dock icon, switcher entry, all of it. It is now
  `true`, with the same accessory activation policy set at runtime for
  terminal runs; the menu-bar status item survives both.
- **The translation-flip guard no longer crashes the GPU decode.**
  `_validate_and_correct_segments` sliced an `audio` variable it never
  received; a detected language flip would have raised NameError mid-take.
  The take's samples are now passed in.
- **The Mac bubble shows.** A `Tool` window never appeared: the take
  recorded and the paste landed, and the face stayed blank. The overlay
  is a tooltip-style window there, still without focus and without a
  Dock bounce.
- **A Mac chord that loses its key-up still finishes the take.** Clicking
  TuParles, or Cmd-Tab onto it, while Right Option + Right Command are
  held used to swallow the release: the take stayed open and never
  pasted. Becoming the front app now counts as the release. The paste
  activates the app that was frontmost when the take started, so the
  text lands there.

### Infra
- **No cadratins in the copy.** Every em dash is gone from user-facing
  strings (notifications, toasts, tray tooltip, dialog and window titles,
  cheat sheet, boot prints): colon to announce, comma to continue,
  parentheses for asides, middle dot in titles. Comments and docstrings
  keep theirs; the French dialogue-turn marker in exported transcripts
  (`— Bonjour`) is typography, not a telltale.
- **macOS Spotlight finds TuParles, and the tray is TuParles.**
  `scripts/install_macos_app.sh` writes `/Applications/TuParles.app`.
  The executable is a copy of the venv interpreter, not a shell that
  execs it: a scripted exec makes macOS attribute the process to
  Homebrew's `Python.app`, and the menu-bar icon then lands off-screen.
  The chord permission prompt names TuParles. A second launch while one
  is up exits on the instance lock, which reads as "I opened it twice
  and nothing happened".
- **A debug install sits beside the Play copy.** `pl.nech.tuparles.debug`,
  launcher name "TuParles debug". A debug signature cannot update the
  signed app, and uninstalling that copy would wipe its notes. The debug
  build exports the recording service and a status receiver behind
  `android.permission.DUMP`, so `android/scripts/drive-debug.sh` can start
  and stop a take from adb. The status line is counts and states.
- **A destroyed recording no longer vanishes from the Android notes list.**
  The mic now spills into a growing WAV as samples arrive. If the service is
  destroyed mid-take (a system approval screen, a low-memory kill), the row
  leaves `RECORDING`: audio on disk is queued for decode, committed text is
  kept, and a take that never reached disk shows as failed. An empty
  instant-stop still drops the empty note. The log line names the path and
  carries no transcript text.
- **Android toolchain caught up.** AGP 8.9 / Gradle 8.11 / Kotlin 2.0 was only
  tested through compileSdk 35, and the app already compiled against 36. Now
  AGP 9.1.1, Gradle 9.3.1, Kotlin 2.2.10 built into AGP, KSP 2.2.10, Hilt 2.59,
  Room 2.8.5, Compose BOM 2026.09. compileSdk is 37 because that BOM requires
  it; targetSdk stays 36. The unused `room-ktx` dependency is gone.

### Added
- **Apple Silicon GPU rung.** On a Mac with the optional `mlx` group installed,
  `load_engine` builds `MlxEngine` (mlx-whisper on Metal, `large-v3-turbo` by
  default, `mlx_model` in settings) instead of the CUDA engine. Same weight
  family as the 4080 rung, so a code-switched take hears the same model.
  Missing MLX, or a load that fails, falls through to the CPU rung. The CUDA
  wheels and `evdev` moved to optional groups (`cuda`, `wayland`) so
  `poetry install` resolves on macOS. Build note:
  `docs/research/2026-10-28-mlx-apple-silicon.md`. On an M5 Max the warm
  turbo decode of a 4 s synthetic blend clip was 0.17 s and kept "fan out"
  and "ship"; tiny and small mangled both. The 5-bit turbo conversion does
  not load on mlx-whisper 0.4.3.
- **macOS delivery and chord.** Paste is `pbcopy` + Cmd+V (`osascript`, needs
  Accessibility). The chord is Right Option + Right Command — the same corner
  of the keyboard as Right Ctrl + Right Alt, which a built-in Mac keyboard
  cannot press. Linux is unchanged.

### Changed
- **A take starts before the mic answers.** Opening the stream used to run on
  the GUI thread, which stalled the first Mac take 2.7 s (the watchdog logged
  it: press, then `GUI stall`, then `take armed`). The bubble and the tray go
  live on the press; the mic opens on a worker. The menu-bar glyph steps at
  8 Hz during a take and its bars follow the mic level, so a spoken syllable
  lifts them. At rest it stays static. macOS no longer hides the bubble before
  the paste: that hide blocked the delivery worker on the GUI thread, and the
  overlay does not take focus there.
- **macOS paste is one tap.** `keystroke "v" using command down` holds the key
  for the whole System Events call, and key repeat inserted the paste again
  (one take landed four copies). The chord is now key down, key up, with
  nothing between them.
- **Linux install pulls the optional groups.** `install.sh` and the README
  manual setup run `poetry install --with cuda --with wayland`, so a Linux
  box still gets the GPU wheels and the Wayland chord after those moved out
  of the hard dependencies. A Mac stays on plain `poetry install`, plus
  `--with mlx` for the Metal rung.

### Fixed
- **The tray no longer floods the desktop shell.** The glyph used to repaint at
  10 Hz around the clock, even at rest, and every repaint is a
  `StatusNotifierItem.NewIcon` D-Bus signal (Qt never compares frames), so
  gnome-shell fetched and decoded a pixmap on its main thread ten times a
  second. Its heap grew ~450 MiB in 12 h and its main loop stalled 0.4–0.7 s
  every ~11 s (freezes, stuck key repeat). Now the glyph at rest is static: zero
  updates, no timer running. During a take it animates at 2 Hz through 6 cached
  frames, and an unchanged frame never reaches `setIcon`. Ticks no longer read
  `settings.json` either. Measured on a private session bus with a real Qt SNI
  tray, NewIcon per scripted phase: before, 60 in 6 s idle, 41 in 4 s recording,
  20 in 2 s decoding; after, 0, 9 and 5.
- Rapid stop/start no longer lets an old live-preview worker resume on the next
  take. Cancellation belongs to each recording, and queued preview results are
  checked against the active recording before reaching the bubble.
- Analytics tabs load on demand in background workers, with loading/error states.
  Closing or dismissing the dialog discards late results; reopening reads fresh
  data rather than retaining an application-wide history cache.
- Analytics displays the voice tag cloud while keyphrases are still loading;
  a keyphrase failure keeps the cloud visible with a retry explanation.
- Android microphone denial now explains how to enable recording in app settings.
  Failed first-run model downloads show the same error reason as the model picker
  and offer Retry; download controls fit on narrow screens.

### Added
- **Near-silence guards for `tuparles transcribe`** (#54, epic #56): a guard
  against the loop reported in #54 (a 30 s file at about -30 dBFS peak came
  back as Welsh, with one phrase looped for 30 s). That loop did not
  reproduce on synthetic audio, so this is not a confirmed fix. Two
  structural layers, no confidence score:
  - **Silence gate** (setting `silence_gate`, default on;
    `--no-silence-gate` bypasses it per run). A file is skipped only when
    BOTH say nothing: the decoder's own VAD (the silero model bundled in
    faster-whisper, same parameters, same prepared audio) finds no speech
    span, AND fewer than 160 ms of 20 ms frames sit 6 dB over the
    10th-percentile floor. Either clause alone means decode. A skipped file
    is never decoded (the model is not even loaded for it), prints
    « Aucune parole détectée », and still gets both sidecars:
    `# aucune parole détectée` in the txt and a `no_speech` object with the
    verdict and levels in the JSON, with `language: null` instead of a
    guess. A decode that returns nothing says so too
    (`no_speech: {"reason": "decoder_empty"}`).
  - **Loop guard** (setting `repetition_guard`, default on;
    `--no-repetition-guard` bypasses it per run): a phrase repeated verbatim
    8+ times in a row over 16+ words is cut to one copy, across segment
    boundaries too, and anything after the loop is kept. The txt shows
    ` […×N]` right where the cut is, stderr names the phrase, the copy count
    and the time, and the JSON carries `repetition: {phrase, copies}` per
    message and a top-level `truncated_repetition`. Emphasis repeats stay
    untouched: a phrase said 4 times, a PIN "one two" x6, "Thank you." x6,
    "zero" x12, dictated code x4 (a first 4-copy rule cut all of these in a
    blind review).
  - The sidecar also gains `language_probability`. All new JSON keys are
    pure additions under schema v1.
  - The file path now hands faster-whisper a copy of the shared VAD
    parameters, because faster-whisper 1.2.1's batched pipeline pops
    `max_speech_duration_s` off the dict it is handed. The daemon's
    engines still pass the shared dict, tracked separately.
  - Caveats. The loop did not reproduce: on four seeded near-silent files
    the decoder's VAD found no speech and the decode was already empty
    (language detection on the empty input still said `en` 0.34, Welsh
    third at 0.17). There, the gate only makes the empty result explicit.
    Every threshold comes from synthetic signals, with no real-audio eval.
    The silero-vad package tier was never run (only the silero bundled
    inside faster-whisper was). Build note:
    `docs/research/2026-10-20-silence-gate.md`.
- **Far-field gain, experimental, off by default** (#51, epic #56): an opt-in
  lift for quiet room and laptop-array mics (measured ~-30 dBFS peak, -48 dBFS
  RMS, intelligible only after about +29 dB), at the shared `prepare_pcm` seam
  before any leveling. On 20 ms frames: level = 90th percentile of frame dB,
  floor = 10th percentile; one linear gain `-26 dBFS - level`, capped at +36 dB,
  no compression, no peak-based reduction. It does nothing (the buffer comes
  back byte-identical) under 0.5 s, on digital silence, when the level is under
  8 dB over the floor, when fewer than 15 frames (0.3 s) sit 8 dB over the
  floor, when the level is already at -30 dBFS or louder, or when the lift
  would be under 3 dB. This is a level and signal-to-noise gate: it does not
  tell speech from other sustained sound. Clacks are handled only by a hard
  +-0.99 clip on the output, which does not hurt decoding (grid-tested: 1 to 3
  clacks of 8 or 20 ms at 0.6 or 0.95, takes of 1.5 to 6 s, all within 3 dB of
  the clack-free lift, output never above 0.99). Toggle in *Réglages ›
  Décodage* (*« Micro lointain (gain automatique) »*), off until validated on
  real room recordings (#53 A/B). Known limits, measured: non-stationary noise
  can be lifted (drifting pink fan +-10 dB +9.9 to +29.9 dB at -45 to -65 dBFS,
  flat 0.5 s burst at -35 dBFS +9.3, door-slam pairs +8.5 to +17.8, slams at
  -35 dBFS +18.4, ordinary typing 13 keystrokes in 4 s +25.9, 40 soft ones
  +16.9). Mitigations: the decoder's own VAD filter downstream, and the planned
  VAD-based speech gate (#54). A modulation-rule guard was tried and reverted
  (a clack counts as an event; single-word takes never qualify), see the build
  note. The applied gain is logged (`far-field gain +N dB`) and exposed as
  `preprocess.last_far_field_gain_db` for debugging; nothing consumes it yet.
  Partials and the final decode each measure their own buffer; after the first
  0.5 s tick they agree within 0.3 dB on a quiet take. The silence trim detects
  speech on a lifted copy of the take when the setting is on (so trim and
  decode agree, and a faint take is not judged silent) but still returns a
  slice of the original, unamplified audio. Build note:
  `docs/research/2026-10-20-far-field-gain.md`.
- **Background service** (#48): `tuparles service install` renders
  `packaging/tuparles.service.in` into `~/.config/systemd/user/tuparles.service`,
  a systemd user unit bound to `graphical-session.target` (starts with the
  session on X11 and Wayland, stops at logout, back at next login),
  `Restart=on-failure` with a start limit, `Nice=5`/`CPUWeight=50`, logs in
  journald under `tuparles`. Install-only by default; `--enable` / `--now` opt
  in. A different existing unit is never overwritten (the render goes to
  `tuparles.service.new`), and `uninstall` removes only an unedited unit. Also
  `tuparles service status|logs`. The unit leaves the engine choice alone, so
  `battery_aware` still means CPU on battery. Build note:
  `docs/research/2026-10-20-user-service.md`.
- **Battery-aware engine** (`battery_aware`, on by default; Réglages › Décodage
  › « Économiser la batterie (CPU sur batterie) »). While the laptop is
  discharging, dictation behaves exactly as if « Préférer le CPU » were ticked:
  no CUDA engine, CPU decode, blue tray. On mains it goes back to the GPU, which
  is rebuilt lazily at the next take, with no restart. A GPU that genuinely
  failed stays failed: plugging in never retries a dead card. The power source
  comes from a new stdlib-only `power.py` probe of `/sys/class/power_supply`,
  cached 5 s. A system battery reporting *Discharging* means "on battery",
  even when a supply reports `online=1` (a low-wattage USB-C PD charger or a
  dock can do that while the battery drains). Desktops, unreadable trees and
  unknown states keep the GPU, and peripheral (mouse) batteries are ignored.
  Unplugging is honoured at once, but returning to the GPU waits for 30 s of
  steady mains (any Discharging blip restarts the window), so a marginal
  charger flipping Discharging/Charging doesn't cost a CUDA rebuild per take.
  That protection holds while takes are under 5 min apart. A gap of 5 min or
  more is treated as a cold start and the reading is trusted at once, so the
  first take after a long idle on mains is back on the GPU.
  `tuparles transcribe --device auto` honours it too, and the one-time GPU→CPU
  toast names the battery as the reason. Build note:
  `docs/research/2026-10-20-power-aware-engine.md`.

### Changed
- `tray_animation` (Réglages → « Animer l'icône pendant la dictée et le
  décodage ») now means "animate while recording/decoding"; rest is always
  still. Default stays on.
- Live previews copy only their configured audio window. Audio concatenation runs
  outside the recorder callback lock, so copy cost stays bounded on long takes.
- Android transcripts support text selection/copy, the Search keyboard action
  dismisses the keyboard, and starting recording clears search focus. The record
  button now changes color along with its recording label.

### Shipped
- Android **1.0.1 (vc7)** uploaded to Play `internal` (2026-09-29): the 2 h
  safety cap, the direct-HTTP download fallback, and the mic-denial/retry/copy
  fixes above, in one 21.5 MB signed AAB. First Console rollout still un-drafts
  the app before alpha/production promotion can be API-driven.

### Developer checks
- The responsiveness harness can exercise real GPU previews/finals alongside
  Analytics using public audio and isolated synthetic history. Language-switch
  scoring records unobserved switches as censored, with GPU performance and
  quality findings documented in the September 29 performance audit.

## 0.5.1 — 2026-09-09 · la version qui dit vrai

A patch for one wrong string, which had been wrong for two releases.

### Fixed
- **The tray reported 0.3.0 while running 0.5.0.** `bugreport.app_version()` reads
  `importlib.metadata.version("tuparles")`, and `poetry install` resolves path-dep
  versions from **poetry.lock** — not from the packages' `pyproject.toml`. Bumping
  the pyproject was therefore never enough: without a `poetry lock`, every install
  re-stamped the old dist-info, and the label had been stale since v0.3.0. The lock
  now tracks the real version, and `v0.5.0`'s own tag shipped with the stale one —
  hence this patch rather than a moved tag.

### Doctrine
- **A version lives in as many places as your tooling reads it from.** Two
  `pyproject.toml`s said 0.5.0, the lockfile said 0.4.0, and the installed
  metadata — the only copy the UI actually reads — said 0.3.0. Bump the source,
  re-lock, reinstall, then *look at the surface that displays it*.


## Sprint 39 — 2026-09-09 · 0.5.0 — le micro qu'on porte, la fenêtre qu'on lit, la carte qu'on prête

Two reports from one session on Bluetooth headphones: the mic picker did not
list the headset that `pavucontrol` showed plainly, and *Réglages* rendered as
overlapping text — "this feels 1996, not 2026". Neither cause was the one the
symptom suggested. Full write-up:
`docs/research/2026-09-09-mic-enumeration-and-settings-ui.md`.

### Fixed
- **The mic list now comes from the sound server, not PortAudio** (new
  `pulse.py`). PortAudio here has only the ALSA host API, and on a PipeWire
  desktop that means it enumerates exactly `pulse` and `default` — before *and*
  after the rescan the dialog was already doing. A Bluetooth mic is a PipeWire
  node, never an ALSA card, so no amount of rescanning could ever surface it:
  the picker was offering a choice between two aliases for "whatever the desktop
  picked". Sources now come from `pactl` (JSON, with a text parser for pactl
  < 15), monitors filtered out, which also buys human labels
  (`Bose QC Ultra 2 HP` rather than
  `alsa_input.pci-0000_00_1f.3-platform-sof_sdw.HiFi__hw_sofsoundwire_4__source`)
  and hotplug with no rescan at all, since pactl is queried live.
- **Réglages squashed instead of scrolling.** One flat `QVBoxLayout`,
  thirty-five widgets, no scroll area, a natural height past 1000 px. The window
  manager caps the window, Qt compresses every row below its minimum, and
  word-wrapped labels — which need a definite width to know their height — print
  one clipped line over the next. Now a sidebar of seven categories, each page
  its own `QScrollArea(widgetResizable=True)`.

### Added
- **« Préférer le CPU » — leave the GPU to whoever else needs it** (#137). Not a
  fallback, a *choice*: when someone wants the card for training a model, a game
  or a render, dictation should step aside rather than compete for VRAM. The
  daemon was holding **2316 MiB** while idle.

  The distinction that makes it work: with the preference on, the CUDA engine is
  never **constructed**. `GpuEngine()` preloads the CUDA libs and allocates VRAM
  *in its constructor*, so "build it, then fall back" would still take the memory
  the user is trying to free. Measured:

  | when the preference is set | VRAM held by TuParles |
  |---|---|
  | before launch | **0 MiB** — `libcudart`/`libcublas` never even mapped |
  | toggled mid-session | 2266 → **186 MiB** |

  The 186 MiB is the CUDA *primary context*, which no library call can destroy
  short of exiting the process; the ~2.1 GB of model weights are genuinely
  returned. So the honest claim is "the weights come back immediately, the last
  ~190 MB at the next restart" — not "it frees the card".

  Lives in `ResilientEngine`, deliberately, rather than `load_engine()` returning
  a bare CPU engine: a bare engine has nowhere to notice the setting changing
  back, so the toggle would have been one-way until a restart. It also tracks
  *why* it is on CPU — `"preference"` vs `"failure"` — because un-falling-back a
  card that actually died would break every take after. `tuparles transcribe`
  honours it too on `--device auto`, ahead of the ctranslate2 probe (so the
  preferred path never imports it); an explicit `--device cuda` still wins,
  because a flag you just typed beats a preference you once set.
- **Réglages has a look of its own** (new `theme.py`). Nothing in the desktop
  package set a stylesheet, and this box resolves no Qt6 platform theme at all
  (it exports `QT_QPA_PLATFORMTHEME=qt5ct`, the Qt5 bridge, which Qt6 ignores) —
  so the dialogs were bare Fusion. They now bring their own paint, in the
  bubble's palette, derived for light and dark from the running `QPalette`.
  Hand-rolled rather than a theme dependency: identical on every box, and scoped
  per-window so it can never repaint the bubble or the ribbon, which paint
  themselves.
- **Settings re-homed by meaning.** The old "Microphone" section had accreted
  eight checkboxes about decode behaviour, tray animation and the clipboard.
  Now: Micro, Langues, Bulle, Écriture, Décodage, Vie privée, Dev.

### Changed
- A chosen PipeWire source is opened by pinning `PULSE_SOURCE` **and**
  `PIPEWIRE_NODE` (libpulse honours the first; pipewire-alsa, which serves
  `default`, only the second) around the `InputStream` **constructor** — that is
  where the ALSA plugin connects; by `start()` the source is already chosen. The
  pin is scoped and restored, because a leaked pin at a headset that just walked
  out of range would break the fallback open too, turning one failure into two.
- Stored mic names resolve pulse source → PortAudio name → system default, so
  settings written before this keep working. No migration.
- Resolving a mic at take start calls `pulse.source_names()`, not
  `list_sources()`: marking which mic the desktop *would* have chosen costs a
  second pactl call, and the take-start path does not need to know. Measured
  ~19 ms → ~11 ms, of a ~54 ms `Recorder.start()` (n=5, 35–58 ms — small
  sample, wide spread; the stream open itself dominates either way).

### Infra
- **`tests/conftest.py`, at last**: an autouse fixture points `XDG_CONFIG_HOME`
  and `XDG_CACHE_HOME` at a tmp dir for every test. The suite had been reading
  whatever box it ran on — survivable while no engine consulted a setting at
  construction, and not survivable the moment `prefer_cpu` reached
  `ResilientEngine.__init__`: ticking a box in Réglages could have turned a green
  suite red, the worst kind of flake because it looks like a code failure.
- `ResilientEngine.engine_name` now names the rung that actually decoded
  (whisper.cpp or qwen) instead of hardcoding `QwenCpuEngine`. That was a rare
  white lie while CPU meant "the GPU died"; with CPU as a deliberate choice it
  would have been the common case. One test asserted the lie and was corrected.
- `tests/test_settings_layout.py` imposes the reported 738×578 and asserts no
  visible widget on any page is laid out shorter than its `minimumSizeHint()`
  (offscreen has no window manager, so the test inflicts the cramp itself),
  plus mic id-vs-label round-tripping and cross-page save coverage. Pulse
  parsing, monitor filtering, the PortAudio fallback and the env scoping are
  covered from synthetic fixtures — a real Bluetooth address is
  hardware-identifying and stays out of the repo. **990 tests**, ruff and mypy
  clean.

### Doctrine
- **"Free the resource" and "don't take the resource" are different features.**
  A fallback path already existed and was useless here: falling back happens
  *after* the constructor has taken the VRAM. The lever was never the decode, it
  was construction — and the discriminating test is "the factory was never
  called", not "it decoded on CPU", which a built-then-abandoned GPU also passes.
- **State the residue.** ~190 MB of CUDA context survives a mid-session release
  and no API can reclaim it. Measuring it turned a clean marketing sentence into
  a true one, and the true one is still a good feature.
- **"No devices found" is a question about who is doing the enumerating.** The
  picker was not buggy; it was asking the wrong subsystem, and it had a rescan
  bolted on that could never have helped. Before hardening a retry, check that
  the thing you are retrying can ever return the answer.
- **A missing icon is not a visible failure.** Qt stylesheet `url()` resolves
  files and Qt resources only: a `data:` URI loads nothing, with no error, no
  warning and no broken-image box. Measured both ways rather than assumed
  (file SVG: 20 tick pixels; data URI: 0). When a declarative layer can fail
  silently, verify it by rendering and counting pixels, not by reading it.


## Sprint 38 — 2026-09-06 · 1.0.1 — la longue prise

A think-aloud walk is 30 to 90 minutes; the app auto-stopped at 10. The safety cap
is now **2 hours**, and the reason it could not simply be raised is the interesting
part: a take is held as PCM in RAM until stop, and it was held in an
`ArrayList<Short>` — one boxed `java.lang.Short` per sample. The cap was not a
policy, it was the heap wall in disguise.

### Changed
- **Recording safety cap 10 min → 2 h** (`RecordingService.MAX_RECORD_MS`). Still a
  cap: a forgotten recording must not hold the mic forever. What changed is that the
  number is now honest about what the memory can carry.
- **Whole-take PCM is no longer boxed** — new `PcmAccumulator`, a chunked
  `ShortArray` store, replaces `ArrayList<Short>` in `AudioRecorderSession`. The
  boxed list cost ~13.6 B per sample (4 B for the backing reference, plus a 16 B
  heap-allocated `Short` for every sample outside `Short.valueOf`'s -128..127 cache —
  and at a 0.012 RMS speech threshold, voiced audio sits in the hundreds, so nearly
  every sample missed it). 2 h cost ~2.5 GB that way; it costs ~230 MB now, an ~11x
  reduction. Chunked on purpose: an append never copies what is already captured, so
  the mic thread never faces a doubling transient or the GC storm behind it.
- **The WAV data section is streamed**, not staged whole. `writeWav` wrote through a
  single `ByteBuffer.allocate(pcm.size * 2)` — a 230 MB large-object allocation at
  2 h, doubling the take's peak heap at exactly the wrong moment. Now 128 KB blocks,
  byte-identical output, constant footprint whatever the length.
- **`android:largeHeap="true"`**. The audio is genuinely that big: 230 MB resident,
  peaking ~460 MB while `stop()` hands over its contiguous copy. The default
  `heapgrowthlimit` (~192–256 MB) is what capped useful takes at ~10 min.

### Infra
- `PcmAccumulatorTest` (8 cases: ordering, chunk-boundary seams, ragged mic reads,
  the `n`-argument contract, out-of-cache sample values) and a `WavDecoderTest`
  round-trip across the 64 Ki-sample write-block seam. **132 unit tests**, lint 0
  errors.

### Doctrine
- **A cap you did not choose is a bug wearing a constant's clothes.** `MAX_RECORD_MS`
  read like a product decision and behaved like one, but 10 minutes was roughly where
  a boxed `ArrayList<Short>` hits a default Android heap. Before raising a limit,
  find out whether it is a limit or a symptom — the arithmetic took minutes and moved
  the ceiling by an order of magnitude, where raising the number alone would have
  turned a clean auto-stop into an OOM that loses the whole take.
- **Integer width was never the risk; allocation was.** The 2 h PCM path is
  comfortably Int-safe (115.2 M samples, 230 MB of WAV data — 9–18x under `Int.MAX`),
  and `SilenceSegmenter`'s buffer is bounded by `maxSegmentMs`, not by take length.
  Auditing an "overflow" worry surfaced a heap hazard two orders of magnitude closer.

## Sprint 37 — 2026-09-05 · Scrubbing PrivateCorpusB out of history, for keeps

Internal identifiers from a private work codebase (PrivateCorpusB, #54's first
real corpus) had leaked into public git history through the EDA run. History is
rewritten clean; the tooling that caused it now refuses to repeat the mistake.

### Fixed
- **Public history scrubbed of PrivateCorpusB's real identifiers** — a
  `filter-repo` rewrite replaces every mined symbol with the stable pseudonyms
  already used in the write-up (`RecordTypeA`, `idxBuilderB`, `fromEncodingA`,
  `LOAD_DOC_CONFIG`, …).
  `docs/research/2026-06-24-codebase-aware-dict-seeding-eda.md` gets a note
  flagging every example string as a pseudonym, not verbatim — the aggregate
  statistics (term counts, TF-IDF distributions, signal-independence
  correlations, risk separation) are unchanged and still stand.

### Changed
- **`scripts/nlp_eda.py` corpora now come from config, not source (#54)**: no
  more hardcoded absolute path into a private tree. Corpora load from a
  gitignored `.eda-corpora.toml` and/or `TUPARLES_EDA_CORPORA`, each explicitly
  marked public or private; TuParles itself stays the only public built-in
  default. Any corpus discovered this way defaults to PRIVATE — "it's a
  setting": a safe default, a total override.

### Doctrine
- **Redact by default, name by exception.** A term surface mined from a
  non-public corpus is pseudonymized (stable, deterministic) before it is ever
  printed or written to the metrics JSON; a private corpus's own name never
  appears raw either. Aggregate numbers are computed over the real text and
  never redacted — only the example strings are. The same asymmetry as "a
  wrong autocorrect is worse than a visible mishear": when in doubt, hide the
  string, keep the number.
## Sprint 36 — 2026-07-23 · 1.0.0 — légère à installer, vive à l'écoute, fidèle à la parole

The first public **1.0.0**. Three moats land together. The app ships **lean** and
pulls a speech model on demand (no more bundling ~95% of the weight). It listens
**faithfully** — the transcript is built as you speak and persisted segment by
segment, not one all-or-nothing decode after stop. And it runs **vivid** on modern
ARM: a third native CPU tier compiled with the int8 dot-product kernels speeds the
quantised models, which brings the small, light q5 downloads back onto the ladder.
Recording is never gated on any of this: no model, no network, no dotprod — still a
dictaphone.

### Added
- **Lean APK + on-device model download (#13, app-weight goal)**: the debug APK
  drops from ~186 MB to **~53 MB** (release AAB target ≤25 MB) by no longer
  packaging any model. A `ModelCatalog` (pure data, one editable list) offers the
  rungs of a speed↔quality ladder; each carries its exact byte size and a sha256
  (the git-LFS `oid`s from the whisper.cpp mirror, cross-checked against local
  files). `small-f16` (465 Mo) is the single recommended default (the bench pick).
- **Third native CPU tier — `+dotprod` (bench 2026-07-22 A/B)**: a new
  `whisper_v8fp16_va_dotprod` CMake variant compiled `-march=armv8.2-a+fp16+dotprod`
  (same forced `-O3` on the ggml-cpu/ggml-base compute targets). `LibWhisper.kt`
  gains a third runtime probe: it loads the dotprod build when `/proc/cpuinfo`
  advertises `asimddp` (the aarch64 dot-product HWCAP), with a graceful fallback
  chain dotprod → fp16 (`fphp`) → baseline. The dot-product kernels (sdot/udot)
  land in the shipped `libggml-cpu.so` — verified by `objdump` (919 sdot/udot,
  0 in the prior fp16-only build), matching the benched whisper-cli exactly. On the
  bench this is a 1.1–1.4x speed-up on the q5 models with no quality change.
- **Two q5 download rungs earned back by dotprod**: `base-q5_1` (57 Mo, "quantifié :
  bien plus léger que Base, un peu plus lent") and `small-q5_1` (182 Mo, "presque la
  qualité de Small, 2.5x plus léger, un peu plus lent"). With the int8 path now
  dot-product-accelerated they are fast enough to belong on the ladder, and their
  ~2.5x smaller footprint is the whole point of the app-weight goal. The catalog is
  now seven rungs (tiny-q5_1 · base-q5_1 · base-f16 · small-q5_1 · small-f16 ·
  medium-q5_0 · large-v3-turbo-q5_0), ordered by footprint.
- **First-run flow**: a fresh install records straightaway; un-decodable notes sit
  as PENDING ("en attente d'un modèle") instead of a terminal state. A dismissible
  card offers the recommended model with its size; when a model becomes ready the
  waiting notes auto-transcribe (through the existing `TranscriptionManager`).
- **Model manager in Réglages → Modèles**: the whole catalog with sizes,
  downloaded/active state, per-model download/delete, active-model selection, and
  total storage used. "Smart default, total override" — recommended is flagged,
  every rung is one tap away. New two-screen navigation (recorder ⇄ Réglages), no
  nav-library dependency.
- **Downloader** on the system `DownloadManager` (resumable, survives process death,
  no new deps): downloads to app-private staging, verifies size + sha256 **before**
  activation, atomic-renames into `filesDir/models/`, deletes corrupt partials.
  State (idle / downloading+progress / verifying / ready / failed) via `StateFlow`.
  Sizes are shown before download — no silent large fetch over cellular.
- **Rolling committed transcript**: a pure-Kotlin `SilenceSegmenter` cuts the live
  PCM stream into silence-bounded, contiguous segments (RMS threshold + min-silence
  / min-segment hysteresis, plus a ~30 s max-segment cap so a pause-free speaker
  still commits). Each completed segment decodes through the `DecodeGate` **committed**
  path — it waits, never skips — in order, one at a time, and is written to a new
  `note_segments` table as it lands. The live tail preview (#42) now covers only the
  audio *after* the last committed segment, so settled and unsettled text never
  double up.
- **Progressive durability**: a note is created at record start (`TranscriptState.RECORDING`,
  hidden from the list until it finalises) so committed segments have a durable home.
  A process death mid-recording is recovered on next launch — the transcript is
  rebuilt from the segments already written, and the remainder decoded post-hoc when
  the WAV reached disk. Finalisation decodes **only the remainder** (never a whole
  re-decode); notes with zero committed segments keep the existing full-WAV path.
- **Réglages → "Transcription en continu"** toggle (default on): the smart default is
  the rolling transcript; the switch restores the single post-hoc decode. "It's a
  setting."

### Changed
- **`INTERNET` permission declared**, with the manifest comments rewritten honestly:
  the privacy invariant is spelled out (voice/recordings/user data never leave the
  device; the fetch is inbound-only from huggingface.co). README's Mobile section
  updated to the new install story and offline behavior.
- **Engine model resolution is now live and ordered**: active downloaded model →
  recommended-if-downloaded → any downloaded → bundled asset (dev builds) →
  unavailable. `WhisperTranscriptionEngine.available` tracks it dynamically, so the
  app flips to ready the moment a model lands. A **runtime model switch** reloads the
  non-thread-safe native context on the committed path (via `DecodeGate`); live
  partials degrade gracefully during the swap.
- No-model notes are PENDING, not UNAVAILABLE — a note genuinely *waiting for a
  model*, swept up by `retryPending()` when one arrives.
- The recorder screen shows the growing committed transcript as upright body text
  with the dim italic tail preview appended, in a bounded scrollable box — settled vs
  unsettled reads from the typography (weight + italic + colour), never a hue.
- `TranscriptionEngine` gains `transcribeSamplesCommitted` (raw samples on the waiting
  gate path); `RecorderStateHolder` gains a `committed` flow, kept separate from the
  ~5 s partial and the high-frequency level meter so none clobbers another.

### Fixed
- **Model download could stall forever on Android 15 (device validation).** On the
  Fairphone 6 the system `DownloadManager`'s JobScheduler job sat RUNNABLE with every
  constraint satisfied (Wi-Fi validated + unmetered, bucket ACTIVE) yet was never
  promoted to active — 0 bytes, indefinitely (scheduler *deferral*, not policy). A pure,
  fake-clock `StallDetector` now watches byte progress; after ~15 s of none it cancels the
  system download and falls back to a `DirectHttpFileDownloader` (plain `HttpURLConnection`,
  no new dependency) streaming to the same staging area, publishing the same progress
  states and handing the file to the same verify + atomic-install path. Redirects are
  followed https-only; the byte-pump and redirect logic are unit-tested. `DownloadManager`
  stays primary (background-survival, resume); the in-process fallback is reached only on a
  stall — and never over metered data the user declined (`ACCESS_NETWORK_STATE` added for
  the check). See the lean-APK design note's forensics.
- **Post-stop UI said "enregistrement…" while transcribing.** Stopping now enters a distinct
  `Transcribing(remaining)` state — "transcription…" plus the live-decode backlog count —
  instead of a "recording…"-labelled Saving state. A state-machine fix, not a string swap.
- **Stop button lagged 100 ms+.** The stop handler no longer runs the blocking
  `recorder.stop()` (thread-join + O(n) PCM copy) on the main thread — it is posted to the
  scope with all other stop work — and the JNI decode thread runs at
  `THREAD_PRIORITY_BACKGROUND` so its ggml workers yield the big cores to the UI thread
  (thread priority, not count — decode throughput unchanged).

### Changed (live-vs-quality)
- **Rolling transcript arms only when the model can keep up.** Each catalog model carries an
  approximate `xRT` hint (FP6 bench, device-class estimate — not a promise) and
  `liveCapable = xRT <= LIVE_XRT_MAX` (~1.2, one place). A slow active model (small-f16 at
  ~3.4× real time, medium, large) **degrades honestly** to the post-stop decode — with a
  one-line recorder hint ("Modèle trop lent pour le direct — le texte arrivera après
  l'arrêt") — instead of piling decodes behind the speaker. Honesty beats the toggle: even
  with the setting ON, a slow model still degrades. Only `tiny-q5_1` and `base-f16` arm the
  live path today; the real fix (a fast live model + the quality model at stop) is the
  dual-model follow-up in the rolling-transcript design note.

### Doctrine
- **Every feature degrades — dotprod → fp16 → baseline, never dotprod-or-nothing.**
  The dotprod object only loads behind an `asimddp` probe, mirroring the fp16 gate
  already shipping. Caveat recorded for the next build: the compute kernels live in
  the **shared** `libggml-cpu.so`, so the shipped ggml carries dotprod and the app's
  effective CPU floor rises `fphp` → `asimddp` — on the real Android arm64 fleet
  every fp16-capable SoC also advertises dot-product (mandatory from ARMv8.4, present
  on Cortex-A55/A75+), so practical device loss is nil. True per-tier isolation
  (a dotprod ggml *and* an fp16 ggml in one APK) would need per-variant ggml — a
  scoped follow-up, not a 1.0 blocker.
- **Never silently replace committed text.** A segment, once decoded and persisted,
  is final; finalisation and recovery only *append*. A visible mishear beats a silent
  rewrite — the same asymmetry as the command-vs-text interlocks.
- **The WAV write path stays sacred.** Segmentation is a guarded pure observer of the
  same PCM the WAV is written from; a fault there never touches the recording.
- **A wrong autocorrect is worse than a visible mishear** carries to the lexicon: the
  q5 rungs are offered honestly ("un peu plus lent"), never oversold.

### Infra
- Additive migration **3→4** (the `note_segments` table + its `noteId` index), DDL
  copied from Room's generated schema; `exportSchema` is on and the schema history is
  checked in under `app/schemas/`. Packaging excludes `assets/models`
  (`ignoreAssetsPatterns`) so a build stays lean even on a dev box that ran
  `fetch-android-model.sh`; the engine keeps the asset-load path for a deliberate
  offline-demo build.
- Model resolution, download state machine, catalog integrity (now the seven rungs +
  the two q5 downloads), `ModelStore` (sha256/atomic install), the segmenter
  (hysteresis, caps, contiguity, chunk-boundary carry), the rolling state machine
  (progressive commit, never-replace, no-dupes/no-loss reconciliation, crash
  recovery), the migration, and the ViewModels are all unit-tested on the JVM:
  **108 tests green** (was 55), lint 0 errors. Native decode + the live download/
  switch/dotprod remain device-only.
- Lint tooling workaround: under AGP 8.9.0 the Compose-runtime
  `MutableCollectionMutableStateDetector` crashes with a `NoClassDefFoundError`
  mid-analysis (a bug in the lint library, not a finding); disabled per lint's own
  recommendation so the run completes and reports genuine issues. Revisit on the next
  AGP/Compose bump.
- Version **1.0.0 (versionCode 6)**. Build/design notes:
  `docs/research/2026-07-22-android-model-bench.md` (dotprod A/B),
  `docs/research/2026-07-23-android-lean-apk-design.md`,
  `docs/research/2026-07-23-android-rolling-transcript-design.md`.

## Sprint 34 — 2026-07-17 · Le dictaphone : repartir en Kotlin propre

The morning voice-note flow (record on the phone → transcribe on the PC) proved
its worth — and proved that what it really wants is a real app. Decision: full
rewrite of the Android app in place, pure Kotlin/Compose, no Chaquopy. The June
proof-of-concept is preserved in its git tag (`android-poc-0.1`); the vendored
`whisper` gradle module (fixed CMake `-O3` + JNI, `language=auto`) is kept
untouched for Phase B.

### Added
- **Android Phase A — the dictaphone (#2)**: a fresh single-activity Compose app.
  A foreground `RecordingService` (type `microphone`) captures 16 kHz mono PCM16
  and writes a canonical WAV to app-private storage — a take now survives
  screen-off and app-switch, the exact failure that motivated the rebuild. Notes
  persist in a Room database (`Note(id, wavPath, createdAt, durationS,
  transcript?)`), listed newest-first with date + duration. Share a note's WAV
  via the system share sheet (`FileProvider` + `ACTION_SEND`); delete with a
  confirmation dialog. Hilt DI, ViewModel + StateFlow, Material 3 (dynamic colour
  on Android 12+), version catalog (`libs.versions.toml`). minSdk 26, targetSdk
  36. No model, no `INTERNET` — the lean APK is ~20 MB.
- **Portable-core seam on Android (#2)**: `RecorderSession`, `TranscriptionEngine`,
  `NotesRepository` interfaces mark the platform boundary. `TranscriptionEngine`
  ships as `NoopTranscriptionEngine` (`available=false`) — Phase B binds the
  native `whisper` module behind it. Recording state flows through a single Hilt
  singleton (`RecorderStateHolder`) shared by the service and the ViewModel, so
  the read path has no Android on it. Unit tests: `FormatTest` (duration/filename)
  + `RecorderViewModelTest` (state combine + delete), 6 green on the JVM.
- **Android Phase B — on-device STT (#39)**: the vendored `:whisper` module
  (whisper.cpp + JNI) is now wired behind `TranscriptionEngine` as
  `WhisperTranscriptionEngine` — a process-scoped `@Singleton` context loaded once
  from an uncompressed `assets/models/ggml-base.bin`, `language="auto"` (never the
  POC's hardcoded FR→EN). After a recording is saved, a `TranscriptionManager` on a
  process-lived coroutine scope decodes the WAV off the UI lifecycle and drives the
  note through a persisted state machine (`PENDING → RUNNING → DONE`, or `FAILED`,
  or `UNAVAILABLE`). The note row shows a "transcription…" hint, then the transcript
  preview; tapping a decoded note expands the full text; the share affordance gains
  "Partager le texte" alongside the audio once a transcript exists. If no model
  asset is bundled, the engine reports `available=false` and the app degrades to
  Phase A (audio-only) — recording is never blocked by STT. Room `Note` gains
  `transcriptState` + `transcriptLang` via a proper `MIGRATION_1_2` (additive,
  legacy rows read as `NONE`). New JVM tests (`WavDecoderTest`, `MigrationTest`,
  `TranscriptionManagerTest`) take the suite to 17 green; the native decode itself
  stays device-only.
- **Android Phase C — transcript full-text search (#40)**: a search field on the
  main screen filters the note list live (250 ms debounce) as you type. Matching
  is Room FTS4 over `Note.transcript` — a `NoteFts` external-content virtual table
  (`@Fts4(contentEntity = Note::class)`) kept in sync by Room's generated triggers,
  populated on upgrade by `MIGRATION_2_3` (create table + the four content-sync
  triggers + `rebuild`, all additive — the `notes` rows and their WAVs are never
  touched). Free user text is turned into a safe prefix MATCH by `FtsQuery.toMatch`
  (splits on non-alphanumerics so stray quotes/operators can't blow up the query;
  each token gets a trailing `*` so "bon" already matches "bonjour"). Results rank
  newest-first; each hit shows a snippet centred on the match (`TranscriptSnippet`,
  word-boundary-aware with ellipses); expanding a hit reveals the full text.
  Un-transcribed notes are naturally absent from results, with a visible hint
  ("N notes sans transcript, non cherchables") so the exclusion is never silent —
  a house principle. Empty search shows a bilingual no-match state. New JVM tests
  (`FtsQueryTest`, `TranscriptSnippetTest`, `MigrationTest` v2→v3, ViewModel search
  cases) take the suite to 37 green; the on-device FTS index build stays device-only.
- **Android — live partial transcripts while recording (#42)**: while a note records,
  a dim, italic preview of the last ~15 s appears under the level meter — reassurance
  that the mic hears you, deliberately not a running transcript (the durable text is
  still the post-hoc decode of the full WAV). `AudioRecorderSession` keeps a ~480 KB
  `PcmRingBuffer` of recent PCM alongside the WAV write; a `PartialTranscriber` on the
  process-lived scope snapshots and decodes it every ~5 s, publishing a `partial` on
  `RecorderStateHolder`. Self-pacing: the next window only starts after the previous
  decode returns, so a slow device makes fewer partials, never a backlog. All native
  decode now goes through a `DecodeGate` (kotlinx `Mutex`) that serialises the
  non-thread-safe whisper singleton with a priority rule — committed post-hoc decodes
  wait their turn, partials `tryLock` and skip when the engine is busy; a partial
  failure is swallowed (repeated failures stop the loop) and never touches the recording
  or the final decode. `TranscriptionEngine` gains `supportsPartials` + `transcribeSamples`
  (default false/null), so a no-model build degrades to no-preview with recording
  untouched — GPU-or-CPU house doctrine, mobile edition. Default ON, no toggle yet.
  New JVM tests (`PcmRingBufferTest` wrap-around + concurrent snapshots, `DecodeGateTest`
  committed-waits/partial-skips priority, `PartialTranscriberTest` pacing/publish/degrade,
  ViewModel partial-flow) take the suite to 55 green; native decode stays device-only.

### Changed
- **`android/` app module rewritten in place**: the Chaquopy `app` module and its
  plugin wiring are removed; the new Kotlin app scaffolds in the same directory
  (git is the versioning layer — no `-v2`). Root `build.gradle.kts` +
  `settings.gradle.kts` drop the Chaquopy plugin and Maven repo; all plugins move
  to the version catalog.

- **Last upstream JNI ghost exorcised**: the unused `initContextFromInputStream`
  chain (native function still carrying the upstream `com_whispercppdemo` symbol
  prefix + its Kotlin binding + its InputStream loader callbacks) is deleted —
  84 lines of dead code that would have thrown `UnsatisfiedLinkError` on first
  use. All remaining JNI symbols carry the module's real `com_whispercpp_whisper`
  prefix; native build re-verified green.

### Infra
- Build gate green on the box: `assembleDebug lint testDebugUnitTest` — APK builds,
  the `whisper` native module still compiles (arm64), lint 0 errors, 6/6 unit tests.
- Phase B gate green: same command, 17/17 unit tests, lint 0 errors. The debug APK
  now packages the arm64 whisper libs (`libwhisper*.so`, `libggml*.so`, `libomp.so`)
  — ~45 MB without a model; ~186 MB with the base model bundled as an uncompressed
  asset. No `INTERNET` in the release manifest — the model reaches the device inside
  the APK (or by `adb push` into files), never over the network.
- Phase C gate green: same command, 37/37 unit tests, lint 0 errors. APK ~187 MB
  with the base model bundled — unchanged from Phase B (FTS adds only an index over
  text already on disk). The FTS DDL in `MIGRATION_2_3` was captured verbatim from
  Room's own generated schema (a throwaway `exportSchema=true` build) so it matches
  the runtime's open-time validation byte-for-byte.
- **Play internal-testing release pipeline.** Env-driven release signing in
  `app/build.gradle.kts` (`TUPARLES_UPLOAD_*` from a gitignored `.env`, credentials
  never committed; a `whenReady` task-graph guard fails fast on a release task when
  they are unset, debug builds untouched). Upload keystore lives outside the repo
  (`~/.secrets/android/`, mode 600); `.env.example` carries the key names valueless.
  First signed AAB is `pl.nech.tuparles` vc4 / `1.0.0-internal1` (~146 MB, under
  Play's 200 MB base-module cap), built with `:app:bundleRelease` and shipped to the
  internal track via the shared `tools/play.py` CLI. Follows the SRE runbook
  `play-store-release.md`.

### Released
- **v1.0.0-internal2 (vc5) to the Play internal track** — same-evening
  follow-up to internal1: the search-field fix (#41, query echoes instantly,
  debounce only on the search) plus live tail-window partial transcripts while
  recording (#42), both from the first real-device session's findings.
- **v1.0.0-internal1 (vc4) live on the Play internal track** — same-day
  vocal-to-store: the app dictated into existence at 09:40 was installable from
  Play by evening. First real-device session (Fairphone 6, via Play install, no
  adb): recording + on-device decode work. Two findings filed: the search field
  doesn't display typed text (bug), and long dictations want live partial
  transcripts (feature) — see the android issues. The upload itself took five
  attempts across four distinct root causes (transport timeout, then
  googleapiclient's silent 100 MB default chunking tripping httplib2's 308
  handling); every fix landed in the canonical `SRE/bin/play.py` + runbook, so
  the next app inherits a hardened pipeline.

### Doctrine
- **The POC was scaffolding, not the building.** Its Chaquopy embed validated the
  engine on-device and nothing else; keeping it would have taxed every future
  change. Kept the one part that earned it — the `whisper` module — and rebuilt
  the rest clean. See `docs/research/2026-07-17-android-dictaphone-rebuild-design.md`.
- **Dictaphone first, transcription later.** The audio is always kept: on-device
  decode (Phase B) can fail or be coarse, but the note is never lost — it stays
  retranscribable on the desktop in large-v3. Graceful degradation, mobile edition.

## Sprint 33 — 2026-07-15 · Rattraper les prises parlées trop bas

A quiet, muffled take lost large chunks in the FINAL transcript that the live
partials had visibly caught (take #287, 11.7s → 13 words at 66 wpm, half the
usual rate). Offline lab on 3 consented takes reproduced it: plain quiet is
fine (recall ≥0.88 at −24 dB — `prepare_pcm` + Whisper absorb it), but quiet
speech PLUS one loud in-band transient (the push-to-talk clack) pins the
peak-driven normalization gain, and the batched final decode collapses
(recall 0.16 worst-case) while the partials' window-local normalization
sails through (0.92). The fix pair: detect the collapse on the spot and
re-decode a compressed copy; condition the level transient-proof.

### Added
- **Sticky partial language — the translation-flip guard** (live report
  2026-07-15). With 2+ selected languages the partial path let faster-whisper
  re-detect the language per segment, and ONE short/noisy window mis-picking
  flips Whisper into genuine TRANSLATION — same meaning, different words
  (translated-subtitles training data). Partials now detect once per window,
  **restricted to the user's selected languages** (`pick_language` over
  `detect_language`'s full probability list, raw probabilities — ambiguity is
  never renormalized into fake certainty), and condition the decode on a
  **sticky language with hysteresis** (`partials.StickyLanguage`): switching
  needs `PARTIAL_LANG_STABLE_WINDOWS` (2) consecutive detections above
  `PARTIAL_LANG_CONFIDENCE` (0.6) — a deliberate mid-take switch still lands
  in ~a sentence, a single flaky window no longer turns translator. First
  window of a take: a confident detection locks immediately; below the floor
  the decode runs unconditioned (`language=None`) rather than biased by a
  low-confidence token. State resets per take (daemon calls
  `reset_partial_language` at take start; forwarded through ResilientEngine
  and the CPU-partials mixin). **The FINAL decode is untouched** — per-segment
  code-switching there is the app's raison d'être. Gate: the 72-case
  code-switch eval old-vs-new = identical failing-case sets (22/72 passed both
  sides); partials sanity on 3 consented takes through the real GPU partial
  path (see the build note). Named constants, no toggle: partials are a
  provisional preview, the final is unaffected, and language selection already
  provides the total override (forcing one language bypasses detection
  entirely). Cost: one extra encoder pass per partial (detect + decode).
- **Partials persist in the history DB** — the live preview proved to be the
  best witness of what was actually said (the whole quiet-take diagnosis
  hinged on final-vs-partial), yet it evaporated with the take. Two additive
  columns on `dictations` (never-destructive ALTER migration; verified on
  the live DB: 296 rows before and after, pre-migration content
  checksum-identical, old rows NULL): `partial` = the last painted preview,
  stored REDACTED exactly like `text` (same block-tier PII strip, same
  per-row `share_ok` consent), and `rescued` = the rescue verdict per take
  (NULL didn't fire / 0 kept original / 1 adopted — makes the rescue
  queryable, not just a telemetry aggregate). `review_takes.py` shows the
  stored partial and the rescue tag during consent review — you can't
  consent to sharing what you can't read.
- **Quiet-take rescue second pass** (`daemon._rescue_quiet`) — the last
  painted partial already rides in the take; when the final lands under 60%
  of its words (`RESCUE_PARTIAL_RATIO`, min 5 partial words), re-decode a
  speech-compressed copy and keep the richer result. Lab A/B (n=3 consented
  takes, synthetic degradation): recall 0.58 → 0.98. Fires rarely by
  construction, costs one extra decode only then, never makes a take worse
  (richer text wins; any failure keeps the original; telemetry
  `rescue.fired`). Réglages toggle *« Rattraper les prises parlées trop
  bas »*, default on. Journal line: `rescue: final 5w < partial 18w,
  re-decoded → 17w (adopted, 0.62s)`.
- **`preprocess.compress_speech`** — dependency-free frame-wise downward
  compressor + capped peak makeup (10 ms frames, −35 dB knee, 6:1, ~120 ms
  release), the numpy equivalent of the ffmpeg chain that won the rescue
  ladder (`acompressor` + limiter). int16 or float32 in → same dtype out;
  never raises (any failure returns the input).
- **`speech_leveler` — transient-proof level conditioning at the decode
  seam** (`prepare_pcm`), default ON. Peak normalization is blind to a loud
  in-band transient: one clack pins the gain, quiet speech stays ~40 dB
  down. The setting swaps in the frame-wise compressor for every decode —
  partials, finals and the offline path flip together (one seam, no silent
  divergence). Adopted after the gating A/B: **healthy** consented takes
  (n=61) non-inferior — old-words-kept median 100 %, p10 93 %, word counts
  unchanged, the few dips are symmetric substitution jitter on short takes;
  **degraded** cases 6/6 equal-or-better, the collapse cases 0.16 → 0.96 and
  0.66 → 0.96 **in-path, before any rescue** (the rescue then almost never
  needs to fire); **code-switch eval** 22/72 passed on both sides, one case
  swapping each way (boundary jitter). Evidence:
  `/tmp/tuparles_leveler_ab.png`. Réglages toggle *« Égaliser le niveau de
  la voix »*.

### Fixed
- **`tuparles transcribe` no longer crashes writing the JSON sidecar.** The txt
  wrote fine, then `json.dumps` threw `TypeError: Object of type bool is not JSON
  serializable` — the "bool" being a `numpy.bool_`. faster-whisper hands segment/
  word timings and probabilities back as `np.float32`, and the turn-seam
  comparison over those numpy timings (`blk.start - prev_end > threshold`) yields
  `np.bool_`; json serializes neither. Fixed at the sidecar boundary
  (`filetranscribe._message`): the timing/probability/QC fields and the
  `turn_seam` flag are cast to native `float`/`bool` where the message dict is
  built, so readers get plain scalars, never numpy. Regression test drives numpy
  scalars through `render_json` and asserts the dump succeeds with native types.

## Sprint 32 — 2026-07-15 · Ne plus jamais retoucher le clavier (X11)

A gnome-shell wedge got traced back to us: the minute a dictation daemon came
up, mutter's journal jumped from ~18 to 414 "Overwriting binding of keysym
31..39" warnings per minute, peaking at 2880 at the freeze. Each burst is
mutter re-grabbing its ENTIRE keybinding table on the shell's main loop — and
the trigger was ours. On X11 `xdotool type` binds a scratch keycode per
off-keymap character via XChangeKeyboardMapping; every remap broadcasts
MappingNotify, and gnome-shell answers by re-registering all its bindings. The
accent path already pasted, but short pure-ASCII takes still typed — so a whole
dictation session dripped keymap churn into the shell.

### Fixed
- **X11 injection is now paste-only — never `xdotool type`** (freeze forensics,
  `#10`). Every take goes through the clipboard (xsel) + a single
  `xdotool key ctrl+v`, which uses existing keycodes and touches the keymap zero
  times. Measured under Xvfb (before/after on the shipping code): `xdotool type`
  of a 44-char accented take = **16** MappingNotify, even 32 ASCII chars = **2**
  (= the "bursts of 18" the journal showed, 2 × mutter's 9 numbered-workspace
  grabs); the clipboard paste = **0**, for both ASCII and accented text. The
  terminal window-class special-casing (Ctrl+Shift+V) and progressive chunking
  are preserved. Typing survives only as a last-ditch fallback when no clipboard
  tool exists at all — losing a take is worse than a transient churn on such a
  box; `to_clipboard` now warns-and-degrades instead of raising when xsel is
  absent, so that fallback is actually reachable.

### Infra
- **Heartbeat now logs injection rate** (`hb: … inject Nc/s`, `#10`) — a running
  chars/s gauge diffed each beat, so a future shell stall that lines up with an
  injection burst is a measurement, not a guess.

## Sprint 31 — 2026-07-11 · Trancher le silence — et l'unifier

A forgotten mic keyed for seconds after the last word inflates decode time, and
the field forensics found the cost lands squarely on the CPU rungs (qwen decodes
every silent second — a 51.2 s take → 20.8 s decode, half of it dead tail),
where the GPU's in-decode VAD already skips it. This sprint trims the dead
lead/tail once at capture handoff, unifies the audio-prep path every engine
shares, and makes a two-day CUDA-wedged fallback impossible to miss.

It also answers a dictated complaint — *"I'm not seeing the beginning of the
text anymore… we should spread horizontally"* — by rebuilding the preview
window: the full view stops growing UP into a tower over the code and grows OUT
along the bottom edge instead, and the live preview stops lying about the
product's own punctuation and slashes (`#132`).

### Added
- **Le ruban — the preview window grows wide-first** (`#132`) — the "full" view
  is now a bottom-edge ribbon: it widens along the bottom (up to
  « Largeur du bandeau », default 92 % of the screen) BEFORE it ever adds a
  second line, capped at « Lignes du bandeau » (default 2, ≈76 px). Older text
  drops into a dim, smaller, left-aligned history register above the bright,
  larger, RIGHT-anchored live tail — recency = brightness + size, never a hue
  change (house doctrine). The beginning of the take stays visible up to ~750
  chars; only past that are the oldest words trimmed behind "…". Replaces the
  460×300 vertical tower that spent the scarce axis (over your code) and wasted
  the abundant one, and still lost the beginning past ~600 chars. The
  anchor/multi-monitor logic is unchanged. All geometry is pure, headless-tested
  (`plan_ribbon`, `ribbon_widen`, `ribbon_budget`, `fit_trailing_words`). New
  knobs, all live (no restart): « Largeur du bandeau » (0 = the fixed 460 px
  pill, total override), « Lignes du bandeau » (1–3), « Taille du texte » (the
  missing accessibility / HiDPI point-size knob).
- **`pipeline.preview()` — display-only fidelity for live partials** (`#132`) —
  partials shipped RAW decoder text, so "slash impeccable" painted literally
  while the final delivered "/impeccable". The daemon now paints `preview(text)`:
  the pure text stages (punctuation, lexicon, spoken syntax incl. slashes,
  casing) so the preview shows what will land — but NOT `collapse_repeats`
  (flaps on a sliding tail window) and, by construction, NEVER command parsing
  (that layer lives in the daemon, not the pipeline — the safety interlocks are
  simply never on this path). Telemetry stays final-only (`on_fire=None`), so no
  ~1 Hz double counting; `postprocess` is untouched, so daemon + eval can't
  drift. Miss-forensics keep the RAW partial; `_recover_with_partial` previews
  what it salvages, so what you saw amber is byte-for-byte what Ctrl+V pastes.
- **Silence trim before decode** (`preprocess.trim_silence`, `#131`) — lops the
  dead lead/tail off a take at capture handoff, so every engine (GPU,
  whisper.cpp, qwen) decodes the shorter buffer for free. Three-tier,
  GPU-or-CPU by construction: silero-vad (optional `trim` poetry group, ONNX
  CPU) when installed, else a deterministic RMS lead/tail cut (no new dep), else
  a no-op — never raises. Conservative by the house bias: lead/tail ONLY (never
  interior pauses), keeps 200 ms / 400 ms margins, and bails to the untrimmed
  buffer at the first doubt (result under 0.5 s, or more than 95 % removed). On
  by default; Réglages toggle *« Couper les silences en début/fin de prise »*.
  The trim delta is named in the take journal (`trimmed 31.0→6.4s`).
- **`replay_takes.py --trim`** — a numbers-only A/B of the trim over CONSENTED
  takes (`share_ok=1`): per-take + aggregate ΔWER, Δdecode_s, trimmed-seconds
  distribution. No transcript text, no content-bearing filenames. Skips the GPU
  leg on battery (CPU A/B only) per the no-GPU-on-battery house rule, and says
  why.

### Changed
- **One audio-prep seam for every engine** (`preprocess.prepare_pcm`, `#131`) —
  int16→float32 + normalize now lives in a single function the GPU, whisper.cpp,
  qwen AND the offline file path all call. `QwenCpuEngine` used to bypass
  normalization entirely and the ffmpeg file path skipped it too; both go
  through `prepare_pcm` now (qwen normalizes, then back to int16 for its WAV) —
  no silent divergence between rungs.
- **Tuned faster-whisper VAD** at every call site (`TUNED_VAD_PARAMETERS`,
  the D-series item from 2026-07-08): `min_silence_duration_ms=500`,
  `speech_pad_ms=200`, `max_speech_duration_s=30`, replacing the library
  default (`min_silence_duration_ms=2000`) that let a 0.5–1.5 s dead tail sail
  through. Complementary to the pre-trim, not redundant.
- **Persistent CPU-fallback tray signal** (`#131`) — the tray glyph now wears a
  desaturated, dimmer blue the *whole* time the engine is on the CPU rung, even
  at idle, not just the one-shot green→blue flash during a take. Signalled by
  brightness/saturation, not a hue switch (blue already is the CPU identity).
  The operator ran two days on a suspend-wedged CUDA context without noticing
  precisely because the idle glyph looked neutral.

### Fixed
- **Status toasts no longer swallowed during back-to-back dictation** (`#132`) —
  the one-per-session GPU→CPU notice rode the same transient channel as a
  transcript flash (`command`→`show_final`), which early-returns while
  recording, yet `_backend_announced` was set regardless: if you were already
  speaking the next take when the fallback landed, the notice was gone for the
  session (the system half of "the degradation went unnoticed for two days").
  Persistent-state notices now ride a dedicated `status` channel with a one-slot
  pending toast that re-fires the next time the bubble goes idle — a dropped
  state signal is re-queued, never forgotten (the doctrine the project already
  learned for data: "record misses harder than successes"). General mechanism,
  not a bespoke backend flag; headless-tested state machine.
- **Silence-trim min-result floor raised 0.5 → 1.25 s** (`#132`) — the real-take
  A/B's one defect: two sub-1 s takes (raw 1.3/1.4 s) silero-trimmed to 0.76/0.99 s
  decoded to garbage, since whisper is unreliable under ~1 s. Below the floor the
  trim now bails to the untrimmed buffer, so a raw take already shorter than 1.25 s
  is a structural no-op — the asymmetric-safety bias, when in doubt keep the audio.

### Doctrine
- **Denoising before Whisper: won't-do, now with evidence** — the two-track
  research (SOTA survey + pipeline audit,
  `docs/research/2026-07-11-audio-preprocess-silence-trim.md`) found
  off-the-shelf enhancement hurt Whisper in 40/40 tested configurations
  (arXiv:2512.17562), worse on larger models (arXiv:2603.04710). The old
  `preprocess.py` docstring's instinct is now a cited decision; a reference
  issue points future requests at it.
- **Consent review completed** — 62 takes flagged `share_ok`, 7 private, 180
  unreviewed; the real-voice FR/EN corpus is unlocked for local-assistant-eyes
  forensics (never git). First consumer: the `--trim` A/B.
- **Forensics before theory, again** — the reported "GPU freeze after a long
  take" was the journal's `take:` breakdown showing two days on the qwen rung
  (CUDA wedged post-suspend): 51.2 s audio → 20.8 s decode. Diagnosis drove
  both the trim hook placement and the persistent tray signal.
- **UX review of the preview window**
  (`docs/research/2026-07-11-preview-window-ux-review.md`) — the impeccable
  pass that produced le ruban, the preview seam, and the toast re-fire; its
  remaining findings (toast register, error cue, motion/sizing knobs) are
  filed as issues.

## Sprint 30 — 2026-07-09 · Les coutures et les voix — la réunion comme banc d'essai

A real meeting transcript failed in the wild (a fused block mis-attributed a
quote), and the QA pass over it became the night's work order: make the failure
impossible to miss, measure the cheapest fix, and let the machine say *who*
spoke without reading *what* was said.

### Added
- **Turn seams in `tuparles transcribe`** — the batch path decodes with word
  timestamps and splits any block at a word-to-word or segment gap longer than
  `turn_gap_s` (default 1.2 s), marking each new turn with a visible `— ` at
  its own `[mm:ss]`. Not diarization — a boundary a reader can see, so three
  voices stop reading as one train of thought. `--turn-gap` overrides; `0`
  restores the old output byte-for-byte; degrades to segment-boundary seams
  when word timings are absent.
- **JSON transcript sidecar** — `transcribe` now also writes
  `<name>-transcript.json` (schema v1, default on, `--no-json` /
  `transcribe_json` setting): `messages[]` at the same block granularity as
  the txt (one `_iter_blocks` source of truth, the two files cannot diverge),
  each with `content` + annotations the plain text discards — per-word
  probabilities, per-segment QC (`avg_logprob`, `no_speech_prob`,
  `compression_ratio`), `words_per_s`, a `low_confidence` flag (first-cut
  floors from the QA pass, #31), `turn_seam`. `speakers: null` is a documented
  placeholder for diarization (#32). Invents nothing: None where the decode
  was silent.
- **Redacted entity scorer** (`scripts/score_transcript_entities.py`) — counts
  correct-vs-known-wrong entity forms in a transcript, emits aggregate counts
  ONLY (input may be private; output is safe to paste). Generic tech-brand
  spec built in; `--spec` JSON loads a meeting-specific list kept out of the
  repo.
- **Avant/après diff page** (`scripts/render_ab_diff.py`) — renders two
  transcripts as a local self-contained HTML page: unified word-level diff,
  entity badges, seam styling, changes-only folding, embedded chart. Output
  stays in the gitignored reports dir; only the generator ships.
- **Code-switch corpus 29 → 36** — seven real misfires from the meeting QA
  (query/quarry, coût/coup, Haiku/Aiku, n8n/N8AIN, Opus/OPUZ, Gemini/Gmini,
  Anthropic/Anthropy), same shape as ship/chip and cache/cash.

### Fixed
- **Tray version label actually committed** — Sprint 29's "La version dans le
  menu" entry described code that had never landed; it now has.

### Research
- **Vocab seeding A/B on the real call** (small/CPU both arms, the only
  variable moved): entity counts went 25 correct / 24 wrong → **50 / 3**;
  14 of 16 entities to zero wrong forms. The "unstable prior" theory holds —
  the model knew the words, it needed odds. Residuals: one brand still mangled
  2×, alphanumeric IDs still truncate (spell-mode territory, #14). n=1 call:
  direction solid, magnitudes anecdote.
- **The [01:41] collapse** (a ~30 s block decoding to 2 words) reproduced in a
  4-arm ablation — including the no-vocab arm, which collapsed a *different*
  block: decode instability (temperature-fallback nondeterminism), not the
  vocab prompt. Evidence on #31; the words/sec floor now shipping in the JSON
  sidecar would have flagged every collapsed arm at transcribe time.
- **CPU diarization spike validated** (pyannote community-1, CPU-only): 2/2
  speakers on both files, a boundary within ~3 s of the QA-predicted fusion
  point, a suspected turn at ~08:07 correctly rejected as a pause, ~0.7×
  realtime contended. The cost is footprint (a naive install drags ~6.5 GB of
  CUDA-flavored torch for a CPU job), not compute — productization checklist
  in #32.

### Infra
- `docs/reports/` gitignored — meeting QA reports carry real names and real
  quotes; they never enter the public repo. The entity spec and diff pages
  live there too.
- Filed #31 (doubt flags on the batch path) and #32 (diarization
  productization); backlog remains GitHub-issues-only.

## Sprint 29 — 2026-07-08 · Le fichier qui parle — dictée hors-ligne

The daemon has always been about the live word. But the same engine can read a
file, and a Zoom recording is just a very long take waiting for a transcript. So
`tuparles transcribe FILE…` now exists, and the tool earns a second life as an
offline batch transcriber — without a second engine.

### Added
- **`tuparles transcribe FILE…`** (#128) — batch-transcribe any ffmpeg-readable
  audio/video (m4a, mp3, wav, a video's audio track) to a sibling
  `<name>-transcript.txt` of `[mm:ss] text` lines. Several files in one model
  load. New `tuparles.filetranscribe` module (desktop side):
  - **Offline batch engine, not the realtime one.** Whole-file, batched +
    VAD, keeps per-segment timestamps (the daemon joins-and-forgets them). A
    30-minute recording decodes in ~a couple of minutes on the GPU, silences
    skipped — vs the qwen binary's one-subprocess-per-file 120 s timeout that
    would sink a long meeting outright. ffmpeg does demux/downmix/resample, so
    48 kHz stereo AAC and 16 kHz mono WAV reach the model identically.
  - **GPU-or-CPU, never GPU-or-nothing** (house doctrine): large-v3-turbo on
    CUDA when one answers, CT2 int8 `small` on CPU otherwise (heavier via
    `--model`), a documented fallback on a wedged CUDA context. `--device`
    forces the pick. Proven both ways: a post-suspend CUDA wedge fell straight
    through to the CPU `small` model and still produced the transcript.
  - **Faithful, not dictation.** Reuses the daemon's language selection (a
    code-switched meeting stays code-switched) and personal-glossary
    `initial_prompt`, and applies the deterministic lexicon per segment — but
    **no** spoken-punctuation rewriting, repeat-collapse, or command parsing: a
    meeting is not a dictation, and "virgule" said aloud is a word, not a comma.
  - **Never clobbers.** An existing transcript is skipped unless `--force`, and
    output is always a new `-transcript.txt` path, never the input.
  - Model-free tests cover the ffmpeg decode, `[mm:ss]` formatting (rolls to
    `h:mm:ss` past the hour), empty-segment dropping, lexicon application, and
    device selection.

- **Take consent review** (#130) — `scripts/review_takes.py`: walk your own
  dev-captured takes (transcript + `takes/<id>.wav` playback), flag each
  `o`=shareable-with-the-local-assistant / `x`=private / skip. Consent lives in
  a new `share_ok` column (NULL = unreviewed = no; migration-safe), misses get a
  sidecar `misses/consent.json` (atomic, additive, never moves a WAV). The
  assistant reads only `history.shared_rows()` — *"read only what was granted"
  is a WHERE clause, not a discipline.* A grant is per-take, reversible
  (`--redo`), local-only, and never authorises committing speech to git. This is
  the gate that turns real takes into the real-human FR/EN eval corpus the
  synthetic TTS one can't be (see today's research note).

- **La version dans le menu** — the tray shows `TuParles v0.3.0 (<commit>)`
  above "À propos": semver from package metadata, commit hash when running from
  a checkout (`bugreport.version_label()`). Why: "Redémarrer" execs a fresh
  daemon, and the user shouldn't have to *wonder* whether it picked up new code
  — the label is resolved at startup, so it names the build that is actually
  running, and the hash moves when the semver doesn't (dev restarts).

### Fixed
- **Decode-time GPU-wedge fallback** (#129) — the post-suspend CUDA wedge can
  lie: the probe answers, the model *loads*, then the decode throws (or the
  daemon-less box needs a reboot for the GPU to truly return). `FileTranscriber`
  guarded only the load; now `transcribe()` catches a mid-drain CUDA failure,
  warns, reloads on CPU (honouring an explicit `--model`) and restarts the file
  from zero — a 28-minute meeting no longer sinks on the first bad `next()`.
  Mirrors ResilientEngine's self-heal; tested with wedged fakes.
- **`tuparles transcribe` no longer imports torch** — the `auto` device probe
  now asks `ctranslate2.get_cuda_device_count()` (what actually decodes) instead
  of dragging ~2 GB of torch wheels into the file path for one boolean. Same
  probe the eval harness uses; lean installs and the mobile trajectory both care.

### Infra
- **Backlog moved to GitHub issues; `TODO.md` retired** — the in-repo backlog
  mirror carried its own `#NN` numbering that collided with (and was even
  reused across) GitHub's issue numbers on a now-public repo. Every live item
  migrated: doubt-rendering epic (#25), engine-lock priority (#26), delivery
  live-validation (#27), continuous capture (#28), capture cues (#29),
  snapshot lock hygiene (#30) — joining delivery dance (#22), correction
  learning + two-pass (#23) and the CPU bench matrix (#24) filed today. One
  numbering system from here on: if it's worth remembering, it's an issue.

### Research
- **CPU/edge ASR fan-out** (`docs/research/2026-07-08-cpu-asr-sota-and-decode-review.md`)
  — four parallel reviews (Whisper-CPU ecosystem, new ASR actors, mobile/edge
  runtimes, and a source-level review of our own decode path against installed
  faster-whisper 1.2.1). Verdicts: the whisper.cpp gradient plan survives 2026;
  `BatchedInferencePipeline` silently disables temperature fallback +
  hallucination-silence + prev-text conditioning (bench D1 will price it);
  parakeet.cpp / Qwen3-ASR-0.6B / Kyutai stt-1b-en_fr earn code-switch-eval
  spikes; nobody industry-wide publishes an FR/EN code-switch number — the
  corpus moat holds. Bibliography in `SOURCES.md`.

## Sprint 28 — 2026-06-29 · Le troisième barreau — whisper.cpp sur CPU

A loose thread from the gradient plan, tied off. The overnight Android session had
extracted a `_CpuPartialsMixin` *for* a whisper.cpp CPU engine that was never
written; this writes it. The point isn't a faster fallback — it's a **promptable**
one: qwen takes no `initial_prompt`, so on CPU the personal glossary couldn't bias
the decode (the documented "pipeline" → "payplane" fumble). whisper.cpp does, so
the CPU rung now restores exactly the vocab bias the GPU has. And because ggml does
runtime SIMD dispatch, the one source spans no-AVX2 x86 and ARM NEON — the engine
the Pi-class home host runs (`docs/research/2026-06-28-stt-host-decision.md`).

### Added
- **`WhisperCppEngine` — the promptable CPU rung** (#4) — whisper.cpp via
  pywhispercpp, sharing the small-model live partials (`_CpuPartialsMixin`) with
  qwen but with a *promptable* final decode: glossary + carryover context ride
  `initial_prompt`, like the GPU path. Language maps selection→`auto`/forced
  (whisper.cpp has no per-segment multilingual flag — the GPU stays the code-switch
  ceiling, stated honestly); the code-switch language is borrowed from the partials
  model, qwen-parity (#10). The whisper.cpp model is injectable, so prompt/language
  logic is tested without the native build.
- **`whispercpp_model` setting + `WHISPERCPP_MODEL`/`_THREADS` config** — smart
  default (`base`), total override; `small`/`medium-q5` for a capable host.

### Changed
- **CPU rung is now chosen, not fixed** (#4) — `_cpu_fallback_factory` prefers
  whisper.cpp when it imports AND a model loads, else qwen. Both `load_engine` and
  `ResilientEngine` route through it. The pywhispercpp import is lazy (fires only
  when the CPU rung is actually built), so the lean/GPU install never pays for the
  native build — and with the dep absent, behaviour is byte-identical to before.

### Infra
- **Optional `whispercpp` poetry group** (root + desktop dist) + a `whispercpp`
  pytest marker, deselected by default — the lean/CI suite never needs the native
  build. 8 deterministic fake-model unit tests (prompt composition, language map,
  empty-audio guard, partials delegation + provenance, the fallback chooser both
  ways) run in the default suite; one marker-gated smoke test decodes on the real
  ABI for whoever installs the rung. **Full suite: 801 passed.**

### Doctrine
- **The quality bar is deferred, not claimed.** The plumbing is proven (logic by
  fakes, ABI by the gated smoke test); whether the prompt bias actually restores
  "pipeline" over "payplane" at ≤1× RTF is a *real-hardware* measurement against the
  code-switch eval (#5b/#19) — never asserted from a fake. *Measure before you
  trust.*

## Sprint 27 — 2026-06-29 · La poche — TuParles devient une app

The spike grew a body. What was a build-ladder proof (mic → whisper → postprocess
on the phone) became something you can actually live with for a week off-grid: a
pure-TuParles **keyboard** that dictates into any app, a **scratchpad**, a
home-screen **widget**, a system **recognizer**, a full **Réglages** screen — and,
underneath, the move that made it trustworthy: compute left the UI thread and moved
into a **foreground service**, so rotating the phone mid-take can no longer eat your
words. The design rule throughout: a feature that touches disk, the mic, or the
network ships its **private-mode off-switch** in the same change, and every metric
carries shape, never the text.

### Added
- **The TuParles keyboard** (#16, A2) — an `InputMethodService` that commits
  postprocessed dictation into any app's focused field, with a live meter, language
  cycle, and edit keys. The same core, model, and telemetry as every other surface.
- **Scratchpad home + copy tooling** (#17, A3) — the launcher screen: dictate or type,
  copy/share/clear, pick the model/language, flip private mode — a thin observer of
  the service, never the compute itself.
- **Takes history + the learning loop** (#23, A9; #24, A10) — a durable per-take store
  ({raw, clean, corrected, vote} + profiling) made visible as a newest-first
  **Historique** screen with 👍/👎/✏️ labelling, plus a keyboard **📝 record-fix** key:
  dictate, correct the phrase in any keyboard, return to TuParles, one tap captures the
  field's final form as the take's correction. The week becomes training data.
- **Full Réglages screen + decode-thread knob** (#22, A8) — engine/model/language,
  privacy block (private mode, save-audio, analytics + verbose opt-outs), and a real
  perf knob: thread count flows Settings → `Dictation.decode` →
  `WhisperContext.transcribeData(threads)`, 0 = auto (high-perf cores), an override
  clamped to the core count. A live whisper SIMD/core readout answers "what am I
  running on?".
- **Smart home-screen widget** (#19) — one-tap dictate without opening the app; the
  service mirrors live state onto it and delivers the result to the clipboard plus a
  tap-to-open notification (so it lands even where background clipboard writes are
  gated). Update spam damped to a per-face dedup for battery.
- **System recognizer** (#19, A5) — `android.speech.RecognitionService` over the shared
  decode path: set TuParles as the device voice input and the mic-button anywhere goes
  on-device instead of the cloud. A 30s safety cap never holds the mic open.
- **Realtime feedback while recording** (#20, A6) — per-chunk RMS meter + timer painted
  from the recorder, surfaced on every face (scratchpad, keyboard, widget).
- **Typed analytics attributes** (#25, G) — `metric(name, Map<String, Any?>)` keeps
  Int/Long/Double/Float/Boolean as native JSON types end-to-end, so the domovoy
  duckdb/NLP layers chart numbers as numbers. Mirrored into the Domovoy repo.

#### Hardening pass (reliability for a week offline)
- **Stop action on the recording notification** (#26) — end a take from the shade
  without opening the app; shown only while recording.
- **Real history export** (#27) — Historique exports `takes.jsonl` via the share sheet
  (FileProvider) instead of only toasting; the learning data is portable.
- **Record/decode guards** (#28) — RECORD_AUDIO checked in the service (the widget +
  recognizer have no UI to ask) → clean error, never a silent dead mic; a 180s recording
  safety cap; idempotent stop; `AudioRecorder` throws on an uninitialised mic.
- **Data management in Réglages** (#30) — storage readout for history/audio/logs, each
  clearable behind a confirm dialog.
- **Decode heartbeat** (#31) — `Decoding` ticks elapsed ms so a long (small/medium model)
  decode reads as alive, not frozen.
- **First Kotlin-side unit tests** (#29) — framework-free helpers extracted to `Text.kt`
  (levenshtein, humanBytes, meterBar); 8 pure-JVM tests, no Robolectric. Version bumped
  `0.1-spike → 0.3.0`.

### Changed
- **Compute moved into a foreground service** (#21, A7) — recording AND decoding now run
  in `DictationService` (type `microphone`), independent of any Activity/IME lifecycle.
  The surfaces observe a process `StateFlow`; a take in flight survives rotation,
  backgrounding, and "don't keep activities". This is the structural fix, not a
  band-aid.

### Fixed
- **The lost-take bug** (#21) — root cause was decoding inside an Activity's
  `lifecycleScope`, cancelled on configuration change. Moving compute to the service
  (above) plus persisting scratch text + last-consumed-take-id across config changes
  closes it by construction.
- **Freshly-placed widget had no click intent** — the per-face dedup could skip wiring a
  newly placed widget; `onUpdate` now bypasses the cache.
- **Foreground-service start contract** (#28) — the new permission bail-out must still
  call `startForeground` first, or `startForegroundService` throws
  `ForegroundServiceDidNotStartInTime`; go foreground before any early return.

### Infra
- **Privacy is structural in the manifest** — no `INTERNET` permission in release, by
  design; a debug-flavor overlay carries it only for domovoy sync. The durable
  analytics outbox drains when reachable, holds locally otherwise.
- **Private mode is a master switch** — when ON, debug file logging, analytics/sync, and
  raw take audio are ALL suppressed; the user's own dictation result is never withheld.

### Doctrine
- **A feature that wants the mic/disk/network ships its off-switch in the same change.**
  Private mode isn't a screen you add later; it's a parameter of every new behaviour.
- **Telemetry carries shape, never content.** Char counts, edit distance, RTF, votes —
  the learning signal's magnitude travels; the dictated text stays on the box.
- **Every surface is a thin face over one backbone.** Keyboard, scratchpad, widget,
  recognizer all toggle the same service and observe the same state — they cannot
  diverge in behaviour, model, or postprocess.
## Sprint 26 — 2026-06-28 · Le déménagement — `tuparles-core` quitte le nid

Step 5 of the refactor, the one the gate was built to protect: the portable IP
physically left `src/tuparles/` and became its own distribution. The boundary is
no longer a promise enforced by a test — it is two packages that pip can install
apart. Imports did not change; the namespace did not change; the app still runs.

And with the boundary real, step 6 followed: the postprocess literal tables left
Python for packaged JSON — the first shared-data SSOT a future Android consumer reads.

### Added
- **Postprocess tables externalised to packaged JSON** (#11, step 6; approach from
  PR #11) — `LEXICON`, `SPOKEN_TO_SYMBOL` (ordered), `PROTECTED_PHRASES` now live in
  `packages/tuparles-core/src/tuparles/data/postprocess-data.json` (schema_version 1),
  loaded at import via `importlib.resources` (wheel- and Chaquopy-safe; shipped in the
  `tuparles-core` wheel via poetry `include`). Regex compilation and all behaviour stay
  in Python — only literal data moves, so it's one source of truth without a divergent
  parser. The JSON was regenerated from the live tables (not copied from the PR, whose
  `SPOKEN_TO_SYMBOL` predated the 3 hyphen rules), and a consistency test asserts the
  loaded tables match. Behaviour byte-identical: lexicon / punctuation / codeswitch green.

### Changed
- **Monorepo split into two distributions** (#10, step 5) — `src/tuparles/` is gone;
  the tree now lives under `packages/`: **`tuparles-core`** (the 36 portable modules:
  postprocess chain, privacy firewall, voice-command grammar, settings, telemetry,
  history) and **`tuparles`** (desktop: GUI, daemon, engine gradient, audio, hotkey,
  delivery, the optional `nlp/` layer). Desktop path-depends on core (`develop=true`).
- **Shared `tuparles.` namespace via PEP 420** — both distributions populate one
  import namespace, so every `from tuparles.<x> import …` is byte-for-byte unchanged
  across desktop, tests, and Android's `getModule("tuparles.pipeline")`. There is
  intentionally no `src/tuparles/__init__.py` in either package (the version comes from
  `importlib.metadata`, where `bugreport.py` already read it). Verified: a Poetry-2.2
  editable install of both, and a standalone `tuparles-core` wheel, both import clean.
- **Root `pyproject.toml` is now a `package-mode=false` workspace** — owns the dev /
  nlp / embed groups and all tool config (pytest, ruff, mypy, coverage), so
  `poetry install [--with nlp|embed]`, `pytest`, `ruff`, `mypy` all run unchanged from
  the repo root over the whole tree. Tests stay unified at `tests/`.
- **Android Chaquopy mounts core-only** — `srcDir` now points at
  `packages/tuparles-core/src`, so the heavy desktop modules no longer sit on the
  Android Python path at all (they were dead bytecode before).

### Fixed
- **Layout-independent repo-root + data paths** — `config.REPO_ROOT` (vendor/, models/,
  vocab.txt, docs/, CHANGELOG) now walks up to the `.git` marker instead of a fixed
  `parents[2]`, and `telemetry/introspect.py` walks up to find `docs/research/data`
  instead of `parents[3]`. Both survived the two-levels-deeper move; both degrade
  gracefully to a sane fallback / None off a checkout.

### Infra
- **`telemetry/dashboard.py` → `telemetry_dashboard.py`** (#10) — the only Qt module in
  the otherwise-all-core `telemetry/` package; relocated so each subpackage lives wholly
  in one distribution (a regular subpackage can't straddle two editable src roots).
- **Boundary gate widened to 35 modules** (#10) — added `syntax_features.slashes` and
  `privacy.eval` (both post-audit, both boundary-clean) so the CI fence stays honest.
- Tooling taught the new layout: ruff `known-first-party=["tuparles"]` + `src` roots;
  mypy `mypy_path` + `explicit_package_bases` so per-module overrides still match.
  788 passed, ruff + mypy clean — no behaviour change, no code churn beyond the paths.

## Sprint 25 — 2026-06-28 · Un cœur, quatre façades — les choix d'architecture

A planning session turned four open questions into committed decisions: the UI
direction, the core/frontend split, the Python↔whisper.cpp boundary, and the order
of work. No product behaviour changed; what shipped is the design record and the
first spine artifact — the import-boundary gate that the whole refactor leans on.

### Added
- **Import-boundary gate** (#10) — `tests/test_core_boundary.py` imports all 33
  intended-`tuparles-core` modules in a fresh interpreter with the desktop-hard deps
  (PySide6, sounddevice, faster_whisper, pynput, evdev, numpy) *blocked* at the
  import system. All green: the ~2,864 LOC of postprocess/privacy/settings IP is
  genuinely stdlib-only, so the extraction won't fight hidden leaks. This is the
  invariant that keeps the boundary from rotting as steps 4-5 proceed.
- **The transcription contract is core** (#10, step 4) — `Word` / `Transcription` /
  `words_from_segments` + a new `TranscriptionEngine` Protocol live in
  `tuparles/transcription.py` (stdlib-only; numpy only under TYPE_CHECKING). Frontends
  depend on the Protocol, not on a concrete engine — so the gradient (CUDA → qwen →
  whisper.cpp) swaps the impl without touching a caller. Re-exported from `engine.py`
  for back-compat.
- **Static config-boundary gate** (#10, step 5) — `test_core_boundary.py` now also
  AST-parses every core module and fails if it imports the *desktop* `tuparles.config`
  (REPO_ROOT / IS_WAYLAND / QWEN_* / HOTKEY_*) instead of the portable `config_core`.
  The runtime gate can't catch this while `config.py` is still stdlib-only; the static
  gate makes the regression fail now, not after the namespace move turns it fatal.
- **CPU STT bench harness** (#3) — `scripts/bench_cpu_stt.py` runs the same adversarial
  code-switch corpus the GPU eval uses, through the same `pipeline.postprocess` path,
  but on CPU under a realistic core budget (`taskset -c 0-5`, 30% of the machine). It
  is **registry-driven**: a small `EngineSpec` table (name, rung, lazy factory,
  availability probe) is the local seed of the core engine registry (#14), so adding a
  rung is one spec line. Streams JSONL + emits a quality×speed PNG. whisper.cpp-q5 is
  left as an honest, probe-gated gap pending #4 (pywhispercpp) — no faked row.

### Changed
- **Settings path is injectable** (#10, step 2) — `TUPARLES_CONFIG_DIR` points the
  config dir straight at a chosen path (Android app storage, a server container, a
  test); unset = unchanged XDG behaviour. The seam that lets the same `settings.py`
  run off-desktop. (Now factored through a shared `settings.config_dir()` so every
  per-user file resolves to one place.)
- **Glossary path is portable** (#10, step 5) — `vocab.py` dropped its import of the
  desktop `config.VOCAB_FILE` and now defaults to the shared config dir via
  `settings.config_dir()`. Dependency inverted: the desktop CLI keeps its historical
  repo-root `vocab.txt` by passing that path explicitly. Core stays checkout-free;
  Android / server / tests get a real per-user location for free. No data moved,
  desktop behaviour byte-identical.
- **`partials.py` reads `config_core`** (#10, step 1) — repointed off the desktop
  `config.py`, so the partials sanity filter sits cleanly below the core boundary.

### Doctrine
- **One core, four thin frontends** (#10-#13) — commit to the full split:
  `TuParles.app` / `tuparles-service` / `tuparles-server` / `tuparles-android` over a
  pure-Python `tuparles-core`. `.app` and `-service` are one desktop runtime (GUI
  optional). Config = one Python-authored schema → committed `settings.schema.json`
  SSOT → generated Kotlin (CI diff-gated). Shared logic travels as Python (Chaquopy);
  shared data as JSON; native idioms (`strings.xml`) are generated, never duplicated.
- **The UI framework isn't where the hard parts live** (#13) — global hotkey,
  always-on-top, and text injection are Wayland *protocol* problems (GlobalShortcuts
  portal / `wlr-layer-shell` / ydotool) that hit every toolkit equally and live in our
  layer regardless. So the UI is chosen on rendering + cross-device reach: finalists
  **pywebview** (lean) vs **PySide6+QML**, resolved by a spike. `always-on-top` as a
  window flag is a Wayland no-op for everyone; GNOME refuses layer-shell → reduced HUD
  mode there (graceful degradation).
- **pybind over hand-bindings unless measured otherwise** (#4) — Python↔whisper.cpp
  on the CPU rung defaults to **pywhispercpp** (in-process, restores prompt-bias +
  word-confidence, same GGML family); ctypes only if the benchmark proves a latency
  margin worth the per-release tax. Both are in-process, so "fastest" rarely separates
  them.
- **Order: arch → engine → UI** — the core boundary makes everything downstream
  cheaper; the engine is the differentiator; UI last, spike-decided.
- **The platform is its own bench** (#14) — STT engines (CPU/GPU/embedded) will be
  swapped and upgraded repeatedly, so engines are named, pluggable adapters behind the
  `TranscriptionEngine` Protocol, gathered in one registry that *both* the runtime
  gradient and the bench/eval suite consume. Adding the next engine is a registration,
  not a two-place edit. Wired for real when the 3rd engine (WhisperCppEngine, #4)
  forces it; the bench is already registry-driven as the seed.
- **Runtime SIMD dispatch is a portability requirement, not a nicety** (#9 → #4/#6) —
  the SIMD audit found the vendored `qwen_asr` is built `-march=native` with
  *compile-time* AVX2/FMA selection and zero `cpuid` dispatch, so it **SIGILLs** on a
  no-AVX2 host (the 2011 erable i3). CTranslate2 (MKL+oneDNN) and whisper.cpp (ggml)
  both ship *runtime* dispatch with an SSE floor and degrade gracefully. So the public
  CPU rung wants whisper.cpp on portability grounds alone, and the #6 `/stt` shim must
  never hand `qwen_asr` to a no-AVX2 box. "Still works on the train" means the binary
  must ask the CPU what it can do — at load, not at compile.

### Infra
- **CPU STT bench, executed** (#3) — `scripts/bench_cpu_stt.py` run over the 72-WAV
  code-switch corpus at 30% CPU (5 engines × 72 = 360 decodes, 0 errors). RTF rises
  tiny 0.23× → base 0.45× → qwen 0.68× → small 0.97× → large-v3-turbo **4.5×**;
  large-v3-turbo wins WER (0.57) but is **latency-disqualified for live CPU**. Surprise
  of the run: **qwen (the incumbent fallback) Pareto-holds** — 2nd-best WER (0.68),
  faster than realtime (0.68×), and it dominates fw-small on *both* axes. Caveat that
  decides #4: the bench drops the vocab `initial_prompt`, which handicaps the
  prompt-capable whisper family but **not** qwen (qwen takes no prompt) — so
  whisper.cpp's production ceiling sits above its bench line. Concrete bar for #4:
  match qwen's 0.68 WER *with prompt-bias on*, at ≤1× RTF. Chart + summary JSON
  archived (`/tmp/tuparles_cpu_bench.png`).

### Research
- `docs/research/2026-06-28-ui-architecture-decisions.md` — the four forks with the
  why, the Wayland terrain that reframes the UI choice, the core+4-frontends diagram,
  the config/UX-sharing strategy, and the 10-step minimal-refactor path.
- SIMD/build-flag audit (#9) findings recorded in memory `stt-api-and-tuparles-gradient`
  (qwen RED / CT2 GREEN-slow / whisper.cpp portable); the per-engine GREEN/RED verdict
  feeds the #5 host decision and the #6 shim's never-hand-qwen-to-no-AVX2 rule.

## Sprint 24 — 2026-06-28 · La route vers le cloud — recon, pas de code

Two questions, no shipped code: can the Android acceleration work feed back into
the desktop CPU path, and can TuParles' STT live at `api.nech.pl/stt/v1/`? Both
answered as a design + a measurement. The honest output is a research note and a
benchmark to run; the durable wins live there and in session memory.

### Infra
- **Retired the `feat/android-spike` worktree** (#1) — it wasn't a lost repo, it
  was a git worktree already merged into `main` (`bc12fc4`). Removed it + the
  merged local branch; `android/` stays on `main`. A `.git` *file* (not dir) =
  worktree; `git worktree list` before assuming a repo vanished.

### Doctrine
- **The 2-rung ladder is a gradient** (#1) — turbo-GPU / qwen-CPU generalises to
  a 6-rung VRAM→(RAM+AVX+cores) gradient. **whisper.cpp unifies the CPU rungs**
  (musl-friendly, AVX2-graceful, one GGML weight family across Android / erable /
  home-box / laptop-CPU); ctranslate2 stays GPU-only (no musl wheels). qwen-asr is
  on the ballot — retire it if whisper.cpp wins the benchmark at equal quality.
- **The Android wins were mostly learnings, one real port** (#1) — the `-O3` and
  `language="en"` breakthroughs don't port (desktop solved their roots already);
  the carry is adopting whisper.cpp on CPU to restore `initial_prompt` bias +
  word-confidence that qwen dropped, and unify the model family.
- **Measure the box, not just the model** (#2) — `ssh` proved `erable` is a 2011
  i3-2130, no AVX2, ~1.8GB free RAM, already swapping. It hosts the thin `/stt/`
  shim and dispatches heavy decode elsewhere (per the platform's own doctrine);
  it is not the engine. Laptop-tunnel rejected; on-box big-model impossible.

### Research
- `docs/research/2026-06-28-cpu-engine-gradient-and-stt-api.md` — the full why:
  Android-learnings audit, the engine gradient, the `/stt/` API plan (domain,
  thin-container tier, whisper.cpp-not-faster-whisper, WAV-batch-first,
  sha256 caching), erable reality, Redis status, and the benchmark-corpus call
  (synthetic WAVs fine for RTF, weak for real-world WER).

## Sprint 23 — 2026-06-28 · « slash » devient `/` (piloter au clavier-voix) · v0.3.0

You dictate INTO Claude Code, shells, URL bars, code comments. They all spell `/`
the way you say it: "slash". But "slash" decoded as the *word*, and a split
command name ("pre compact", "code review") never rejoined — so the one place
voice should shine, driving a REPL, was the one place it fumbled. Fixed as a
spoken-syntax family (#53), not a model tweak: deterministic, post-decode,
reversible — plus a tiny decode-time seed so Whisper *hears* "slash" at all.

### Added
- **Spoken slashes** (`syntax_features/slashes.py`) — every spoken "slash"
  becomes "/", a path separator that glues to its neighbours: "slash help" →
  `/help`, "endpoint slash habits" → `endpoint/habits`, "code slash slash
  comment" → `code//comment`. A curated **ontology** of Claude Code commands
  canonicalises known names ("slash pré compact" → `/pre-compact`, "slash code
  review" → `/code-review`); accents are trimmed (`/cafe`, not `/café`) and what
  follows a "/" is treated as ASCII. A "/" after sentence punctuation keeps its
  space, so breaks survive ("Bonjour. /help"). Wired into
  `pipeline.postprocess()` (daemon + eval share it); auto-listed in
  `tuparles cheatsheet`.
- **Spoken hyphen** (`punctuation.py`) — "tiret" / "trait d'union" / "hyphen" →
  `-`, so you can spell a command or identifier aloud ("slash pré tiret compact"
  → `/pre-compact`).
- **Command-vocabulary seed** (`seed_prompt.COMMAND_SEED`) — a tiny, validated
  bias so Whisper actually *hears* the command. The 2026-06-28 take replay
  proved it rescues the worst mishear: "slash precompact" decoded as "c'est l'âge
  prix compact" → `/pre-compact`. Rides the protected tail with the manual
  glossary, gated by `dictseed_bias`.
- **`slash_commands` setting** — a flat list extending the ontology with your own
  command names, no source edit. The family as a whole toggles via
  `settings["syntax"]["slashes"]`.

### Doctrine
- **Forensics first: we seeded commands because the replay said to.** The earlier
  instinct was "rewrite, don't seed". But take 16 has *no* "slash" in the decoded
  text to rewrite — it had to be fixed at decode time. So we measured
  (`docs/research/2026-06-28-spoken-slash-commands.md`): a command-WORDS-only seed
  rescues it with zero hallucination, while a URL-example seed *invented*
  `facebook.fr`/`google.com` (the Sprint 13 over-seeding tax, reproduced). Seed
  the commands, drop the URL examples.
- **"slash" means `/` everywhere — a measured product call.** It fires anywhere,
  not just a line head, relaxing the house when-in-doubt-text asymmetry: in real
  dictation (the take forensics) "slash" was the glyph, never prose. The one
  thing we *won't* fuse is a sentence break. It stays a setting.
- **URLs are the harder sibling — deferred to a dictation mode.** "https deux-
  points slash slash …" mangles *acoustically* ("https2…", "slashnek"), so no
  seed or rewrite this sprint fully fixes it. The right answer is a spoken
  spell/URL quasimode (#62-kin), scoped separately rather than hacked in here.

## Sprint 22 — 2026-06-27 · Le POC qui parle dans la poche

The Android spike went from "research epic" to **a working app on a Fairphone 6**
in one sitting: mic → native whisper.cpp → embedded-CPython `postprocess()` → text,
one shared core with the desktop. Shipped as a public experimental APK.

### Added
- **Android experimental POC** (#2) — laddered spike (Rung 0 hello-world → 1
  Chaquopy embed → 2 whisper.cpp JNI → 3 full loop), all verified on-device.
  A 12→15-prompt FR/EN code-switch capture harness (diverse: beatmaking, rap,
  cuisine, gaming, skate, danse…), saving `{wav, raw, cleaned}` per take.
- **Toggles** (it's-a-setting): *Langue* auto/fr/en, *Postprocess* on/off.
- **Local email export** — `📧 dev@nech.pl` via `ACTION_SEND_MULTIPLE` + FileProvider,
  no INTERNET permission.
- **Self-contained APK** — base model bundled in assets (fetched, gitignored);
  prefers a pushed larger model if present. Published as Release `android-poc-0.1`.

### Fixed
- **Native `-O3`** — debug APKs compiled `ggml-cpu`/`ggml-base` at `-O0`, ~50×
  too slow (88s→1.5s for base). Forced `-O3` on every ggml target.
- **`language=auto`** — the grafted JNI hardcoded `params.language="en"`, which
  *translated* French to English. Threaded a language param through; default auto.
  Validated offline with whisper-cli on real recordings.

### Infra
- Recreation-safe model (process-scoped `Engine` singleton + `configChanges` +
  portrait lock); in-decode progress logging; 90s decode timeout.
- Vendored whisper.cpp trimmed to the CPU backend (20MB → 6.2MB).

### Doctrine
- **Measure before you trust** paid twice: the `-O0` slowness and the `en`
  mistranslation were both invisible until instrumented + reproduced (offline
  whisper-cli on the device's own recordings).
- **Every feature degrades** — bundled base for OOTB speed, large-v3-turbo for
  flawless quality; the user picks via a pushed model. GPU-or-CPU, here it's
  fast-or-accurate, runtime choice.

## Sprint 21 — 2026-06-27 · Le cap Android, et la maison d'aplomb

Two strands: chart the course to TuParles-on-Android (research + a
contributor-ready epic), and — found en route — quietly un-red a CI that had
been failing for days without anyone noticing.

### Added
- **Android-readiness research + phased epic** (#2) — a 5-agent research
  fan-out (engine SOTA, packaging fork, codebase portability audit, Android
  platform/privacy) plus an adversarial verification pass, synthesized into five
  build notes under `docs/research/2026-06-27-android-*` and
  `-portable-core-audit.md`. Verdict on #2: embed the pure-Python postprocess on
  Android via Chaquopy (one source of truth), engine = whisper.cpp (ONNX Runtime
  if the doubt/spans UI must launch), gated on a FR/EN code-switch spike. Broken
  into an epic → children #3–#8 with Codex-ready briefs.
- **`config_core.py`** (#4, PR #9) — platform-agnostic constants split out of
  `config.py` (which re-exports them, zero call-site churn) so
  `pipeline.postprocess()`'s import closure carries no desktop deps. First
  portable-core step toward Android. (Authored by Codex, operator-reviewed.)

### Changed
- **Optional `stdnum` import guarded** (`privacy/structured.py`, #4) — the
  checksum validators (IBAN/NIR/card) degrade to no findings when
  `python-stdnum` is absent, byte-identical when present; the firewall loads on a
  lean install.

### Fixed
- **Windows-safe temp WAV in qwen CPU decode** (`engine.py`, #10) —
  `transcribe()` reopened a still-open `NamedTemporaryFile`, which Windows
  forbids (`PermissionError`). Now `mkstemp` + close fd + write-by-path +
  `unlink` in `finally`; identical on Linux/macOS. A real cross-platform bug,
  surfaced by the CI repair.

### Infra
- **CI matrix un-redded** (#10) — `main` had been failing on all six legs,
  masked by one collection error: `test_daemon_finish` imported Qt at module top
  (`Controller(QObject)`), aborting the whole pytest session and hiding latent
  failures in `test_ui_honesty` (pure helpers trapped in the Qt-coupled `ui.py`)
  and `test_cpu_partials` (exec'd the absent qwen binary; Windows temp-wav).
  Guarded the Qt-coupled tests with `pytest.importorskip("PySide6")` (matching
  the `_qt()` convention) and mocked the CPU decode path.

### Doctrine
- **A green local run is not a green CI.** Reproduce CI in a *fresh git clone* +
  clean venv before trusting a pass — a clean venv over your own working tree
  still carries gitignored artifacts (the qwen binary) that CI lacks, so it
  hides failures. A collection-time import error aborts the *whole* suite and
  masks everything downstream; fix it first, then re-enumerate.
- **Codex as workhorse, human as operator.** Drive an external coding agent on
  substantive, verifiable work (it opened PR #9 cleanly); keep incident
  firefighting — where the agent can't even reproduce the condition — on the
  operator. Always review the raw diff and run the real gate; "done, tests pass"
  is a claim, not a verdict.

## Sprint 20 — 2026-06-27 · Le visage honnête

A convenience sprint: small, visible polish that makes the tool *read* honestly —
own its misses, name its fallbacks, and never silently destroy what you'd copied.

### Added
- **Never recant a salvaged partial** (`daemon.py`, `ui.py`, #27) — when a final
  decode is lost but a partial was visibly painted, the bubble no longer red-flips
  to a failure. A new amber **`recovered`** state dissolves the *dimmed partial
  itself* — the words you saw stay on screen — with a `Ctrl+V` badge (it was
  copied) and a longer dwell. Held, not failed. Rides its own `recovered` signal,
  not the red `error` channel.
- **Backend-shift toast** (`daemon.py`, `settings.py`, #27) — the first time a
  decode falls back GPU→CPU mid-session, one toast: *"Passé sur CPU — un peu plus
  lent."* The bars go green→blue regardless; this names it so the change reads as
  honest, not a bug. Sticky (the fallback is) — said once. Setting `backend_toast`
  (default on).
- **Decode-elapsed counter** (`ui.py`, #28) — a decode running past 3 s shows a
  dim `(Ns)` badge in the pill, so a long CPU take reads as *working (12s)*, not
  *frozen?* Injected clock → headless-tested, no sleeps.
- **Clipboard preserve/restore** (`delivery.py`, `settings.py`, #28) — TuParles
  pastes via the clipboard, clobbering whatever you'd copied. With
  `clipboard_restore` on (default **off**), we snapshot the clipboard before
  delivery and put it back after the paste settles — **but only when it's
  genuinely text.** The clipboard is typed: an image or a file list snapshot via a
  text tool is empty, and writing *that* back would destroy the payload. So a
  non-text clipboard is left alone (our pasted text stays) rather than nuked.
  `is_text_clipboard()` rejects image/files/app types (and `text/uri-list`, a file
  list wearing a `text/` prefix) before any text match.
- **Dev raw-audio capture as a visible toggle** (`takes.py`, `settings.py`,
  `settings_ui.py`, `tray.py`, `daemon.py`, #8) — the replay capture
  (`takes/<id>.wav`, *unredacted* voice) is now a Réglages toggle
  (`dev_recording`, default off) with an explicit raw-audio warning, not env-only.
  The earlier "env-only so it can't be flipped by accident" safety is kept
  *differently*: while armed, the tray glyph shows a **steady red dot** and the
  tooltip spells it out, plus a boot-time reminder line — so it can never run
  silently. `TUPARLES_DEV` stays as the override (set = wins, either way).

### Infra
- **Span token-stream model — the doubt-rendering keystone** (`spans.py`, #21) —
  a take's text as a list of `Span` (word/punct/space/newline), each carrying
  `confidence` (None/1.0 = certain), `origin` (decoded/inserted/rewritten/cased/
  collapsed) and `original` (pre-rewrite surface, for never-hide reveal). The
  room a flat string never had for "how sure?" and "what was this before?".
  Load-bearing invariant `flatten(tokenize(t)) == t` is pinned byte-for-byte
  against the code-switch corpus, so the span layer is a lossless *view* — delivery
  and storage (which flatten back to a string) are untouched. Foundation only, no
  user-visible change yet; unblocks the span pipeline (#22) and per-word doubt
  rendering (#16/#24/#26).
- **Cross-env capability probe + explicit fallback chains** (`capability.py`,
  `daemon.py`, #29) — the xdotool-3.x miss showed we *assume* tool capabilities
  instead of probing them. New `capability.probe()` detects, once at boot, what
  this box can actually do — xdotool version + which **subcommands** it supports
  (the exact gap that bit us), xprop/xsel/xclip/wl-copy/wl-paste/ydotool/gdbus,
  X11 vs Wayland — and logs a one-line report (`capabilities: x11 · class=xprop ·
  paste=xsel+xdotool · activate=… · gaps: …`), verbose per-tool in dev mode. The
  detection/fallback CHAINS (window-class, paste, window-activate) are now
  explicit, server-aware, native-layer-first data — each with a *documented*
  fallback, never a silent no-op — and pinned by tests so the formal description
  can't drift from `delivery.py`. Surfaces real gaps immediately (e.g. "clipboard
  restore limited (no type-probe tool)" when `xclip` is absent, tying to #28's
  type guard) instead of after a failed paste. Seeds the build note
  `docs/research/2026-06-27-cross-env-capability-layers.md`.
- **`tuparles diag` + detailed cross-env docs + issue templates** (`cli.py`,
  `docs/CROSS_ENV.md`, `.github/ISSUE_TEMPLATE/`, #29) — `tuparles diag` prints
  the full capability report + environment block to paste into a bug. New
  **`docs/CROSS_ENV.md`** holds the per-setup tool matrix, the X11/Wayland
  fallback chains, and fixes by symptom — the README stays lean and links to it
  (detailed docs in-repo, versioned with the code, not a drifting wiki). GitHub
  **issue forms** (bug/feature + config) ask for the capability line and point at
  the cross-env doc, so reports arrive actionable. Closes the loop: probe →
  report → template.

### Changed
- **Softer empty-decode copy** (`daemon.py`, #27) — a lost final with no partial
  to salvage now says *"Je n'ai pas bien saisi"* instead of *"Rien entendu."* The
  miss is ours to own, not the user's voice to blame.
- **Réglages** (`settings_ui.py`) — two new toggles with tooltips: *Prévenir au
  passage GPU → CPU* and *Préserver le presse-papiers* (incl. its re-paste
  tradeoff). It's a setting: smart default, total override.

### Deferred
- #28's **first-audio pulse** (the live waveform already *is* the "it's listening"
  cue) and **device-switch toast** (more plumbing, a rare event) — left in the
  backlog rather than gilded.

## Sprint 19 — 2026-06-27 · Le doute, le flux, la cible

Building toward the DeliveryTarget keystone — and seeding doubt on the way.

### Fixed
- **Rapid re-press no longer eaten by the chatter guard** (`config.py`,
  `hotkey.py`, `tests/test_hotkey.py`) — the "press again doesn't register for a
  second" gap during back-to-back takes. `HOTKEY_DEBOUNCE_S` was **0.4 s**, but
  the combo edge detector (`_combo_since`) already collapses a single physical
  press to one fire — so the debounce only ever suppressed a *legitimate*
  re-press (a quick start→stop, or stop→start-next). Cut to **0.12 s** (clears
  real switch chatter, allows ~8 toggles/s). A swallowed press now logs
  `hotkey: press ignored, debounce Ns`, and a `toggle ignored: _stopping` line
  covers the teardown window — so the next "didn't register" is a measurement.
- **Window-class detection works across xdotool versions** (`delivery.py`,
  `daemon.py`, `tests/test_delivery.py`) — the *real* "un sur deux" delivery bug:
  `xdotool getwindowclassname` doesn't exist on xdotool 3.x (the box here ships
  3.20160805 → `Unknown command`), so *every* class read silently returned empty
  and **terminals got plain Ctrl+V** — a no-op control char in a tty, the
  "nothing pasted" misses. Class now reads via **`xprop -id <id> WM_CLASS`** (base
  X11, present everywhere), so kitty/gnome-terminal/Claude-Code are detected and
  get Ctrl+Shift+V. Not a queue regression — a long-standing latent assumption,
  surfaced by the new forensics. `window_id` was always fine (`getactivewindow`).
- **Delivery lifecycle forensics** (`daemon.py`) — one journal line per take from
  *armed* (the request: source + target window/class) → *queued* (audio, mode,
  pending depth) → *delivered* (chars, lang, mode, target) or *miss*. Plus
  `deliver.done` / `take.miss` telemetry events: `entry.dictation` minus
  `deliver.done` = the deliveries that went missing, by mode. Records **push-to-
  talk (hold) vs toggle** per take, so the next delivery failure is a measurement,
  not a guess.
- **Dictated newlines reach submit-on-Enter inputs** (`delivery.py`,
  `settings.py`, `tests/test_delivery.py`, #5) — "à la ligne" → `\n` was kept in
  storage but a pasted lone LF is *swallowed* by Claude Code / chat inputs (paste
  LF = eaten; press Enter = submits). Newline pieces now emit a **keystroke** for
  non-`lf` modes (layout-blind keyname, never per-char injection — stays clear of
  the keymap-remap freeze). `newline_mode` setting: `auto` (default — `lf`
  everywhere except known GUI chat apps, which get Shift+Enter) | `lf` |
  `shift-enter` | `enter`. A chat-TUI-in-a-terminal (Claude Code) is
  indistinguishable from a shell by class, so dictating there: set `shift-enter`.

### Added
- **Queue chips — the backlog made visible** (`ui.py`, `daemon.py`,
  `settings.py`, `tests/test_queue_chips.py`, #15) — a small strip of pills above
  the bubble, one per take still decoding in the queue (#14). The main bubble
  shows the take you're speaking now; these show how many earlier takes are still
  cooking and flash each as it lands (a brighter pulse of the backend hue — green
  stays GPU — then it fades). Rides the new `queued`/`delivered` signals; lazily
  built (single-take users never instantiate it); opt-out (`queue_chips`). The
  colour decision is a pure `chip_color()`, headless-tested; the strip's model is
  tested offscreen. Rendering wants your eyes on a live overlap to confirm.
- **FIFO decode queue — capture and decode, decoupled** (`daemon.py`,
  `delivery.py`, `settings.py`, `tests/test_daemon_finish.py`,
  `tests/test_delivery.py`, #14) — a toggle-stop no longer holds the next take
  hostage to the decode. `stop()` now runs off the GUI thread, ENQUEUES a
  `_QueuedTake` (its own audio + `DeliveryTarget` + partial), and frees the
  recorder the instant it returns; one persistent worker drains the queue in
  order. So: *speak, send, speak again* — the next take starts while the last is
  still decoding. Each take delivers to its **origin window** (`deliver_to:
  origin`, X11): if focus actually moved since you spoke, it refocuses the
  dictation window, pastes, then hands focus back where you are — no overlap, no
  dance. Structural depth cap (`queue_depth_cap: 5`): a wedged engine can't pile
  up audio; the cap-th take is refused with a "File pleine" toast, never a silent
  drop. Onset-carryover (#18) still works — better, even, decodes being strictly
  sequential now. Mini-bubbles (#15) ride the new `queued`/`delivered` signals.
- **`DeliveryTarget` — capture-time destination** (`delivery.py`, `daemon.py`,
  `tests/test_delivery.py`, #13) — the window a take was dictated into, snapshotted
  at take-START: `wm_class` (paste combo + newline mode) and, on X11, `window_id`.
  The keystone for origin-window paste once takes deliver asynchronously (the
  queue, #14) — a take pastes back where it was spoken, with that window's newline
  semantics, even after focus moved on. Behaviour-equivalent today (one window per
  sync take); `deliver()` accepts a `DeliveryTarget` (or a bare class, back-compat).
- **Per-word confidence** (`engine.py`, `tests/test_word_confidence.py`, #23) —
  `Transcription` gains `words: list[Word] | None`; the GPU decode now requests
  `word_timestamps` and a pure `words_from_segments()` flattens faster-whisper's
  per-word `probability` into the model. None on engines that don't expose it
  (qwen runs `--silent`) — the doubt UI degrades to no-dimming, never breaks. The
  cheap foundation the rendered-doubt span work (#16/#24) stands on.
- **Onset context-carryover** (`engine.py`, `daemon.py`, `settings.py`,
  `tests/test_carryover.py`, #18) — the first words of a take are the least
  reliable (no left-context — "on vient" → "rien"). A take starting within
  `context_carryover_window_s` (25 s) of the last delivery now feeds that tail
  (capped 160 chars) into the decode's `initial_prompt`, so Whisper has the
  missing context — exactly what helps a re-dictation after a delete. Advisory
  only (never forces a decode, like dict-seed bias), default on, opt-out;
  GPU-only in practice (qwen takes no prompt). Pure `carryover_context()` +
  `_compose_prompt()` are headless-tested; worth an eval pass on real takes.

## Sprint 18 — 2026-06-27 · Forensics sur les ratés

You hit "Rien entendu" while partials were visibly painting text — and we had
*nothing* to show for it. An empty final decode records no history row, so no
id-keyed WAV, and the forensic print only reached the launching terminal. The
one failure most worth debugging left zero trace. Plus, on CPU every take's
language was blank — qwen runs `--silent`, so the code-switch signal that is the
whole point of this tool went dark on the fallback path. This sprint makes the
ratés observable.

### Added
- **Miss capture** (`takes.py`, `daemon.py`, `tests/test_takes.py`, #10) — an
  empty final decode now saves its audio (dev mode) to `takes/misses/miss-<ts>.wav`
  and prints a forensic line (`miss: Ns audio, empty final | raw=…,
  last_partial=… | decode Ns`). The audio you most want to replay is no longer
  the one we throw away. Own 64 MB byte-budget, self-pruning like the takes dir;
  microsecond-stamped names so two misses in a second can't collide.
- **CPU take language** (`engine.py`, `tests/test_cpu_partials.py`, #10) — qwen
  emits no language, so `QwenCpuEngine.transcribe` now borrows the CPU-partials
  model's last detection (`CpuPartialsEngine.last_language`). History `lang`/
  `lang_prob` columns finally populate on the fallback path. Honest about
  provenance: it's the small model's guess, a signal not ground truth; `None`
  when partials are off.
- **`replay_takes.py --engine cpu`** (#10) — the drift harness was GPU-only; now
  it runs the vendored qwen binary too, so you can replay your real takes with
  the card wedged, through the engine that actually served you. qwen takes no
  initial_prompt, so the CPU path skips the seed regimes and does one decode per
  take.

### Fixed
- **Long-take freeze: stop() off the GUI thread** (`daemon.py`, `audio.py`,
  `tests/test_daemon_finish.py`, #10) — a long take froze the whole UI (bars
  and partials stuck) then paste-dumped seconds later. Forensics (the new
  `stop_s`) caught `recorder.stop()` blocking the GUI thread 65 s while the
  decode was 1 s — an *episodic* PortAudio teardown stall (NOT length-driven: a
  longer take stopped in 0.03 s). The stop AND the decode now run on the worker
  thread; the GUI only flips state and returns, so the bubble stays live through
  a stall. A `_finishing` guard serializes the three stop entry points
  (toggle/Esc/combo-release) so a fast second press can't race the teardown.
  `recorder.stop()` is sub-timed (pa_stop/pa_close/concat) and shouts the
  breakdown only when slow, to fingerprint the next stall — it can't be
  reproduced from a captured WAV (replay bypasses the recorder).
- **Doubled-punctuation collapse** (`punctuation.py`, `tests/test_punctuation.py`,
  #6) — saying "virgule" while Whisper also heard the pause emitted "test, ," ;
  a comma butting a stronger mark ("poème, .") was swallowed by it. `_tidy` now
  collapses a redundant comma — comma-only and exact, never merging different
  marks (`?!` stays) nor touching `…`/`...`.

### Added (cont.)
- **Ellipsis "trois petits points" + the real `…`** (`punctuation.py`, #7) — the
  colloquial name now maps to a typographic ellipsis (U+2026), as do the formal
  "points de suspension" and "dot dot dot" (was `...`). Determiner-shielded: "les
  /des/ces… trois petits points" is talking *about* the ellipsis, so it stays
  text — only a bare one is dictation. When in doubt, it's text.
- **Partial recovery belt** (`daemon.py`, #10) — when the final decode is *lost*
  (an exception, or empty while a partial was visibly painted), the last partial
  is copied to the clipboard with a toast (`Ctrl+V`), never auto-pasted — the
  final is the truth and a provisional isn't it. A net for true crashes; the
  screenshot freeze actually landed fine, so this is belt *and* braces, not the
  freeze fix.
- **Persistent heartbeat** (`daemon.py`, #10) — the GUI-stall watchdog only logs
  once the main thread *resumes*, so a whole-system freeze ending in a reboot
  kills us before it fires. A plain-thread `hb:` beat every 15 s (up / rss /
  gui_lag) lands in journald, which survives reboots: after the next freeze the
  last beat dates when we went silent, and `gui_lag` separates a GUI-only hang
  (beats flowing, lag high) from a whole-box freeze (beats stop cold). Was the
  laptop us? Next time we'll know.

### Doctrine
- **The failure you record least is the one you most need.** Instrumentation
  bias should be inverted: a clean landed take is self-evident; a miss is a
  mystery, so it deserves *more* trace, not none. Forensics before theory only
  works if the forensics survive the failure.

## Sprint 17 — 2026-06-26 · Les partiels font le ménage

Live partials sometimes flash junk — silence hallucinations and the canonical
YouTube-caption ghosts Whisper loves ("Merci.", "Sous-titres réalisés par…",
"Thanks for watching"). We suppress them, structurally, without ever rewriting
a word.

### Added
- **Partials sanity filter** (`partials.py`, `tests/test_partials_sanity.py`,
  #3) — a pure `sanitize_partial(segments)` both partial paths (GPU and CPU)
  share, so they can't diverge. Drops a segment only on the decoder's own
  signals — Whisper's no-speech test (`no_speech_prob > 0.6` *and*
  `avg_logprob < -1.0`), a repetition-loop ratio (`compression_ratio > 2.4`),
  bracketed sound-tags (`[Music]`, `♪…♪`) — plus an exact-phrase denylist of the
  confident caption ghosts. Whole-segment match only, never substring, so
  "merci beaucoup" survives. 12 headless tests (the GPU path can't run with the
  card wedged; the pure function still gets covered).
- **Shorter CPU-partials window** (`engine.py`, `daemon.py`, `settings.py`,
  `cpu_partials_window_s`, default 6 s) — the `base` model picks ONE language
  per decode window, so a long French-dominant tail Frenchified the English you
  just switched into ("je suis au traducteur ici"). A short window lets the
  *current* language dominate, so the preview tracks what you're saying now. The
  engine owns the length (GPU keeps 20 s — large-v3-turbo handles code-switch),
  hot-read so a retune needs no restart. Default to be settled on real captured
  takes (#7), not synthetic translation-pairs.

### Doctrine
- **Suppress, never rewrite — and only what the decoder itself flags.** A
  confident *mishear* of real speech ("ta courte vie") is left to flash and let
  the final decode overwrite it: distinguishing it from a correct decode means
  judging meaning, which a wrong autocorrect makes worse than a visible mishear.
  Empirically, faster-whisper's internal thresholds + VAD already drop most
  *silence* junk upstream; the real value-add is the denylist for the
  high-confidence caption ghosts that sail through every confidence gate. Bias
  is asymmetric: err toward *showing* a rough partial over a blank bubble (the
  live preview is what the user praised).

## Sprint 16 — 2026-06-26 · On t'entend enfin (mic meter, calibré pour de vrai)

Live-testing the CPU bubble on the 4080 laptop, the waveform looked dead: even
speaking loudly the bars never passed ~10%. Forensics (pavucontrol + a mic
probe) showed why, and the fix is a calibration, not a rewrite.

### Fixed
- **Mic meter recalibrated to a quiet laptop mic** (`config.py`,
  `tests/test_audio_level.py`) — the amplitude mapping (floor 80 / full-scale
  3000) was set on the louder XPS22 desktop mic. This laptop's mic is ~10× quieter
  (ambient RMS ~8, normal speech ~80-100, loud ~140-250), so *normal speech sat
  under the 80 floor* and mapped to flat bars — a meter that looked frozen.
  Lowered: floor 80 → 50 (below normal speech, above ambient), full-scale
  3000 → 300 (near a loud peak). Validated live (« très très très calibré »).
  Level tests made calibration-relative so a future per-mic retune won't break
  them.

### Doctrine
- **Mic level constants are per-machine — measure the actual mic, don't inherit.**
  The `3000` full-scale was never wrong on the box it was tuned on; it was wrong
  *transplanted*. A meter calibrated above the new mic's speech floor is
  indistinguishable from a broken one. Forensics (real RMS numbers) before
  theory. The durable fix is auto-gain / a per-mic sensitivity setting (and the
  planned FFT spectrum self-normalises, sidestepping it) — see #2.
- **CPU quality is strategic, not a stopgap.** Mobile is a target, so "maximum
  quality on limited hardware" is the goal, not a fallback we tolerate until the
  GPU returns. Both the slow decode AND the colloquial-speech errors this session
  trace to the CPU qwen-0.6B model — but the answer isn't only "get the GPU
  back"; it's also audio pre-processing (#8) and text post-processing (#9) to
  squeeze the small model. Re-measure on GPU before blaming the model class (#7).

## Sprint 15 — 2026-06-26 · La couleur tient parole, le CPU prend la sienne

Two follow-ups from a real CPU-only run (GPU wedged by a suspend/resume, #124):
the bubble's colour broke its own promise, and the CPU bubble had no live text.

### Fixed
- **The bar colour holds its hue end to end** (`ui.py`, #color) — bars mean
  *which silicon* (green = GPU, blue = CPU), but the final "landed" flash was a
  fixed green, so a CPU take read blue → blue → **green** and looked like the GPU
  had woken up. Now the landed flash *brightens the live backend hue toward
  white*: green stays GPU, blue stays CPU, the hue is constant from first frame
  to last, and "landed" reads as brightness, not colour. (Supersedes Sprint 11's
  "brighter/whiter green" — that was the exact thing that misled.) `_bar_color()`
  is extracted so the contract is unit-tested headless (no GPU needed).

### Added
- **Live partials on CPU** (`engine.py`, `settings.py`, `settings_ui.py`, #127) —
  qwen can't stream (fresh process, ~0.4x realtime), so a CPU session used to get
  a waveform but no preview text. A separate small whisper on CPU
  (`CpuPartialsEngine`, default `base`, opt-out via *Réglages* « Aperçu en direct
  sur CPU ») now paints provisional text while you speak; the qwen final decode
  stays the source of truth and overwrites it. Cheap: faster-whisper is already a
  core dep and its CT2 CPU backend needs no CUDA, so only the small weights fetch
  on first use. The daemon's ~1 Hz partials loop self-paces (bounded window +
  elapsed-subtracted cadence), so a long window yields fewer partials, never a
  backlog; if the small model can't load, the bubble degrades to waveform-only.
  This closes the last GPU-or-nothing gap — partials now degrade GPU-or-CPU like
  every other feature.

## Sprint 14 — 2026-06-26 · Rejoue ta voix (dev take-capture)

The transliteration ablation (Sprint 13) proved a seed fix survives *synthetic*
TTS acoustics. To prove it survives *yours*, you need your real audio on tap — a
dev mode that stashes every take so it can be re-decoded across engines and seed
regimes. "Forensics before theory", now with a real-audio substrate.

### Added
- **Dev take-capture** (`takes.py`, `daemon.py`) — with `TUPARLES_DEV` set, every
  landed take's raw PCM is written to `takes/<id>.wav`, keyed to its history row,
  next to the DB. Off for everyone else.
- **`history.record()` returns the row id** so the capture can pair audio ↔
  transcript (backward-compatible; existing callers ignore it).
- **`scripts/replay_takes.py`** — re-decodes captured takes across seed regimes
  and reports WER **drift vs the stored transcript** (the real-audio sibling of
  `scripts/measure_seed_ablation.py`, which runs on TTS). Engine-swap is a
  one-line extension.

### Doctrine
- **Raw voice on disk is opt-in via an env var, never a UI toggle.** This is your
  unredacted voice (the stored transcript strips block-tier PII, #115; audio
  can't be). So the gate is `TUPARLES_DEV` — a setting you can leave ON by
  accident is the wrong shape for this. Local-only, and **self-pruning**: oldest
  takes are evicted past a byte budget (256 MB ≈ ~2 h) so a dev convenience can
  never silently fill a disk.

## Sprint 13 — 2026-06-25 · Translittération : on seede ce qu'on dit (forensics)

A forensic read of the day's history DB (last 10 takes) turned "grosses erreurs
de translittération" into a measured taxonomy: ~80% of the damage is technical
vocabulary with no decoder anchor — acronyms and names re-lexicalised into the
nearest ordinary word (DKIM → « des KIM », DMARC → « des marques », qwen →
« Quinn », CPU → « CPP », UI → « l'ueil », Postgres → « Postgre », the personal
domains nech.pl/plnech.fr → « Neck.tl »). The fix follows the metric (low FP,
low FN), not the gut. See
`docs/research/2026-06-25-transliteration-forensics.md`.

### Added
- **7 real-misfire cases in the code-switch corpus** (`tests/data/codeswitch/`)
  — DKIM/DMARC, PII/privacy, qwen/build/CPU, UI, Postgres, the personal domains,
  and an **identity gate** for the user's own name. `must_contain` measures
  recall (FN); `must_not_contain` measures the legit-word trap we must NOT emit
  (FP — « des marques », « Bill », « Quinn » are all real tokens). Each case's
  note records *why* it is bias-only or lexicon-safe.
- **`vocab.txt` seeded with infra acronyms + identity** (local, gitignored) —
  DKIM/DMARC/SPF/DNS/PII, Postgres, and `nech.pl`/`plnech.fr`/`Nech`/
  `Paul-Louis Nech`/username, ridden at the prompt *tail* so they survive
  Whisper's 224-token truncation. Zero-FP (advisory bias), immediate.

### Fixed
- **`Postgre → postgres`** in the lexicon (`lexicon.py`) — the lone offender
  safe to rewrite deterministically, because « Postgre » is a non-word that is
  *never* intended (`\bPostgre\b` leaves `Postgres`/`PostgreSQL` untouched).
- **Over-seeding hallucination** (`seed_prompt.py`) — the GPU ablation caught the
  production prompt (manual + ~26 codebase auto-seeds, 747 chars) scoring *worse*
  than manual-only and hallucinating letter-spelled garbage (`J.V.U.K.W.N…`):
  `ALL_CAPS`/`CamelCase` identifiers near the 224-token ceiling teach the decoder
  to spell. New `_PROMPT_CHAR_BUDGET` (400) trims auto-seeds (least-important
  first) to a hard cap well under the tail-keep; the curated manual glossary is
  never dropped. Production prompt 747 → 376 chars; FULL went from 20/58 (one
  hallucination) to 21/58 pass, now *beating* manual-only.

### Measured (GPU box, 58 WAVs = 29 cases × 2 cross-lingual voices)
Ran it, didn't argue it (`scripts/measure_seed_ablation.py`, OFF/CURATED/FULL
ablation): on the new target errors, seeding **nearly doubled recall, 29 → 57%,
with FP held at 0%**. Rescues incl. `qwen`, `CPU`, `Postgres`, and the one that
mattered — **`Paul-Louis Nech`** (baseline heard « Paul Wienek »). All-case
recall 52 → 59%, leaks 4 → 3. High recall, low FP — the goal, with a number.

### Doctrine
- **Bias raises recall for free; rewriting risks FP — so this whole error class
  is bias-only.** The acronym/name misfires (« des marques » = DMARC, « Bill »
  = build, « Quinn » = qwen, « CPP » = C++) collapse into *legitimate* words, so
  a post-decode rewrite would be a false positive. The decoder `initial_prompt`
  can only nudge, never insert — it's the zero-FP lever. The lexicon stays
  nearly empty by design; only true non-words earn a rule.
- **The 224-token budget is the real constraint.** "Seed 10k tech words" is
  physically impossible (and hallucination-prone). The lever isn't volume, it's
  *selection* of the ~30 best slots — next, TF-IDF over the history DB to rank
  them from what the user actually says.

## Sprint 12 — 2026-06-25 · Une bulle par écran (multi-monitor finish)

The two `bubble_screen` modes deferred at v0.2.0 (Sprint 11), now landed — so
the multi-monitor story is complete instead of half-told.

### Added
- **Mirror the bubble on every screen** (`ui.py`, `daemon.py`, `settings.py`,
  `settings_ui.py`) — a new `bubble_screen: "all"` lights one bubble per monitor
  at once. The daemon's face is now a `BubbleGroup` that fans every call
  (`start_recording`/`set_partial`/`show_final`/…) out to the bubbles active for
  the take; "all" simply makes the active set *every* screen. A `@Slot hide()`
  fans the Wayland paste-hide out too, so **every** mirror yields keyboard focus
  before the paste — else it would land in whichever bubble still held focus, not
  your window. Single-screen modes light exactly one bubble, so a one-monitor
  setup is byte-for-byte the old behaviour, reached through the group.
- **Follow the active window's screen** (`ui.py`, `settings.py`,
  `settings_ui.py`) — `bubble_screen: "focus"` puts the bubble where your text is
  about to land. On X11 it maps the focused window's centre to a screen; on
  native Wayland, where a client can't read the focused window's geometry, it
  **degrades to the cursor's screen** (a reliable "where I'm working" proxy)
  rather than silently doing nothing — *a setting that no-ops is worse than
  absent*. Documented as such in the picker hint.

### Changed
- **The bubble's screen resolution is one shared function** (`ui.py`
  `resolve_screen`/`resolve_screens`) — the single Bubble and the BubbleGroup
  both route through it, so pin / cursor / focus / mirror can never mean two
  different things. All four modes resolve **fresh each take**, so the mode (the
  mirror included) applies live, no restart.

### Infra
- **Release notes come from the CHANGELOG, not the commit list** (`release.yml`)
  — `release.yml` now extracts the top `## …` section (same rule as
  `whatsnew.latest_section`) and publishes it via `--notes-file`, falling back to
  `--generate-notes` if there's no section. Published releases now read like the
  curated documentary the team writes.

## Sprint 11 — 2026-06-25 · La bulle prend vie (Bubble UX & engine-status pass)

First real-world run on the XPS22 (Arch, Plasma 6 Wayland, RTX 2060) surfaced a
batch of bubble-legibility papercuts (see `SPEC.md`). This sprint makes the
bubble *tell you what's happening*.

### Changed
- **Perceptual mic meter** (`audio.py`, `config.py`, SPEC §2) — the waveform was
  a linear `rms / 8000` over the full int16 range, so quiet/mid speech mapped to
  near-flat bars. Now a light noise gate + speech-scaled normalize + perceptual
  gamma (`LEVEL_NOISE_FLOOR` / `LEVEL_FULL_SCALE` / `LEVEL_GAMMA`): silence rests
  flat, soft speech still clearly moves the bars. The bars jumping *is* the "I
  hear you" cue, so this is also the start-of-recording feedback.
- **Bars encode the engine: green = GPU, blue = CPU** (`ui.py`, `tray.py`,
  `engine.py`, `daemon.py`, SPEC §5) — recording **and** processing bars (bubble
  *and* tray glyph) now take an ambient colour from the live backend, via a
  `backend_source` pull that mirrors `level_source`. `ResilientEngine` exposes
  `active_backend` ("gpu"/"cpu"); the session-sticky fallback means it goes blue
  exactly when the GPU has truly given up. The final flash is a brighter/whiter
  green ("landed"), error stays red. **This changes the default look** (blue →
  green while recording on GPU) — deliberate.
- **Default view is now `full`** (`settings.py`, SPEC §4) — a dictation tool
  should show your whole take; a long take elided to ~5 words starved context.
  `minimal` stays the opt-in discreet one-line pill (tray · *Réglages*).
- **Processing animation is a sweeping pulse** (`ui.py`, SPEC §3) — the idle
  breathing wave read as "barely alive"; processing now sends a bright pulse
  scanning across the bars, visually distinct from idle and the final flash.

### Added
- **Role phrase packs** (`rolepacks.py`, `quickchat.py`, `cheatsheet.py`,
  `onboarding.py`, #90, EPIC #88) — the "Ton rôle" onboarding axis (#80) now
  *does* something: picking a role activates a curated, bilingual built-in
  quick-chat pack (eng / product / design / marketing / strategy) without
  hand-writing a `phrasepack.json`. `quickchat.active_phrases()` composes the
  personal pack FIRST, then the role pack, so personal triggers win on collision
  (a seed you extend, never a cage). Built-in triggers are deliberately *more*
  conservative than personal ones (distinctive multi-word / acronym, never a
  bare common word) since they arrive from one tap rather than a trigger you
  typed — `fullmatch` anchoring + a misfire corpus over the whole catalogue keep
  prose that merely contains a trigger as text. Activated macros are
  discoverable in `tuparles cheatsheet`, and the onboarding preview now shows a
  **real** expansion (« lgtm » → LGTM 🚀) instead of naming the role. Pure-CPU.
- **A tray that breathes** (`tray.py`, `settings.py`, `settings_ui.py`) — the
  menubar glyph is now alive: a calm shallow breath (+ gentle bob) at rest, a
  livelier phase-shifted undulation while recording, and a travelling pulse
  while decoding — all in the engine colour. One ~10 Hz timer drives it. SNI
  trays ship each frame over DBus, so it's a `tray_animation` setting (default
  on; off = static glyph) — applied **live** (the Réglages `accepted` signal
  starts/stops the breath, no restart).
- **Optional start tick** (`cue.py`, `settings.py`, `settings_ui.py`) — a soft
  synthesized cue the instant capture goes live, for those who want an audible
  "speak now" on top of the visual cues. Opt-in (default off — a quiet local
  tool shouldn't beep); no new deps (synthesized through `sounddevice`).
- **Bubble screen (multi-monitor)** (`ui.py`, `settings.py`, `settings_ui.py`) —
  a `bubble_screen` setting + Réglages picker: **pin to a chosen monitor**
  (default `primary` — deterministic, identical to before on a single screen),
  or **follow the mouse** (the old behaviour). A pinned monitor that's been
  unplugged degrades to primary, never crashing a take. Read fresh on each
  appearance, so it applies on the next dictation — no restart. (Follow-focused-
  window and mirror-on-all deferred: focus-screen isn't reliably queryable on
  native Wayland, and mirroring touches the Wayland paste-hide path.)

### Fixed
- **Wayland bubble positioning** (`daemon.py`, `ui.py`, README, SPEC §1) — native
  Wayland compositors ignore client `move()`/`xprop`, centring the frameless
  bubble. The daemon now renders via XWayland (`QT_QPA_PLATFORM=xcb`) on a
  Wayland session so self-placement and all-desktops stickiness work again, and
  degrades honestly if forced to native Wayland (`_make_sticky` no-ops off xcb;
  a startup note instead of pretending). Cross-machine version of the per-box
  infra workaround.

### Infra
- **UTF-8 file I/O — Windows CI fixed** (`quickchat.py`, `vocab.py`,
  `seed_prompt.py`, `whatsnew.py`, `settings.py`, `telemetry/introspect.py`) —
  every `read_text`/`write_text` now passes `encoding="utf-8"`. On Windows the
  locale default (cp1252) choked on UTF-8 content: the example phrasepack
  failed to parse (red Windows matrix), and a `CHANGELOG`/`vocab.txt` with
  accents would have too. The JSON paths were ASCII-safe but are made explicit
  for uniformity. Pre-existing, surfaced by the cross-OS matrix.
- **Reconciled the modern-ydotool delivery tests** (`tests/test_delivery.py`) —
  Sprint 9's ydotool ≥1.0 support (evdev `<keycode>:<state>` pairs) shipped
  without updating the paste-combo tests, which still pinned the daemon-less
  `ctrl+v` argv and didn't control `_YDOTOOL_MODERN` (so they passed/failed by
  whether `ydotoold` was installed on the box). Tests now pin the backend
  explicitly and `TestYdotoolArgv` covers both generations.

## Sprint 10 — 2026-06-24 · Ton style (personalized casing) + le GPU qui revient

### Added
- **Onboarding — no-Qt text view + Réglages toggle** (`cli.py`,
  `settings_ui.py`, `daemon.py`, #80) — the personalization core is now
  *reachable*: `tuparles onboarding` (`--replay` to re-run) walks the four axes
  as a numbered terminal prompt, each choice shown beside its **real** live
  preview; Entrée leaves a setting untouched, `q` keeps the rest. The daemon
  prints a one-line first-launch nudge (gated by `should_show()`, so it stops
  once configured). `casing_style` also gets its Réglages picker, sharing the
  onboarding card's exact labels so the two surfaces can't disagree. This is the
  graceful-degradation half of the onboarding pair (Qt-or-terminal); the
  animated Qt carousel is still to come — first-launch *auto-surfacing* awaits
  it, the CLI is the manual + headless path today.
- **« Comment Tu Parles ? » onboarding — core** (`onboarding.py`, #80, EPIC
  #55) — the personalization front door: a first-launch / post-update card that
  offers four perso axes, each with a conservative default — **Ton style**
  (casing #120), **Ton rôle** (role pack #90), **Tes langues**, **Ta vue** — and
  becomes the first UI that writes `casing_style`, waking the re-case engine.
  Pure testable core (this commit): trigger logic (`axes(force=)`, tracked by
  `onboarding_done` + `onboarding_axes_seen` so a release that adds an axis
  re-surfaces only the new one; manual replay forces all), a `preview(key,
  value)` that runs the **real** engine so the card can't show a style the
  pipeline wouldn't produce, and `apply_choices` writing each choice to
  settings. Two views ride on top (next): the sleek animated Qt carousel + a
  no-Qt `tuparles onboarding` text fallback — graceful degradation made literal,
  same core/view split as the cheat-sheet (#83). Design note in `docs/research/`.
- **Voice-caps — region all-caps** (`syntax_features/caps.py`, #59, EPIC #53) —
  the second spoken-syntax family after quotes. Wrap a passage to SHOUT between
  a paired open/close, bilingual: "tout en majuscules … fin des majuscules" /
  "all caps … end caps"; the span is upper-cased and the trigger words removed.
  Safety is structural — **require-close**: a region fires only as a complete
  open…close pair, so a lone "tout en majuscules" stays literal text
  (deliberately more conservative than quotes' auto-close — an unclosed caps
  region would shout the rest of the take). A mode-switch close synonym
  ("en minuscules" / "minuscule" / "lowercase") ends the shout, safe because
  require-close ignores it without a preceding open. The misfire corpus
  ("je l'ai écrit en majuscule", …) is the load-bearing test. Composes with the
  #120 `lower` style for free — an all-caps run reads as an acronym to the
  guard. Deferred to a follow-up: next-word capitalize + the general dual-mode
  mode-switch engine (needs a mode register + the quasimode #62 for a safe
  next-word trigger).
- **Re-case engine — personalized-casing core** (`casing.py`, #120, EPIC #119)
  — *descriptive* casing: re-case the final text to the style you actually
  write in. `recase(text, style, *, protect=)` with styles `preserve` (default,
  pure identity — ships dark), `lower` (lowkey all-lowercase), `sentence`
  (Capitalize sentence starts, never down-case the middle so proper nouns
  survive), `upper`. Conservative model-free guards never re-case non-prose:
  URLs / emails / @handles, identifiers (camelCase, snake_case, digit-bearing),
  and ALL-CAPS acronyms. A `protect` predicate is the seam where smart
  proper-noun detection (#122) and the gazetteer (#116) plug in later. Wired as
  the **last** `pipeline.postprocess` stage; a new `casing_style` setting
  (default `preserve`) keeps it an identity until you opt in. "It's a setting."
  - **Honest limit until #122:** `lower` also lowercases proper nouns
    ("paris") and plural acronyms ("apis") — `str.isupper()` is False on
    "APIs". That's the lowkey aesthetic, opt-in, documented; not a bug.
  - Doctrine in action: sentence-case treats a terminator *behind a closing
    quote* (`he said "go."`) as **not** a boundary, so we never capitalize the
    next word on an ambiguous quote-internal period. A missed cosmetic beats a
    wrong rewrite — *when in doubt, it's text.*

### Infra
- **GPU CUDA stack repaired** (#124, Option 1 — venv patch) — `ctranslate2
  4.8.0` hard-imports `torch 2.1.0`, whose loader demanded the full CUDA
  **12.1** lib convoy while the installed `nvidia-cu12` stack was **12.9**
  (pulled by faster-whisper). Installed the missing 12.9 wheels (cupti +
  cufft / curand / cusolver / cusparse / nccl / nvtx / nvjitlink), leaning on
  CUDA minor-version forward-compat, so torch → ctranslate2 import again. These
  wheels are **off `poetry.lock`**; the durable fix (align torch to the
  ctranslate2 CUDA gen in `pyproject`, then re-lock) is tracked as **#124**.
  GPU verification deferred — laptop on battery (econ power mode).

## Sprint 9 — 2026-06-24 · Le pare-feu se branche (PII firewall, from core to live)

### Infra
- **Distro-portable install** (`install.sh`, `scripts/setup_wayland.sh`) — the
  installer no longer assumes apt. A small package-manager layer
  (`detect_pm` / `map_pkg` / `pkg_install`) maps the logical deps to apt /
  pacman / dnf / zypper names (`libopenblas-dev`↔`openblas`↔`openblas-devel`,
  `libportaudio2`↔`portaudio`), so Arch/Fedora/openSUSE install with the same
  one-liner. Desktop messaging is no longer GNOME-specific.
- **Modern ydotool support (Wayland delivery beyond Ubuntu)** (`delivery.py`,
  `scripts/setup_wayland.sh`) — Ubuntu ships ydotool 0.1.8 (daemon-less, `key`
  takes a `ctrl+v` chord string); ydotool ≥1.0 (Arch/Fedora) needs a running
  `ydotoold` and `key` takes `<keycode>:<state>` evdev pairs instead. Delivery
  now detects which CLI is present (via the `ydotoold` binary) and emits the
  right argv; `setup_wayland.sh` installs a `ydotoold` **user service** +
  `YDOTOOL_SOCKET` env (environment.d) when modern, and only cleans up the
  obsolete unit on the daemon-less path. Non-GNOME Wayland (KDE, etc.) now
  prints what it does for terminal paste instead of silently degrading.

### Added
- **PII deterministic core** (`src/tuparles/privacy/`, #103) — the
  high-assurance, no-model / no-torch layer: known secret prefixes + Shannon
  entropy, checksum-validated structured PII (`python-stdnum`: IBAN / FR NIR /
  Luhn), a Scunthorpe-safe normalized denylist, a frequency floor for
  aggregates, and a `scan` / `redact` orchestrator. Two safety tiers: `block`
  (precise enough to redact) vs `alert` (surfaced, never auto-redacted).
- **PII firewall wired into the live paths** (`privacy_policy.py`, #115) — the
  core now runs over the utterance persist path and the analytics tag cloud.
  Dictation is still pasted **verbatim**; only the *stored* transcript is
  minimized (block-tier `<KIND>` placeholders before `history.db`). A
  `Réglages › Confidentialité` toggle (`pii_redact_history`, default on) and a
  configurable analytics frequency floor (`pii_analytics_min_count`).
- **PII eval corpus + leakage harness** (`tests/data/pii/corpus.json`,
  `tests/test_pii_eval.py`, `privacy/eval.py`, #104) — 27 FR+EN red-team cases
  scoring two asymmetric metrics: LEAKAGE (a planted secret that survived — must
  be zero) and OVER-REDACTION (clean text wrongly masked — must be zero too,
  since the detectors are deterministic). Pure text, runs in the normal suite,
  so a privacy regression breaks CI. First run: **0% leakage, 0% over-redaction**.
- **Réglages › Pare-feu PII — denylist editor** (`PrivacyDialog`, #107) — a
  two-tier term editor (block = masked from the stored record, alert = surfaced
  but never auto-redacted) plus the analytics anonymity-floor knob. Pure
  `parse_terms` helper (one term per line, de-duped) is unit-tested; an
  offscreen-Qt round-trip pins that the dialog writes exactly the keys the
  engine reads. Operator profiles / faker / cloud-egress arrive with #105.

### Fixed
- **Card detector demoted Luhn from sole authority** (#104) — bare Luhn passes
  ~1-in-10 random digit strings, so a 15-digit order number was being masked as
  an Amex. Block-tier now also requires a real network IIN prefix + a length
  that network issues (Visa / MC / Amex / Discover / UnionPay / Diners / JCB).
  The eval caught this on its first run — exactly why "measure before you trust".

### Added
- **What's-new on update — core + `tuparles whatsnew`** (`whatsnew.py`, #82) —
  detects when the installed version differs from the last one you were shown and
  surfaces the top CHANGELOG section once; `tuparles whatsnew` shows it on demand.
  Pure + injectable (version + changelog text), reuses #86's version sense. The
  tray/dialog card that auto-pops on first launch after an update is a thin Qt
  follow-up on this core.
- **Dict-seed bias feed** (`seed_prompt.py`, #68) — Whisper's `initial_prompt`
  now folds the codebase's top dict-seed terms (from the cached EDA) in with your
  manual glossary, so the decoder spells `getFacetValues` right. Advisory only
  (it nudges, never forces), so it's on by default behind `dictseed_bias`. Manual
  glossary rides at the tail so it survives Whisper's 224-token tail-keep and wins
  dedup. The risky *post-correct* half is deferred to #69 — a transcript rewrite
  earns its place against the FP/FN harness first (a wrong autocorrect is worse
  than a visible mishear). Effectiveness will be measured there; this ships the
  safe, tested mechanism.
- **`tuparles report` — prefilled bug-report URL** (`bugreport.py`, #87) — builds
  a `github.com/PLNech/TuParles/issues/new?title=…&body=…` link with an
  auto-gathered environment block (version / Python / OS / Wayland-vs-X11) and
  opens it in the browser. No token, no API, no account data sent — a public repo
  can't ship a usable token, so the URL path is the honest answer (first piece of
  onboarding epic #55).
- **`tuparles update` — update checker** (`update_check.py`, #86) — queries the
  public GitHub Releases API (no token) and compares against the installed
  version. **Opt-in** (`update_check_enabled`, default off — a network call
  reveals you run the tool, so local-first means you choose); `tuparles update`
  always works manually. Pure version compare + injectable fetch (tests never
  touch the network); every failure path returns `None` so a dead check can't
  cost a launch.

### Added
- **Cheat-sheet core + `tuparles cheatsheet [query]`** (`cheatsheet.py`, #83) —
  one searchable, bilingual reference of every voice command and syntax phrase,
  **derived from the live grammar**: `commands.vocabulary()` (a new public view
  of the #41 meta-language), `punctuation.SPOKEN_TO_SYMBOL`, and a new
  `syntax.catalogue()` over the registered families — each family now carries
  its own `summary`/`triggers` help, co-located with its regex so it can't
  drift. Search is accent- and case-insensitive. A `humanize()` turns the
  punctuation regexes into readable phrases, guarded by a test that fails if a
  pattern grows a construct it can't render. Pure core; the tray/settings panel
  is a thin render over `entries()` (onboarding epic #55, blocks #85). The sheet
  also surfaces your own quick-chat macros (#89) once you have a pack, so a
  macro you defined is discoverable, not a secret you must remember.
- **Quick-chat / voice macros — engine + pack format** (`quickchat.py`, #89) —
  a SHORT spoken trigger expands to a curated text (CS-radio "enemy spotted"
  meets Dragon auto-texts). Pure anchored engine: a trigger fires only on a
  whole-take `fullmatch` (never a substring inside prose — *when in doubt it's
  text*, same doctrine as #41), with `<name>` template slots filled from what
  you say. The pack is a hand-editable `~/.config/tuparles/phrasepack.json`
  (`phrasepack.example.json` to copy), re-read every take like vocab. Safe-on
  (`quickchat_enabled`): an empty pack is a no-op, so it can't fire until you
  write a macro. Wired into the daemon between the command and delivery stages;
  the expansion is delivered and recorded like any dictation. Role packs (#90)
  and richer activation (#91) build on this core. 23 tests incl. a misfire corpus.
- **Spoken help — "que peux-tu faire ?"** (#85) — a new `help` voice command
  (a structurally-safe whitelist of distinctive multi-word phrases, FR+EN; never
  bare "aide"/"help", which collide with prose) pops the cheat-sheet as a
  fire-and-forget desktop notification. Shares the one `cheatsheet.as_text()`
  renderer with the CLI (a `brief` mode sized for the toast), so voice, terminal
  and the future panel can't show different help. No `notify-send` → the
  confirmation toast points at `tuparles cheatsheet`.

### Infra
- **CI off Node 20** (#43) — `actions/checkout@v4→v5` and `setup-python@v5→v6`
  (Node 24). GitHub force-deprecates Node 20 on runners in June 2026 and removes
  it 2026-09-16; this clears the warning spam and future-proofs the cross-OS matrix.
- **CI lint pinned to poetry.lock** (#43) — `ruff==0.9.10` + `mypy==2.1.0`
  installed explicitly, and `python-stdnum` added to the runner deps. An unpinned
  `ruff` had auto-bumped on the runner and failed the matrix on new `UP` rules in
  untouched files; CI lint now can't silently drift from local.
- **CI green again** (#43) — `main`'s matrix had been red for many commits
  (predating this sprint), each failing step masking the next. Full repair:
  (1) ran `ruff format` over the tree (a separate gate from `ruff check`);
  (2) `hotkey.py` `cast(Any, key.fileobj)` so the evdev-less type-check is
  consistent (evdev is an optional Linux dep absent on runners);
  (3) `mypy` `platform = "linux"` — the app is Unix-only (fcntl/evdev/X11), so
  type-checking for the deploy target stops Windows/macos cells flagging
  `fcntl.flock`; (4) `pytest.importorskip("PySide6")` guards on the Qt-touching
  tests (dashboard HTML, offscreen Controller, PrivacyDialog) so they skip on the
  Qt-less runners instead of erroring. The cross-OS matrix exists for the
  pure-python *runtime*; type/Qt concerns are pinned to the real target.

### Forensics
- **Mined a real greenfield take into the code-switch corpus** (#83 side-quest,
  `docs/research/2026-06-24-real-take-error-taxonomy.md`) — a ~250-word French
  monologue dictated with *zero* context (a `claude.ai/new` field) gave us the
  bare decoder's raw behaviour. Four cases added: the misfire `des APIs` →
  `des épiailles` (English plural acronym, the `-z` dissolving into `-ailles`)
  plus three survivals pinned against regression (`highscore`, `replayable`,
  `self-contained`). Corpus now 22 cases; await WAV-regen + GPU run (#52).
- **Corpus integrity guard** (`tests/test_codeswitch_corpus.py`) — pure, no-GPU.
  Found that the scorer's `normalize()` collapses hyphen/apostrophe to space, so
  a `must_contain` + `must_not_contain` reducing to the same tokens makes a case
  *impossible to pass* (`self-contained` vs `self contained`). The guard asserts
  that, plus unique ids and that every reference `text` passes its own gate.
- **Seeded the dict-seed prior** (#116, #117) — the proper-noun casualties
  (`Charlottesville`→`Charles de ville`, `Tombouctou`→`Tombout`) and the
  `épiailles` misfire argue for a **personal + register frequency prior**:
  bake an offline freq-ratio table (`wordfreq`/Lexique, frequencies-are-facts),
  TF-IDF the "uniquely yours" terms, RRF-fuse cold/warm/hot signals into
  Whisper's 224-token tail. The #54 EPIC's missing half, written up for #42.

### Doctrine
- **Minimize before persist, never before deliver.** The paste hot-path is
  sacred — you always get exactly what you said. The firewall shapes only what
  we keep, so a dictated secret lands in the focused app but never on disk.
- **Precision earns the right to redact.** Only checksum-validated / known-prefix
  spans carry block authority (~zero false positives); the statistical net
  (names, topics) stays alert-only until #106. Glue (settings-aware) lives one
  level out of the pure, rentable `privacy/` core.

### Research
- **The personal + register prior** (`docs/research/2026-06-24-real-take-error-taxonomy.md`)
  — mined a real greenfield take; the proper-noun casualties + the `épiailles`
  misfire argue for a frequency prior (`wordfreq` IDF + TF-IDF "uniquely yours"
  + RRF over cold/warm/hot signals into Whisper's 224-token tail). The #54 EPIC's
  missing half (#116 entity-aware seeding, #117 register prior).
- **Granola, in and out** (`docs/research/2026-06-24-granola-bridge-in-out.md`,
  #118) — the team records meetings in Granola, so: IN = mine that corpus (local
  cache, offline) as a dict-seed context source (the team's meetings teach
  TuParles its vocab); OUT = roundtable mode (#108/#38) as the sovereign
  note-taker (Granola's API is read-only — we export, not write-back). Plus 3
  links + tips + a privacy flag shared with the team.
- **Personalized casing — a new moat** (#119 epic → #120–123) — match the user's
  natural capitalization fingerprint (lowkey-lowercase / Proper / code-casual)
  instead of Whisper's one formal house style. Signal stack: explicit setting →
  current-box register (hot) → history profile (warm) → app-class → per-language.
  Safety crux: re-casing is a rewrite, so smart-lowercase must preserve proper
  nouns/acronyms (converges on #116's entity detection); default = preserve.

## Sprint 8 — 2026-06-24 · Cartographier les prochains fronts (research + roadmap)

### Research
- **Local PII firewall** (`docs/research/2026-06-24-local-pii-firewall.md`,
  #102) — three parallel research angles synthesized: rent detection
  (`python-stdnum` + ONNX GLiNER, no torch) + Presidio operators; own the spine
  (policy router, in-RAM map that never hits disk, fail-closed interlock,
  code-symbol allowlist from the dict-seed AST). Three layers / three safety
  semantics; sanitize-before-LLM as the new edge.
- **Roundtable speaker ID** (`docs/research/2026-06-24-roundtable-*.md`, #108) —
  diarization (pyannote community-1 + sherpa-onnx no-torch fallback),
  enrollment+ID (CAM++ + τ/δ abstain interlocks), name-from-ASR binding,
  DER/cpWER eval, GDPR Art.9 + EU AI Act "not remote" escape. A sherpa-onnx
  addendum folded into the diarization SOTA note (escapes the WhisperX torch-pin).

### Added
- **Roadmap**: two epics + 13 children (#102–#114), dependency-wired, phased
  MVPs and standalone entry points (#103 / #104 / #39 / #113). #39 refreshed to
  the diarization SOTA verdict.

### Doctrine
- **Cross-epic leverage**: build the PII firewall's erasure path first → the
  roundtable's biometric-delete (#112) is nearly free. The dict-seed AST (#54)
  feeds both the PII code-allowlist (#106) and the roundtable name-lexicon (#110).
- **Voiceprints are biometric PII** — the firewall's local-only / consent /
  easy-delete doctrine carries straight into roundtable mode.

## Sprint 7 — 2026-06-24 · Le miroir local

### Added
- **Telemetry primitives** (`src/tuparles/telemetry/`, #97) — a small modular
  layer mirroring `nlp/`: `event()` / `timer()` gated by a local opt-out, a
  sibling `events` table in the existing data store (additive migration,
  history's rows untouched), and `readout` aggregations. Synchronous writes;
  local-only by doctrine.
- **Feature instrumentation** (#98) — three discovery surfaces emit events:
  `command.fired`, `syntax.used` (only when a feature actually changed the
  text, via a pure `on_fire` hook threaded daemon → `postprocess` →
  `apply_syntax`, so the eval path stays side-effect-free), and
  `entry.dictation` (hotkey vs tray). Mode-switch waits on #47's feature.
- **nlp-over-introspection adapter** (#100) — utterances (`history.texts` →
  `message_documents`) yield a tag cloud + YAKE keyphrases; the event log is
  summarised by the readout. Degrades to empty (never crashes) without the
  `nlp` extras.
- **Analytics dashboard** (#101) — a tray *Analytics…* window, three views:
  *Ton usage* (feature counts + the discovery gap), *Ta voix* (tag cloud +
  keyphrases over your dictations), *Ton code* (the cached codebase EDA,
  rendered from disk — never computed live, so the GUI never freezes and #70
  isn't a blocker). Live re-analysis is a worker-thread fast-follow.

### Changed
- **Privacy is a setting** (#99) — a *Confidentialité* section in *Réglages*:
  default-on local usage tracking, a master kill-switch, and an "effacer mes
  statistiques" wipe behind a confirmation. Smart local default, total override.

### Doctrine
- **Telemetry is introspection, not analytics.** Single-user, local-only, no
  consent or transport layer to get wrong. The question it answers — *which
  features earn their place?* — feeds deletion-beats-addition.
- **Never freeze the GUI for data.** The corpus view renders cached JSON
  instead of building a 50k-term corpus on the GUI thread (the stall watchdog
  would catch it); the cheap views (usage, voice) stay synchronous.

## Sprint 6 — 2026-06-24 · Le moteur qui lit ton code

### Added
- **Corpus-analysis engine** (`src/tuparles/nlp/`, #64–#67) — the foundation of
  codebase-aware dict-seeding (#54). A source-agnostic pipeline: `sources`
  (code / text / chat-history adapters → a typed-term `Document`), `parse`
  (Python + Markdown ASTs with a hierarchical weight table — dep 10, def 6, H1
  5, ident 3, comment 1; manifests yield dep names; other languages a coarse
  sweep), `features` (per-term counts/salience/flags + peak TF-IDF), `signals`
  + `fuse` (symbol / TF-IDF / embedding rankers combined by RRF).
- **Three analysis engines** on that core (`nlp/engines/`): **dictseed** (#54 —
  `whisper_risk` × RRF prominence → STT seed candidates), **keywords** (YAKE +
  KeyBERT-method-on-fastembed + corpus tag clouds), **cluster** (KMeans themes).
- **First real EDA** on TuParles + PrivateCorpusB (51,652 terms, 39,342
  candidates): `scripts/nlp_eda.py`, `notebooks/dictseed_eda.ipynb`, and a build
  note (`docs/research/2026-06-24-codebase-aware-dict-seeding-eda.md`) seeding
  the blog (#42).

### Infra
- **Quality tooling** brought to the 2026 baseline: **mypy** (CI gate, Qt
  frontend grandfathered), **pytest-cov**, **pre-commit** (ruff + mypy +
  hygiene), stricter **ruff** (I/B/UP/SIM/C4/RUF). Whole tree mypy/ruff-clean.
- **Dependency groups**: light, portable NLP deps (markdown-it / scikit-learn /
  yake) in a CI-installed `nlp` group; heavy embedding backends (fastembed,
  sentence-transformers/torch) quarantined in an optional `embed` group, their
  tests behind an `embed` marker so the cross-OS matrix never touches torch.

### Doctrine
- **Own the spine, rent the algorithms** — no library models code symbols *and*
  their structural provenance, so we keep the thin typed-term/AST spine ours and
  rent TF-IDF/clustering/keyphrases from scikit-learn / YAKE / fastembed.
- **The corpus had opinions, measured before tuned:** raw symbol-salience is
  volume-biased (surfaces `const`/`std`/`the` on a big C++ repo); TF-IDF rescues
  it (0/15 top-list overlap); the three signals are near-independent (|corr|
  ≤0.15, Spearman vs embed ≤0.08) — which is exactly why RRF fusion pays. And
  the embedding **clusters the noise for free** (test/assert macros collapse
  into their own cluster), pointing at cluster-based denoising over a stoplist.

## Sprint 5 — 2026-06-24 · Mesurer le code-switch, et poser la grammaire parlée

### Added
- **Adversarial code-switch eval suite** (#51) — a reproducible yardstick for
  the bilingual moat. An 18-case corpus of FR-EN traps (English verb-borrows,
  cross-lingual homophones, mid-sentence switches, English numbers, acronyms),
  each declaring the token that *must survive* and the misfire it must *not*
  become — seeded with the real `fan out` → `fais un air` bug that prompted it.
  Multi-engine WAV generation (piper neural + espeak), cross-lingual voicing (a
  French voice on English tokens = the realistic trap), all ffmpeg-normalised
  to 16 kHz mono. Scoring = slot-gate + WER-trend. A GPU-gated integration test
  runs the full pipeline; the scorer + corpus integrity run in CI now.
- **Spoken-syntax core** (#57) — the framework every structured-dictation
  family plugs into: an ordered, settings-gated feature registry with a
  never-crash-the-take contract and a `SyntaxContext` that threads the
  output-format target. The first brick of the spoken-syntax moat (EPIC #53).
- **Spoken quotes** (#32) — first family on that core. Bilingual triggers
  (`ouvre/ferme les guillemets`, `open/close quote`, `unquote`, `entre
  guillemets`, bare `guillemets` auto-alternating, auto-close), configurable
  marks (straight default; guillemets with U+202F/U+00A0 spacing, or curly), and
  a structural pair-guard so a lone spoken "guillemets" stays text.

### Changed
- Extracted `pipeline.postprocess()` so the daemon and the eval harness run the
  *identical* text path (punctuation → lexicon → spoken-syntax → repeat-collapse)
  — a test that skipped post-processing would measure a fiction.
- **Project `CLAUDE.md`** added (#56): the docs-honesty duty (update docs +
  in-product help when big things ship) and the doctrines now guiding the moats.

### Doctrine
- **You can't improve a moat you can't measure.** The eval suite is the
  substrate the #49 fine-tune and #34 validation presuppose; synthesised
  franglais is a reproducible proxy, real recordings drop into the same scorer.
- **Safety is structural, and lives in the feature.** The syntax core provides
  the place to hang an interlock + the never-crash contract; each family brings
  its own (quotes' pair-guard). When in doubt, it's text.
- **"It's a setting" — smart default, total override.** Every syntax knob ships
  a sensible default and a Réglages toggle; we don't argue the One True Default.
- Design program tracked as four epics with dependency chains: spoken-syntax
  (#53), codebase-aware dict seeding (#54), agentic/MCP (#46), onboarding (#55).

## Sprint 4 — 2026-06-23 · La voix qui commande (sans le cloud)

### Added
- **Voice command meta-language** (#41) — a take is now either text *or* a
  small, fixed, deterministic edit command, never a probabilistic guess. The
  honest local answer to cloud "agent modes": no model, no round-trip, no
  surprises. Bilingual (FR + EN code-switch). Grammar: delete by
  word/char/line/all with degrees ("efface efface trois mots", repetition, or
  explicit count), `annule`/`undo` (chainable), `un peu plus`/`un peu moins`
  nudges the last edit, `ouvre un terminal`. Confirmation toast in the bubble.

### Doctrine
- **Command-vs-dictation safety is structural, not heuristic** (#41): delete
  requires a *doubled* trigger ("efface efface") — nobody doubles a verb in
  prose, so the doubling *is* the interlock. Plus a length guard (commands are
  terse) and a literal-escape ('dis "efface efface"') that fires only when the
  remainder would itself be a command. Bias is asymmetric and absolute: when in
  doubt, it's text. The test suite leads with an adversarial prose corpus that
  must all classify as non-commands — that corpus is the real spec.
- Edit execution reuses the paste backends (xdotool/ydotool) under the same
  best-effort contract: a failed keystroke is logged, never crashes the daemon.
- Design record: `docs/research/2026-06-23-voice-commands-design.md`. The
  held-modifier "command quasimode" and live/Wayland validation are the
  documented follow-up (#50, behind real-use validation #34).

## Sprint 3 — 2026-06-23 · Cap sur les réunions, et Wayland sans X11

### Added
- **Microphone selection** in *Réglages* — pick your input device instead of
  PortAudio's default ("the first mic isn't always the right one"). Stored by
  name (indices shuffle on Bluetooth/USB hotplug, names don't), re-resolved per
  take, falls back to the default if it vanished mid-session (#40)
- **Native Wayland (GNOME) support** (#1): evdev hotkey backend (reads
  `/dev/input` — Wayland never forwards global keys to clients; needs the
  `input` group), ydotool + wl-copy delivery (never types — ydotool assumes
  a US keymap and garbles azerty). Per-device modifier tracking: Ctrl on one
  keyboard never combines with Alt on another into a phantom combo; live device
  hotplug rescan.
- **GNOME focus-window extension** (`packaging/gnome-extension/`, #1): publishes
  the focused window's class on the session bus — the only way a Wayland client
  can read it — so paste picks Ctrl+Shift+V in terminals, Ctrl+V in apps.
  Graceful Ctrl+V fallback when absent. `scripts/setup_wayland.sh` does the
  one-time privileged setup (input group, uinput rule, wl-clipboard/ydotool,
  extension install), idempotent, refuses sudo.
- **Meeting note-taking research**: six verbatim SOTA briefs in
  `docs/research/` — commercial landscape (Granola/Otter/…), a close-range
  Granola deep-dive, speaker diarization (WhisperX + pyannote), local LLM
  summarization (Ollama, augment-my-notes), Linux dual-side capture (mic +
  monitor = free diarization), voice command-and-control (Dragon/Talon) — plus
  `SOURCES`. Opens the Sprint 3 backlog (#35-#42)

### Changed
- `delivery`/`hotkey` choose their backend from one `IS_WAYLAND` probe so they
  can't disagree. **X11 path unchanged** (byte-equivalent). `_TERMINALS` now
  also matches `gnome-terminal`/`org.gnome.console` (incidentally fixes X11
  detection) (#1)
- **README** told the truth again: code-switching is per-segment detection,
  not the removed detect-then-snap; documented the self-healing GPU

### Fixed
- **Wayland auto-paste landed nowhere** (#1). Root cause, proven after three
  wrong guesses (ydotool syntax, paste combo, device delay): the Qt bubble
  STEALS keyboard focus on Wayland — Mutter ignores the no-focus hints X11
  honours — so the ydotool paste fired into the bubble, not the user's window
  (measured 0/8 with the bubble up → 8/8 hidden). Fix: capture the focus class
  at take-START, and hide the bubble on the GUI thread right before the
  keystroke so focus returns to the target.
- **Self-healing CUDA**: a laptop suspend/resume invalidates the long-lived
  CUDA context — `nvidia-smi` stays happy but context creation throws
  `unknown error`, and the old design only fell back to CPU at *load* time, so
  every post-resume take silently yielded nothing. The engine now rebuilds the
  context on a decode failure (fresh context in-process) and only drops to
  qwen-CPU if that also fails (`ResilientEngine`)
- **CI was red** for four runs: the suite grew numpy-importing tests but CI
  installed only pytest+ruff → collection error. Now installs numpy

### Infra
- **CI is a cross-OS matrix**: ubuntu/macos/windows × py3.11/3.12 — proves the
  pure-python layer is portable. CUDA and the Qt/audio frontends can't run on
  hosted runners (no GPU, no display); they're validated locally

### Doctrine
- **Store hardware identities by stable name, not enumeration index** — indices
  shuffle on hotplug, names survive.
- **A long-lived GPU context is fragile across power events.** Resilience is
  rebuild-then-fallback, not load-time fallback alone. Forensic tell: a journal
  suspend/resume pair + a GUI stall at the resume timestamp names the cause.
- **Forensics before theory, again**: an evdev monitor and a focused-QLineEdit
  harness disproved the ydotool-syntax and device-delay theories and pinned the
  focus-theft. The memory note that *named* the wrong cause was corrected, not
  trusted.

## Sprint 2 — 2026-06-23 · Le grand débogage: code-switching réel, gel terrassé, voix sous contrôle

### Added
- Notification-area tray: Dicter, Copier la dernière, Historique submenu,
  Réglages…, Affichage complet toggle, À propos, Redémarrer, Quitter (#12)
- Settings dialog: searchable checklist of Whisper's 100 languages,
  selected-first, hot-reloaded per decode (#20)
- Local telemetry + `tuparles stats`: per-take audio/decode/deliver times,
  WPM, chars, detected language; schema migrates old DBs in place (#27)
- Vocab tooling — `tuparles vocab suggest|review|add`: mines your own
  history for tech tokens + proper nouns, suggestions-only, hot-reloaded (#22)
- Hold-to-talk: hold the combo past 0.5 s = PTT (release stops), tap still
  toggles; a hold never kills a take it didn't start (#23)
- Audio normalization before STT: peak-normalize + DC-offset removal so
  quiet takes decode better (no-op on loud audio, never clips)
- **Esc cancels an in-flight take**: discard audio, no decode/delivery;
  Ctrl+C intentionally left ungrabbed
- View toggle: minimal pill ↔ full wrapped text (#14)
- README refresh (GPU-first architecture, features, settings screenshot, CLI)

### Changed
- **Code-switching is real now**: multi-language selection →
  `multilingual=True` (per-segment language detection). Was forcing one
  language for the whole take, frenchifying the other ("can I switch to
  English" → "peux-je changer en anglais"). 1 selected = forced, 0 = auto,
  2+ = code-switch. Removed the detect-then-snap path (#20)
- Final decode runs through `BatchedInferencePipeline` (VAD-chunked,
  parallel) — long takes land in ~1 s instead of freezing for a minute (#26)
- Delivery: paste is unconditional for paste-destined text (long OR
  non-ASCII), never re-typed; clipboard is the guarantee
- Bubble follows the cursor's screen, sticky across all virtual desktops (#25)

### Fixed
- **The freeze saga** (#26, #29): paint-loop trim was O(n)·30fps →
  memoized bisect; partials capped at 800 chars; glossary prompt echo in
  the live preview dropped (#28); **paste-then-type-during-freeze** — a
  paste-destined text whose `xdotool key ctrl+v` timed out on a saturated
  X server fell back to re-typing 1127 accented chars → corruption + a
  3-min MappingNotify keymap storm; **non-ASCII typing** on a us-layout
  remapped the keymap per char, freezing the whole desktop
- Whisper repetition loops collapsed deterministically (#24)
- Historique submenu flash-and-close: never rebuild a DBus-exported menu
  while shown — eager, change-aware rebuild (#12)
- Keyboard lock during typing: explicit modifier keyup, dropped
  `--clearmodifiers` (xdotool#43) (#13)

### Infra
- Single-instance flock; in-place `execv` restart (take-safe); launch via
  `systemd-run --user` so stdout reaches journald; line-buffered stdout;
  GUI-stall watchdog prints `GUI stall: blocked ~Xs`
- Open-sourced: identity scrub (filter-repo mailmap), repo flipped PUBLIC,
  MIT, v0.1.0 release + `curl | bash` installer, GitHub Actions CI (#16-#19)

### Doctrine
- **No denoising**: Whisper is noise-robust by design; over-cleaning adds
  artifacts and hurts the decode. Quiet speech needs *level*, not cleaning.
- **No type-fallback for paste-destined text**: typing long/accented text
  on a mismatched layout corrupts it AND triggers the keymap-remap freeze.
- **`multilingual=True` is the code-switch switch**, not language-forcing.
- **Forensics before theory**: read the journal `take:` breakdown + history
  DB telemetry first; three freezes were misattributed before the journal
  named the real cause. faster-whisper exposes `avg_logprob`+word probs
  natively (no spaCy ever installed) — perplexity is one field away.

## Sprint 1 — 2026-06-11 · Première dictée: from empty dir to GPU-powered dictation

### Added
- Poetry scaffold, `src/tuparles` layout, architecture README (#scaffold)
- Bilingual spoken-punctuation post-processor with protected-phrase
  shielding ("virgule"→`,`, "rond-point" survives) — 27 tests (#punctuation)
- Demo spine daemon: Right Ctrl+Alt tap-toggle → mic capture → transcribe
  → punctuate → xdotool type into focus + clipboard (#1, #3-partial, #5)
- `GpuEngine`: persistent faster-whisper large-v3-turbo fp16 on the
  RTX 4080 — 29x realtime, ~1 s for a 20 s utterance (#spike)
- `QwenCpuEngine` fallback: vendored antirez/qwen-asr C binary (#spike)

### Fixed
- notify-send blocking daemon threads for 5 s (fire-and-forget Popen)
- Glued sentences from ASR ("question.Alors" → "question. Alors")
  without breaking filenames/decimals
- xdotool typing delay 12→2 ms (long transcripts felt like a UI freeze)

### Infra
- vendor/qwen-asr built from source (OpenBLAS, AVX); Qwen3-ASR-0.6B
  weights in models/ (both gitignored)
- Scoped permission: .claude/settings.local.json allows the vendored
  qwen_asr binary + its make builds, nothing broader
- cuBLAS/cuDNN via pip wheels with ctypes preload — no system CUDA

### Doctrine
- docs/spike-backend.md: full backend matrix. Whisper-family pays a fixed
  ~30 s encoder window per call on CPU; qwen scales with audio length;
  interactive streaming drowns on CPU. All moot once the RTX 4080 was
  discovered idle — GPU turbo is primary, CPU is fallback.
- Live partials design: re-decode the whole growing buffer ~1 Hz on GPU
  (≤1 s per call) instead of any VAD-segmentation pipeline.
