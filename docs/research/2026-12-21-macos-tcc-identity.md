# 2026-12-21 · Accessibility was on, the paste still failed

macOS (Darwin 25.6, M5 Max). Symptom: after the Le Carnet rebuild, dictation
wrote the transcript to the clipboard and stopped; Cmd+V by hand worked.
The log said `Quartz (event posting not authorized)` and
`osascript is not allowed to send keystrokes. (1002)`.

## What was actually wrong

Two independent faults, both hidden from the user:

1. **The bundle seal was invalid.** `scripts/install_macos_app.sh` ran
   `codesign` *before* it wrote `Info.plist`, `tuparles-boot.py` and the
   icon. `codesign --verify --deep --strict` answered `a sealed resource is
   missing or invalid`; `codesign -dv` said `Info.plist=not bound`.
2. **TCC grants were keyed to a stale cdhash.** An ad-hoc signature with
   only `--identifier` still gets `designated => cdhash H"…"`. The stored
   Accessibility grant matched `8097ffe…`; the installed binary was
   `08ddc1…`. `tccd` logged `Failed to match existing code requirement for
   subject pl.nech.tuparles and service kTCCServiceAccessibility` on every
   probe while System Settings showed the toggle on. Toggling it off/on
   edited the same stale requirement.

Three things made the hunt longer than it needed to be:

- **The tray was hidden.** Ice (`UseIceBar = 1`, `AutoRehide = 1`) parked
  TuParles' status item in its hidden section, so the Autorisations menu and
  its warning tooltip were unreachable.
- **The tray Restart was old code.** The running process predated the
  `execv` argv fix; clicking Restart raised
  `ValueError: execv() arg 2 first element cannot be empty` and kept the old
  process alive — so a permission re-check never happened.
- **`tuparles doctor` lied about grants.** Run from a terminal it probes the
  terminal/Python process's TCC identity, not the bundle's.

## The fix

- `scripts/install_macos_app.sh` signs **last** and pins
  `--requirements '=designated => identifier "pl.nech.tuparles"'`. The
  stable requirement survives rebuilds; `codesign --verify` passes.
- One-time migration for existing installs: `tccutil reset Accessibility
  pl.nech.tuparles` (+ `ListenEvent`), remove/re-add the app in System
  Settings.
- `permissions.request_macos_permissions()` re-runs what prompts macOS
  still shows and returns what remains; the tray and Réglages › Dev open
  `permissions.GRANT_PANES[label]` for a denied grant, since a Deny is
  sticky.
- `readiness.py` maps live grants + `capability.probe()` to actionable
  messages; daemon boot emits `readiness:`, a native notification and a
  bubble notice (never only the tray).
- `tuparles doctor` validates the seal + requirement and labels the CLI
  grant probe honestly; Réglages › Dev gets a live diagnostic panel.

## Lessons

Grants are tied to a *process and signature*, not a path or a neat app
name. Signing order and designated requirements are part of the product.
Diagnostics must probe the identity the user actually runs, and a warning
that only lives in a hidden tray or a log is not a warning.
