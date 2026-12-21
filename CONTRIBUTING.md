# Contributing to TuParles

Merci! This is a small, opinionated tool — contributions are welcome when
they keep it small and opinionated.

## Dev setup

```bash
git clone https://github.com/PLNech/TuParles && cd TuParles
# Lean install works on macOS and Linux. On Linux, add the GPU wheels and
# the Wayland chord: poetry install --with cuda --with wayland
poetry install
poetry run pytest
poetry run ruff check src tests scripts
```

The full app additionally needs the system deps and model weights —
`install.sh` is the reference for that. But you can work on most of the
codebase without ever loading a model.

## Architecture in one breath

`hotkey` fires → `daemon` orchestrates → `audio` records → `engine`
transcribes (NVIDIA faster-whisper, Apple Silicon mlx-whisper, then CPU) →
`punctuation` + `lexicon` + `repeats` post-process → `delivery` types into
focus → `history` remembers. `ui` (bubble) and `tray` watch via Qt signals.

## Testing philosophy

Two tiers, on purpose:

- **Pure layers** (`punctuation`, `lexicon`, `repeats`, `history`,
  `settings`): fully unit-tested, run everywhere, CI-gated. New
  post-processing logic MUST come with tests — including cases proving it
  *doesn't* fire on legitimate speech.
- **Hardware layers** (`engine`, `audio`, `ui`, `tray`, `hotkey`,
  `delivery`): exercised by humans dictating. CI can't hear you scream.

### Test in the launch context

A terminal smoke test inherits the terminal's environment *and* its TCC
identity. That is how the 2026-12-07 Mac Roman paste bug shipped, and how the
2026-12-21 Accessibility bug survived a green suite:

- **TCC keys grants to the requesting process and its code signature.**
  `poetry run tuparles doctor` from a terminal probes Terminal/Python's
  permissions, not TuParles.app's. The app's Réglages › Dev diagnostic (and
  the daemon's boot log) are the truth for the bundle.
- **Ad-hoc signatures get a cdhash designated requirement by default.**
  Rebuilding changes the cdhash, and macOS then keeps the old grant while
  System Settings still shows the switch ON (`tccd`: `Failed to match
  existing code requirement … cdhash H"…"`). `scripts/install_macos_app.sh`
  therefore signs *last* (after `Info.plist` and `Resources/` exist — signing
  earlier leaves `codesign --verify` failing "sealed resource is missing or
  invalid") and pins `designated => identifier "pl.nech.tuparles"`.
  `tuparles doctor` checks both the seal and the requirement.
- **A Deny is sticky.** macOS will not re-show a denied Input Monitoring or
  Accessibility prompt. `permissions.request_macos_permissions()` must be
  paired with opening the exact Settings pane (`permissions.GRANT_PANES`),
  which is what the tray and Dev-page « Demander les autorisations… » do.
- **Never depend on the tray being visible.** A menu-bar manager (Ice) can
  hide the status item in its hidden section. Readiness gaps therefore fire
  a native notification and a bubble notice, not just a tray tooltip.
- **Probe capabilities, not assumptions.** `capability.probe()` reports the
  fallback chains; `readiness.check()` turns dead chains and missing grants
  into actionable sentences. Add a unit test for the pure gap-to-message
  mapping (inject caps/grants) rather than mocking the desktop.
- Forensics live in `~/Library/Logs/TuParles/daemon.log`: `readiness:`,
  `capabilities:`, `deliver:` and `paste macOS échoué (…)` lines name the
  failing layer and the child's stderr.

## Doctrine (the opinions)

- **A wrong autocorrect is worse than a visible mishear.** Post-processing
  is conservative: deterministic, word-boundary-aware, protected-phrase
  shielded. If a rule needs a probability, it probably needs a rethink.
- **Local-only.** Nothing the user says ever leaves the machine. Features
  requiring cloud calls don't land.
- **Code-switching is a first-class citizen**, not an edge case. Test
  fixtures mix français and English on purpose.
- **The UI fades into the background.** No windows that steal focus, no
  configuration palaces. One bubble, one tray glyph.

## Releases

### Incremental dictation review on Apple Silicon

Before a release that changes Mac dictation finalization, run the paired local
benchmark on AC power with the intended MLX weights already cached.

```bash
poetry run python scripts/bench_incremental.py --stress --strict-quality --json-out /tmp/tuparles-incremental.json
```

Install Piper and ffmpeg locally and prepare the code-switch WAVs and both
Piper voices first. The benchmark runs offline. It caches the generated WAVs
in `tuparles-incremental-fixtures` under the system temporary directory.
Use `--fixture-dir` to choose a persistent cache.

The base run covers monologues, both switch directions and a spoken take over
120 seconds. `--stress` adds rapid switches within sentences, a French technical
monologue over 75 seconds and two monologues ending in rapid switches.
`--stress-only` runs just the two short switches and the technical monologue.
Review the per-case scores, fallbacks and finalization times in the JSON.
It omits transcript and prompt text. `--strict-quality` fails on any lost
required phrase, newly detected forbidden phrase or increased word error rate.
For the same model, case ID and PCM hash it also fails if incremental WER
exceeds the checked-in incremental result beyond the configured tolerance.
Check `historical_wer_match_count` before drawing conclusions about regressions.

The baseline replays the same one-second preview language probes on the production
20-second window before its timed full finalization, so sticky-language state
is comparable. Preview compute is reported separately. Each row includes a
SHA-256 of raw PCM for fixture matching. The stop-to-paste columns are
**estimates** using 0.12 s stop and 0.30 s delivery,
configurable with `--stop-s` and `--delivery-s`. No paste is performed or timed.
Use the same model, power state, and fixture cache when comparing revisions.
CI and release run the portable decoder and scoring tests plus `--self-test`.
The acoustic comparison needs Metal and runs locally.

To measure a real paste, start the updated TuParles app and run
`swift scripts/bench_mac_paste.swift` on macOS. Focus the blank editor,
dictate with the usual shortcut and let TuParles paste automatically.
The editor pairs new daemon timings with its own text insertion and first
draw on the same monotonic clock. The 500 ms target runs from the GUI stop
request through that draw. Hardware key latency and display compositing are
outside the measurement. Only matched timings go to stdout. Close the window
to end the test.

### Versioning

The version lives in `VERSION` (repo root) and nowhere else by hand.
`scripts/version.py` writes every surface and proves they agree:

```bash
poetry run python scripts/version.py bump minor  # VERSION, both pyprojects,
                                                 # packaged VERSION, poetry.lock,
                                                 # and the CHANGELOG header
poetry install                                   # re-stamp installed metadata
git add -A && git commit -m "release: v0.7.0"
git tag v0.7.0 && git push origin v0.7.0
```

`check` runs in CI (`tests/test_version.py`) and again on the pushed tag in
`release.yml` — a tag that disagrees with the code cannot publish. Semver:
breaking → major, new features → minor, fixes → patch. `bump` requires the
CHANGELOG's top section to be `## Unreleased — <title>`; it renames it to the
release header the notes are cut from.

## PRs

- Keep them scoped: one behavior change per PR.
- `pytest` + `ruff check` green.
- If you touched the UI, regenerate the README screens:
  `QT_QPA_PLATFORM=offscreen poetry run python scripts/readme_screens.py`
- Describe what you *heard* vs what *landed* for transcription-quality
  changes — real dictation samples beat synthetic ones.
