# OSS SOTA survey: input capture, tray/settings, at-rest crypto, cross-device

Date: 2026-11-01/02. Scope: ground a TuParles redesign of (a) global input/hotkey
capture, (b) tray & settings UI, (c) local at-rest encryption with runtime
decryption, plus the phone↔desktop interop axis. Platforms: macOS, Linux X11 and
Wayland. Maintenance judged live on 2026-11-01 (PyPI JSON upload timestamps,
GitHub API `pushed_at`/releases, GitLab on freedesktop/GNOME). Where a sweep
claim and a verifier disagreed, the verifier's number stands and is marked.

The house lens applied throughout: **GPU-or-CPU, never GPU-or-nothing** — every
recommended path has a runtime-detected fallback; **safety is structural, not
statistical** — hotkey/trust decisions are interlocks, not confidence scores;
**"it's a setting"** — every default ships with an override.

## TL;DR — recommended choices

| Need | Pick | Why (one line) |
|---|---|---|
| macOS hotkey (default) | Carbon `RegisterEventHotKey` via pyobjc-framework-Carbon | Zero TCC prompts, native press+release for hold-to-talk; TCC-free **proven live on macOS 26.6** during this survey. |
| macOS any-key / bare-modifier capture | `NSEvent` global monitor (or a dedicated-thread listen-only CGEventTap) | Observes without consuming; Accessibility grant only; avoids pynput's conflated-trust dead-listener. |
| macOS keep/replace pynput | Replace on macOS; keep for X11 | pynput conflates AXIsProcessTrusted with the actual grant, reports "ready" while deaf, and has a 4-year-open PySide6 crash (#511). |
| Linux hotkey (GNOME/KDE/Hyprland) | xdg-desktop-portal `GlobalShortcuts` | The freedesktop standard, ungated and default-on in GNOME 48+; KDE even resolves conflicts in the bind dialog. |
| Linux hotkey (sway/wlroots, no portal) | evdev layer (python-evdev) or `keyd listen`/`monitor` | No compositor-level Wayland shortcut protocol exists (MR 216 still an open RFC in Nov 2026); evdev is the universal fallback. |
| Text injection (Wayland) | wtype (wlroots/KDE) → ydotool/uinput (GNOME) → RemoteDesktop portal (GNOME, blessed) | Per-compositor chooser; wtype fails on Mutter, ydotool covers all but needs a udev rule. |
| Tray | Stay on Qt `QSystemTrayIcon`; optional pyobjc NSStatusItem override on macOS | Qt already speaks StatusNotifierItem on Linux and wraps NSStatusItem on macOS; pystray/rumps both want to own the run loop. |
| Settings | Qt sidebar (`QListWidget` + `QStackedWidget`) panes in a dedicated Réglages window | The Nextcloud Desktop pattern; tray stays a ≤8-item status surface, never a settings surface. |
| At-rest crypto (history.db) | SQLCipher via `sqlcipher3` 0.6.4 | Wheels for cp39–cp314 macOS arm64/universal2 + manylinux — no amalgamation vendoring needed; benched ~+15µs per take-append. |
| Key storage | `keyring` → OS keychain (Keychain / Secret Service / KWallet) | One 32-byte wrapping key at most once per boot; venv rebuilds don't re-prompt (ACL keyed to code identity). |
| Envelope layer | `cryptography` (Fernet / AES-256-GCM + HKDF; scrypt for the passphrase tier) | Audited, monthly-active, no DE dependency; HKDF derives per-purpose keys from the one master key. |
| Exports/backup | `pyrage` (age format) | Interoperable, non-Python-only format a future phone app or the `age` CLI can open. |
| Phone↔desktop | KDE Connect protocol via `pykdeconnect` (write your own clipboard/share-text plugins) + `whisperIME` (MIT) on Android | kdeconnect-cli macOS is a dead end; pykdeconnect has battery/ping only — clipboard/share must be written; FUTO Voice Input is license-incompatible.

---

## 1. Global input / hotkey capture — macOS

### 1.1 Candidates

**pynput (status quo, audited).** Cross-platform listener; on macOS a Quartz
CGEventTap (`lib/pynput/_util/darwin.py`, verified at master): listen-only tap
unless suppress/intercept; `IS_TRUSTED = HIServices.AXIsProcessTrusted()` before
entering the run loop; if untrusted it logs one warning and still calls
`_mark_ready()` — the listener thread reports ready and runs forever, deaf.
Two structural problems: (1) it checks the *Accessibility* API while a
listen-only keyboard tap on 10.15+ actually needs the separate *Input
Monitoring* grant (kTCCServiceListenEvent) — "trusted" and "receiving events"
are different facts and pynput conflates them; (2) from the app side there is
no exception, no callback, no pollable state. Maintenance: 1.8.2 (PyPI
2026-05-12), alive but single-maintainer; **169 open issues (verifier: sweep
said 203)**. Known open bug **#511 — PySide6/Qt6 keyboard-listener crash — was
filed 2022-10-24, not 2025 (verifier), and is still open**: a four-year-old
unfixed interaction with exactly our tray process shape. The injected-event
check (`kCGEventSourceUnixProcessID != 0`) that guards against seeing your own
simulated keystrokes is real in 1.8.x — carry that idea into any homegrown tap.

**PyObjC NSEvent global/local monitors** (`pyobjc-framework-Cocoa` 13.0,
2026-10-30 — the healthiest binding in this survey, MIT). AppKit-native:
`addGlobalMonitorForEventsMatchingMask` delivers other apps' keyDown/keyUp on
your main run loop; `addLocalMonitor` covers events while your own window has
focus (needed for PTT while the bubble/wizard is up). Zero extra threads —
callbacks ride the NSApplication loop PySide6 already runs. Observes only (no
consume), which for a dictation trigger is usually a feature. Bare-modifier
hold (right-Cmd alone) is visible through monitors. One TCC service:
Accessibility. After the grant, recreate the monitor (or restart) before events
flow — build that into the permission gate.

**Carbon `RegisterEventHotKey` via `pyobjc-framework-Carbon` 13.0** — the
Handy/Tauri pattern in Python. Register a modifier+key combo with
`InstallEventHandler` on `GetApplicationEventTarget`, listening for
`kEventHotKeyPressed`/`kEventHotKeyReleased` (the Rust `global-hotkey` crate
behind Tauri's plugin does exactly this; crate is Apache-2.0 OR MIT, pushed
2026-10-26). Headline: **zero TCC** — no prompt, no restart dance, native
press+release for push-to-talk. **Proven live on macOS 26.6 (build 25G72)
during this survey**: a 10-line C probe registering Cmd+Shift+Esc returned
noErr with no prompt, in a context that also preflighted listen/post access.
Costs: cannot register bare modifiers or Fn/Globe; combo is consumed globally;
no left/right modifier distinction; the kEvent* constants are `ignore`d in the
fwinfo, so a ~10-line shim defines their four-char values.

**Direct CGEventTap on `pyobjc-framework-Quartz`** (the KeyCastr/VoiceInk/
Hammerspoon pattern). Keep the mechanism, drop the wrapper: your own
CFMachPort tap at `kCGSessionEventTap`, listen-only or consuming, run on a
dedicated thread. Reference structure worth copying from VoiceInk (GPL-3.0 —
verifier; not MIT as first claimed): `ShortcutMonitor.swift` explicitly handles
`tapDisabledByTimeout` / `tapDisabledByUserInput` (macOS silently disables a
tap whose handler stalls) with re-enable, recovery timers and generation
counters, plus health-check tap recreation for the dead-tap-created-pre-grant
case; `ShortcutDiagnostics.swift` logs `CGPreflightListenEventAccess()` /
`CGPreflightPostEventAccess()` / SecureInput PID as three separate axes.
KeyCastr (BSD-3, pushed 2026-09-07) adds a load-bearing trick: **a tap on
kCGEventFlagsChanged alone can succeed without permission — probe by tapping
keydown to detect a missing Input Monitoring grant**. skhd is in maintenance
mode; don't cite it as SOTA.

**`keyboard` (PyPI): negative result.** 0.13.5, 2020-03-23, no release in six
years, **399 open issues (verifier: sweep said 415)**; description now reads
"Windows and Linux" — macOS effectively dropped. Excluded on evidence.

**rumps, global-hotkey crate.** rumps is a tray framework, not an input
mechanism (see §2). The `global-hotkey` crate is not a Python dependency — its
value is the design blueprint: Carbon combo by default, CGEventTap only for
media keys, opt-in escalation.

### 1.2 macOS platform realities (TCC)

- **Service mapping.** Listen-only CGEventTap receiving keyboard events →
  *Input Monitoring* (kTCCServiceListenEvent, split from Accessibility in
  10.15) — stated by KeyCastr's README and corroborated by VoiceInk's
  three-axis preflight. Consuming taps and `CGEventPost` → *Accessibility*.
  NSEvent global monitor for key events → Accessibility. Carbon
  RegisterEventHotKey → nothing. pynput's trust check queries Accessibility
  while its default tap needs Input Monitoring — the exact mechanism behind
  "granted Accessibility, still deaf".
- **Silent-deaf is intrinsic.** An unprivileged process gets a structurally
  valid tap that simply never receives keyboard events; pynput additionally
  marks itself ready. Any redesign needs a liveness heartbeat
  (CGEventTapIsEnabled polling, "any event within N seconds" heuristics) and a
  permission gate that names the correct System Settings pane per mechanism.
- **Identity and grant persistence.** For a venv-run script the grant attaches
  to the interpreter binary; ad-hoc-signed binaries are keyed by cdhash, so
  every rebuild or interpreter upgrade re-prompts. A py2app LSUIElement bundle
  with a stable bundle ID and stable signing identity (Developer ID, or a
  consistently-used self-signed cert) is what makes grants persist.
- **The Sequoia monthly-reprompt story is screen-recording-only**
  (replayd/ScreenCaptureApprovals.plist, Lapcat Sept 2024). Accessibility and
  Input Monitoring grants are not re-prompted monthly; don't design around
  that myth.
- **Secure Keyboard Entry** (Terminal menu item) starves listen-only taps of
  keystrokes typed in that app — troubleshooting-doc material.
- **Architecture that falls out** (the Handy/KeyCastr/VoiceInk consensus):
  default push-to-talk via Carbon (permission-free, press+release), opt-in
  any-key/bare-modifier via NSEvent monitor or dedicated-thread tap with
  Input-Monitoring-aware diagnostics, Accessibility granted once for text
  insertion — requested when first needed, not at first launch.

---

## 2. Global input / hotkey capture — Linux (X11 and Wayland)

### 2.1 Candidates

**XDG Desktop Portal `GlobalShortcuts`** (`org.freedesktop.portal.GlobalShortcuts`).
The freedesktop-standard D-Bus interface: create a session, `BindShortcuts`
with a shortcut list; the DE backend shows a consent/registration UI and the
compositor fires Activated/Deactivated. Implementable in-process from Python
(dbus-next/sdbus) or Qt (QDBus). No root, no `/dev/input` group, no grab
conflicts, and the only mechanism where the DE resolves conflicts for you —
**verified in xdg-desktop-portal-kde `src/globalshortcuts.cpp`**: the
BindShortcuts dialog carries GlobalConflict/StandardConflict/InternalConflict
roles fed by `KGlobalAccel::isGlobalShortcutAvailable()`, with an override
tooltip. Coverage: KDE since Plasma 6.0; GNOME since 49 (backend
`src/globalshortcuts.c`, added Feb 2025 — **verified ungated and default-on**:
no flatpak-only check, no experimental flag in the source at main; non-flatpak
apps just need a .desktop file for identity); Hyprland (portal backend pushed
2026-11-01). **Not** xdg-desktop-portal-wlr — sway/wlroots have no portal
shortcut path (open issue updated 2026-10-08; sway closed #8062 in Mar 2024
deferring to a wayland-protocols protocol that still doesn't exist). Portal
daemon: 1.22.1 (2026-06-17), repo pushed 2026-10-30. LGPL-2.1 (calling over
D-Bus imposes no license obligation).

**GNOME conflict behavior — verified in code, and it is the opposite of KDE's.**
In gnome-shell `js/ui/shellDBus.js`, `_grabAcceleratorForSender` maps failure
to `Meta.KeyBindingAction.NONE` and the D-Bus reply simply carries 0 — silent
zero, no dialog, no OSD. Consumers must treat action id 0 as "chord
unavailable" and surface their own UI. (Same silent shape on X11: mutter #5050,
open since 2026-09-14 — `meta_change_keygrab()` discards XIGrabKeycode
BadAccess, so a chord owned by another client appears bound and never fires.
Wayland unaffected.)

**keyd (rvaiya/keyd)** — evdev-grab daemon that re-injects via uinput;
compositor-agnostic (X11, GNOME/KDE Wayland, sway/Hyprland, bare VT). MIT,
v2.6.0 (2025-12-19), pushed 2026-06-01, 6.1k stars. Integration seams, pinned
from source: `keyd monitor` emits `<devname>\t<devid>\t<keyname> <down|up>`
lines (line-buffered, ANSI suppressed when piped); `keyd listen` emits
`+<layer>` / `-<layer>` / `/<layout>` on layer-state changes — **layer state
only, not per-key events**. No stability guarantee is documented; pin to a
known keyd version and parse tolerantly. Per-app mapping works on GNOME
Wayland through GNOME 49 via a bundled shell extension (`keyd-application-mapper`).

**python-evdev** (the current TuParles approach) — kernel evdev bindings,
optionally EVIOCGRAB for exclusive reads. v2.0.0 (2026-08-23, BSD-3, Python
≥3.11), active. Legitimate and compositor-agnostic, but the
highest-maintenance path: input group or udev rule, grab-without-reinjection
starves the compositor, hot-plug is yours, and it cannot inject text. Keep as
the Wayland fallback layer, not the primary. (input-remapper, GPL-3.0, pushed
2026-10-21, is the reference codebase to lift evdev/uinput plumbing from —
same license as TuParles. swhkd is a design reference only: its root/setuid
daemon is the anti-pattern for an always-running personal daemon.)

**Text injection, per compositor.** `wtype` (MIT, pushed 2026-10-20) types via
`zwp_virtual_keyboard_manager_v1` — clean on sway/wlroots/KDE, **does not work
on GNOME/Mutter** (protocol not exposed to clients). `ydotool` (AGPL-3.0 —
subprocess-invocation is fine for GPL-3.0, never vendor) injects via uinput
through `ydotoold` — covers everything including GNOME, but needs uinput
privileges (udev rule preferred). The **RemoteDesktop portal** is the
GNOME-blessed injection path (per-session consent; pairs with GlobalShortcuts
sessions). The oft-cited "Mutter regression swallowed ydotool chords, closed
2026-05" could not be located as a ydotool issue; the nearest real event is
mutter **#4590** — an AT-SPI key-watcher (Orca) permagrab, fixed by MR !4883
merged 2026-05-25, shipping ~50.2/51.alpha. Treat that attribution as
corrected: don't pin ydotool versions against it; do keep a smoke test.
X11 keeps xdotool.

**pynput on Linux** — X11-only in practice. The Wayland wound is five years
old, not two (verifier): "Wayland backend" is **#331, open since 2020-12-17**;
"keyboard listener doesnt work on wayland (even with uinput)" is **#628**
(2025-02-15); the uinput backend is broken at the ready-signal level — **#685
"uinput listener.wait() hangs, missing self._mark_ready() in _run"**
(2026-08-01) — all still open. Treat Wayland as unsupported; keep pynput for
X11 only. 1.8.2 (2026-05-12), LGPL-3.

### 2.2 Linux platform realities (Wayland)

1. **Three viable patterns, and they compose**: portal GlobalShortcuts
   (standard, now real on GNOME/KDE/Hyprland); evdev grab + uinput reinjection
   (universal: keyd, input-remapper, swhkd); per-compositor protocols for
   injection (wtype on wlroots/KDE, RemoteDesktop on GNOME). There is still
   **no compositor-level Wayland global-shortcut protocol**: wayland-protocols
   MR 216 ("action binder") is open, unrebased, labeled "Needs acks /
   implementations / review" as of 2026-06 — which is why sway said "wait for
   the protocol" and closed the issue.
2. **Recommendation: portal-first with runtime detection**, evdev/keyd as the
   fallback — the GPU-or-CPU house style applied to input. On GNOME, treat
   action id 0 from grab as "taken, surface your own conflict UI"; on KDE the
   portal dialog does it for you.
3. **The price list replaces TCC**: portal consent dialog (one-time, per-app),
   udev rule for uinput (ydotool/keyd), or input-group membership for raw
   evdev — note the input group is broader than it looks: it is keylogging
   over every device. None require the app itself to run privileged.
4. **Prior art worth a read before finalizing the hotkey module**: numen
   (git.sr.ht/~geb/numen, voice control on Wayland) solves this exact matrix.

---

## 3. Tray & settings UI

### 3.1 Tray candidates

**QSystemTrayIcon (Qt via PySide6) — the baseline to keep.** On Linux Qt speaks
StatusNotifierItem natively (KDE, Ubuntu-GNOME with AppIndicator, waybar-style
wlroots setups; XEmbed fallback on X11), on macOS it wraps NSStatusItem
(use template icons for light/dark menu bars). PySide6 6.12.0 uploaded
**2026-10-08** and PyQt6 6.12.0 **2026-10-28** (verifier: the sweep had the two
dates swapped). LGPL-3 (PySide6) is fine for GPL-3.0. Known long-lived macOS
papercuts still open: QTBUG-113861 (tray not responding to actions),
QTBUG-70039 (menu doesn't dismiss on outside click).

**pystray** — minimal cross-platform tray with per-platform backends
(`_darwin.py` NSStatusItem, `_appindicator.py` SNI, `_xorg.py` XEmbed…).
Effectively maintenance-mode: last release 0.19.5 (2023-09-17), last commit
2025-03-27, **27 open issues (verifier: sweep said 44)**, no Qt backend — it
would run on its own thread next to Qt's, a classic DBus/NSStatusItem deadlock
source. Adds nothing Qt doesn't do. Excluded.

**rumps** — macOS-only native NSStatusItem/NSMenu wrapper, true AppKit menus.
Repo active (last push 2026-02-27) but **PyPI frozen at 0.4.0 (2022-10-15),
zero git tags**; the whole post-2022 delta is small and enumerable — slider
fixes (2022-12), `showMenu()` (2023-03), TextFieldMenuItem (commit 2025-11-13,
merged to master **2026-02-27** via PR #226). Pinning to git HEAD is safe and
low-risk. Structural catch: `rumps.App.run()` must own the process's main
thread — it cannot be embedded in a PySide6 app, only shipped as a separate
macOS-only front process. Worth it only if the Qt tray papercuts actually bite.

**The hybrid pattern (Nextcloud Desktop's)** — one generic Qt tray plus a
small native override where it matters: Nextcloud (v35.0.1, 2026-10-29) keeps
a QSystemTrayIcon tray AND a `src/gui/macOS/trayaccountpopup/` native
subsystem. In Python the macOS override is ~100 lines of pyobjc
(`NSStatusBar.systemStatusBar().statusItemWithLength_`, NSMenu, template
NSImage); Linux keeps Qt's SNI implementation rather than hand-rolled DBus.
Both layers share one MenuModel abstraction, chosen at runtime — the same
GPU-or-CPU discipline. Cost: you own the abstraction and pyobjc memory
management.

### 3.2 Tray platform realities

- **Wayland has no tray protocol, period.** The only mechanism is
  StatusNotifierItem over D-Bus, and it works only where the shell implements
  it: KDE natively; **GNOME not at all in core** — verified at gnome-shell
  @main (no tray component in `js/ui` or `js/dbusServices`); XEmbed support
  was removed in GNOME 45 and SNI has not landed through the current release,
  so `ubuntu/gnome-shell-extension-appindicator` (GPL-2.0, v66 released
  2026-09-22, pushed 2026-10-05) remains mandatory on stock GNOME. No Python
  library can change this — it is shell policy.
- **Correct product behavior: detect, don't assume.** Watch
  `org.freedesktop.StatusNotifierWatcher` on the bus; if no SNI host is
  present, degrade gracefully — first-run hint, register shortcuts through the
  portal dialog, expose settings via a notification. An invisible tray icon is
  a silent failure, the thing we never ship.
- **Licensing**: LGPL (PySide6, pystray) and BSD (rumps) fine to link;
  GSConnect/KDE Connect code is GPL-2.0 — take the protocol, not the code,
  into an independent Python client.

### 3.3 Settings UI — the convention the polished daemons share

Verified-active references (all pushed within the last month of 2026-11-01):
Nextcloud Desktop (Qt, C++), Stats (macOS, 43k stars, MIT, v3.0.24
2026-11-01), Ice (macOS, 29.9k stars, GPL-3.0), KDE Connect (Kirigami/QML +
KCM modules). The distilled convention:

- Settings live in a **dedicated window** (Cmd+, on macOS, tray item
  elsewhere) — never in the tray menu.
- **Panes behind a sidebar or tabs** once you exceed a handful. In
  Qt-Widgets terms: `QListWidget` + `QStackedWidget` — the pattern is
  concretely demonstrated only by Nextcloud's C++ `.ui` panes
  (general/advanced/account settings); KDE Connect's split is Kirigami/QML and
  its desktop settings are KCM modules, neither directly liftable.
- **Tray menu stays under ~8 items** and is a status surface: state,
  start/stop, last-result quick-copy, Réglages, Quit.
- **Every tray toggle mirrors one settings boolean** — no second source of
  truth ("it's a setting" in reverse).
- Gap honestly stated: none of the four references ships per-pane
  help/cheat-sheet integration the way EPIC #55 wants. The
  cheat-sheet-per-pane pattern is TuParles' own to build.

For TuParles: split the current single dialog into panes (Engine, Hotkey,
Corrections, Privacy) behind a sidebar as settings grow; keep Qt. Nothing here
requires leaving Qt.

---

## 4. Local at-rest encryption with runtime decryption

### 4.1 Candidates

**keyring (+ SecretStorage)** — the de-facto Python front-end to OS credential
stores: macOS Keychain (Security.framework), Windows Credential Locker, and on
Linux the freedesktop Secret Service API (SecretStorage 3.5.0, 2025-11-23 +
jeepney) or KWallet. `keyring` 25.7.0 (2025-11-16), repo pushed 2026-10-29;
`keyring diagnose` reports the picked backend. Role in the design: store ONE
32-byte random wrapping key — never the data. Live characterization done on
macOS 26.6 during this survey: venvs symlink the unchanged Apple-signed
interpreter, so **venv rebuilds do not re-prompt** (keychain ACL is keyed to
code identity, not path); prompts occur when the signing identity changes
(adhoc/self-built interpreters, PyInstaller bundles — jaraco/keyring#629), and
locked-keychain headless contexts fail with -25308 (#188, #302, #249).

**SQLCipher via `sqlcipher3`** — transparent AES-256 page-level encryption for
SQLite (per-page random IV + HMAC-SHA512 verified on read, salted PBKDF2-SHA512
key derivation; raw 32-byte key skips the KDF). SQLCipher v4.20.0 released
2026-10-27 (BSD-3); `sqlcipher3` 0.6.4 (2026-10-13, Zlib) — **ships prebuilt
wheels for cp39–cp314 including macOS arm64, universal2 and x86_64 plus
manylinux/musllinux/win** (verifier: the "vendor the amalgamation" plan is
obsolete for standard Pythons; `brew install sqlcipher` 4.20.0 exists for
source builds). Same DB-API as `sqlite3` — `history.py` changes its import and
adds `PRAGMA key`. **Avoid pysqlcipher3** (1.2.0, 2023-01, SQLCipher 3.x —
stale). Precedent: Signal Desktop, Standard Notes and Notesnook all encrypt
their local store with SQLCipher + key in the OS keychain.

**`cryptography` 50.0.2 (2026-09-30, Apache-2.0/BSD)** — the envelope layer:
Fernet (versioned, tamper-evident; leaks creation timestamps and is AES-128 —
use AES-256-GCM from hazmat if you want parity with SQLCipher) for corpus
blobs and exports; HKDF to derive independent per-purpose sub-keys from the
one master key; scrypt for the passphrase fallback tier. Wheels: Linux
x86_64/aarch64 fine; **macOS wheels are Apple-silicon-only — no universal2,
no Intel x86_64 for the current release** (verifier; an Intel Mac must build
from source with a Rust toolchain). The safest maintenance bet in the survey.

**PyNaCl 1.6.2** — fine but redundant given `cryptography`; its SecretStream
(chunked AEAD) is the one thing worth keeping in the back pocket for streamed
audio exports. Pick one primitive layer; consistency beats cleverness.

**age/rage via `pyrage` 1.4.0 (2026-08-23)** — the modern file-encryption
format (X25519 or passphrase/scrypt); rage is MIT OR Apache-2.0 (verifier —
sweep listed only Apache). Interoperable exports a future phone app or the
`age` CLI can open; passphrase mode doubles as the user-facing "export my
data, encrypted" Réglages feature. Optional extra, not a runtime dep.

**argon2-cffi 25.1.0** — Argon2id for the no-keychain tier. `cryptography`'s
scrypt does the same job with zero extra deps; add only if you want
memory-hardness tuning.

### 4.2 The recommended composition (what the ecosystem converged on)

One 32-byte master key generated at first run, stored in the OS keychain under
the TuParles service. HKDF-expand per purpose (history / voice profile /
corpus). `history.db` → SQLCipher with a raw-hex key PRAGMA. TF-IDF corpus and
exports → Fernet or age files. Voice profiles: encrypt the derived
config/corpus JSON, never model weights. **What stays plain**: directory
names, DB filename, model weights, non-sensitive metadata — encrypting
filenames or multi-GB public weights is cost with zero threat-model coverage.
Decrypt at runtime only; never write a plaintext key to disk or a log.
This is exactly the Signal Desktop / Standard Notes / Notesnook architecture.

**Measured on the TuParles workload shape** (local micro-bench, Apple Silicon,
SQLCipher 4.20.0, WAL, 4KB pages, default 256k-iteration KDF; schema =
takes with indexed ts, ~200B text; 20k bulk rows + 2000 commit-per-row
appends):

| Operation | plain | SQLCipher | Verdict |
|---|---|---|---|
| 2000 small appends (1 txn each) | 0.059 s | 0.090 s | ~+15 µs per take — invisible at dictation rates |
| 20k-row bulk insert | 0.063 s | 0.079 s | +25%, one-shot |
| DB size | 5.57 MB | 5.81 MB | +4.3% |
| Indexed range search (200 q) | 0.033–0.040 s | 0.042–0.043 s | ~1.2×, sub-ms/query — "search over decrypted pages is normal speed" holds |
| LIKE full scan (20 q / 5.6 MB) | 0.126–0.132 s | 0.213–0.216 s | ~+65% per-page AES+HMAC; still ~10 ms/query at this size |
| Per-connection open | ~0 ms | ~37 ms (raw key) / ~135 ms (passphrase KDF) | cache the raw key from keyring; a daemon opens once |

No public benchmark exists for this exact shape elsewhere — the often-quoted
"5–15%" figure is community folklore, not current Zetetic docs. Budget ~1.5×
on full scans, +4% disk. Repeat the bench on the RTX-4080 Linux box with fsync
pressure before shipping the switch (measure before you trust).

### 4.3 Platform realities

- **macOS**: Keychain + FileVault is the at-rest baseline; the encryption
  layer defends the backup/sync/theft cases on top. Keychain items created by
  your binary read silently; a rebuilt binary with a changed signature
  triggers a one-time allow prompt (see §4.1 live characterization).
- **Linux GNOME/KDE**: Secret Service via PAM-unlocked gnome-keyring/kwallet —
  works. **Bare WM/headless**: often nothing → `NoKeyringError`; plan the
  fallback ladder. Real 2026 progress: **oo7** (linux-credentials/oo7, MIT,
  releases 0.6.0 Feb 2026 / 0.7.0.beta Sept 2026) is a lightweight native
  Secret Service provider for non-GNOME setups — but nothing D-Bus-activates
  it outside GNOME (its own open issue, 2026-10-26), so the user must
  autostart it. KeePassXC serves org.freedesktop.secrets via its fdosecrets
  plugin when unlocked. Conclusion: oo7 moves tiling-WM users from the
  passphrase rung to the keychain rung, but the ladder is still required.
- **The ladder** (surface which tier is live in Réglages — "it's a setting",
  in both directions): Secret Service / KWallet / Keychain → passphrase-
  protected keyfile (scrypt/argon2id) → plaintext with a loud warning.
- **Honest limits**: this protects laptop-off/backup-stolen/sync-leak only.
  Any malware running as the user — or a keychain prompt clicked through —
  defeats it. That is the agreed threat model; say so in the UI rather than
  implying uniform strength.

---

## 5. Cross-device: phone ↔ desktop

The one axis where nothing is drop-in today; the honest state:

- **KDE Connect** is the healthiest ecosystem (kdeconnect-kde, GSConnect and
  kdeconnect-android all active within two weeks of 2026-11-01, GPL-2.0
  implementations; protocol open). But **there is no written protocol spec** —
  the community wiki page is empty; the de-facto spec is the C++ source
  (`core/networkpacket.*`, `kdeconnectconfig.cpp`, `plugins/`). The only live
  Python implementation, **freundTech/pykdeconnect** (MIT, pushed 2026-10-14),
  implements pairing/transport with **battery and ping plugins only** —
  clipboard-sync and share-text would be new plugins written against its
  registry (code-reviewed during this survey: zero clipboard/share code
  exists). Shell-out alternative: `kdeconnect-cli -d <device> --share-text
  "..."` (verifier: the flag is `--share-text`, not `--send-text`) — Linux
  only.
- **KDE Connect on macOS is a dead end today**: the README states platforms
  other than Linux are not officially supported and "there has yet to be an
  official release of KDE Connect for MacOS"; CI builds signed macOS binaries
  (Developer ID: K Desktop Environment e.V., 2026-10-31) but recent release
  jobs failed and publish only logs; the historical nightly host
  (binary-factory.kde.org) is NXDOMAIN. Assume no usable mac binary.
- **Android-side dictation IME pairing**: FUTO Voice Input is source-available
  but under the FUTO Source First License 1.0 — **not OSI, not GPL-compatible;
  excluded**. The viable pick is **whisperIME** (woheller69, MIT, 655 stars,
  pushed 2026-10-28) plus its active fork family. KDE Connect on Android
  provides the transport, so the channel is GPL-compatible end-to-end with
  whisperIME.
- **Design read for TuParles**: dictation result on the desktop → KDE Connect
  share-text/clipboard → phone clipboard feeding whisperIME; text pushed back
  the same way. LAN-local, no proprietary middleman, matches the
  on-your-own-silicon story. But budget real work: pairing + two packet types
  in a new pykdeconnect plugin layer, and a live pairing test with a phone
  before betting the interop layer on it. scrcpy (Apache-2.0) is the adjacent
  tool for desktop-driven phone input — overkill for text relay.

---

## 6. Open questions

Leftover, honestly unresolved after sweeps, verification and deepening:

1. Which mutter stable tag first ships the #4590 permagrab fix (50.2 / 49.6 vs
   51.alpha) — MR !4883 backport status needs one authenticated GitLab call.
2. `keyring diagnose` and keychain -25308 behavior from a **launchd agent**
   (headless) context was never exercised; a throwaway launchd plist run on
   the owner's box closes it.
3. Whether any historical successful KDE Connect `craft_macos_qt6_arm64` CI
   job ever emitted a .app/.dmg artifact — moot for users (nothing is
   published) but would show whether the pipeline can.
4. pykdeconnect protocol compatibility against a current kdeconnect-kde
   release/26.08 identity payload: code-reviewed only, never live-paired.
5. keyd `monitor`/`listen` line grammar is source-pinned to current main with
   no documented stability guarantee; re-check per release when pinning
   (latest v2.6.0, 2025-12-19).
6. The SQLCipher micro-bench ran on one Apple Silicon machine (WAL,
   synchronous=NORMAL, no fsync contention, memory_security=OFF); repeat on
   the RTX-4080 Linux box — the actual primary target — before switching.
7. The NSEvent-global-monitor → Accessibility leg of the TCC service map is
   corroborated but not stated by any single primary source read this survey;
   Carbon TCC-freeness is proven live, that leg is not.
8. GNOME-side GlobalShortcuts conflict behavior when an accelerator is taken
   is verified as "silent zero" at the shell level; whether any upstream
   dialog lands later is worth re-checking at the next GNOME release.

---

## 7. Sources and evidence

All maintenance claims below are PyPI JSON upload timestamps, GitHub API
`pushed_at`/releases, or GitLab/primary-source reads pulled 2026-11-01/02.
"verified in source" = the sweep or deepening read the actual file.

**macOS input**
- pynput — https://github.com/moses-palmer/pynput — 1.8.2, PyPI 2026-05-12;
  169 open issues (gh search); #511 created 2022-10-24, open; darwin backend
  `lib/pynput/_util/darwin.py` read at master (IS_TRUSTED, _mark_ready,
  kCGEventSourceUnixProcessID check); Wayland: #331 (2020-12-17), #628
  (2025-02-15), #685 (2026-08-01), all open.
- PyObjC — pyobjc-framework-Cocoa/Carbon/Quartz 13.0, PyPI 2026-10-30, MIT.
- global-hotkey (Tauri) — https://github.com/tauri-apps/global-hotkey —
  Apache-2.0 OR MIT, pushed 2026-10-26; macOS backend = Carbon
  RegisterEventHotKey + kEventHotKey(Released).
- VoiceInk — https://github.com/Beingpax/VoiceInk — **GPL-3.0** (LICENSE file
  read), 6,994 stars, pushed 2026-10-30; ShortcutMonitor.swift /
  ShortcutDiagnostics.swift reviewed.
- KeyCastr — https://github.com/keycastr/keycastr — BSD-3, pushed 2026-09-07;
  KCEventTap.m read (listen-only taps only; keydown-probe permission trick).
- Handy — https://github.com/cjpais/Handy — MIT, 36.5k stars, pushed
  2026-10-27; handy-keys crate = CGEventTap default-mode, issue #2314
  (2026-10-22).
- Hammerspoon — MIT, 16.4k stars, pushed 2026-07-08. skhd — maintenance mode.
- keyboard — https://pypi.org/project/keyboard/ — 0.13.5, 2020-03-23, 399
  open issues (gh search), repo pushed_at 2026-07-10.
- Carbon TCC-free on macOS 26.6: **live probe this survey** (clang -framework
  Carbon, RegisterEventHotKey noErr, no prompt, CGPreflight* both 1).
- TCC monthly-reprompt myth: Lapcat Software, Sept 2024 (replayd
  ScreenCaptureApprovals.plist) — screen-recording only.

**Linux input**
- xdg-desktop-portal — 1.22.1 (2026-06-17), pushed 2026-10-30, LGPL-2.1.
- xdg-desktop-portal-gnome — `src/globalshortcuts.c` read at main (no gate);
  NEWS: added 48.rc, improved 49.beta, fixed 51.rc; activity 2026-10-30.
- xdg-desktop-portal-kde — `src/globalshortcuts.cpp` read (conflict roles via
  KGlobalAccel); pushed 2026-10-31.
- gnome-shell — `js/ui/shellDBus.js` read: `_grabAcceleratorForSender`
  silent-zero on failure. mutter #5050 (X11 BadAccess swallowed, open
  2026-09-14); mutter #4590 (AT-SPI permagrab) fixed by MR !4883 merged
  2026-05-25; shipped ~50.2/51.alpha (backport unconfirmed).
- wayland-protocols MR 216 — GitLab state "opened", "Needs acks /
  implementations / review", updated 2026-06-02.
- xdg-desktop-portal-wlr — no GlobalShortcuts code; open issue updated
  2026-10-08; sway #8062 closed Mar 2024.
- keyd — https://github.com/rvaiya/keyd — MIT, v2.6.0 (2025-12-19), pushed
  2026-06-01; monitor/listen grammar and GNOME-45-to-49 extension pinned from
  source.
- python-evdev — 2.0.0 (2026-08-23), BSD-3. input-remapper — GPL-3.0, pushed
  2026-10-21. swhkd — BSD-2, pushed 2026-07-18 (root/setuid — anti-pattern).
- wtype — MIT, pushed 2026-10-20. ydotool — AGPL-3, pushed 2025-12-22.
  xdg-desktop-portal RemoteDesktop — part of the portal project above.
- numen — git.sr.ht/~geb/numen (prior art for dictation on Wayland).
- hyprland-protocols (hyprland-global-shortcuts-v1) — pushed 2026-10-23.

**Tray & settings**
- QSystemTrayIcon — https://doc.qt.io/qt-6/qsystemtrayicon.html;
  QTBUG-113861, QTBUG-70039 (open, late 2025).
- PySide6 6.12.0 — PyPI 2026-10-08; PyQt6 6.12.0 — PyPI 2026-10-28 (verifier:
  sweep swapped the dates).
- pystray — 0.19.5 (2023-09-17), last commit 2025-03-27, 27 open issues (gh
  search), LGPL-3.
- rumps — PyPI 0.4.0 (2022-10-15), zero tags, last push 2026-02-27; PR #226
  (TextFieldMenuItem) merged 2026-02-27; BSD-3.
- Nextcloud Desktop — v35.0.1 (2026-10-29); SettingsDialog panes + macOS tray
  subsystem read. Stats — MIT, v3.0.24 (2026-11-01). Ice — GPL-3, pushed Oct
  2026. KDE Connect settings — Kirigami/QML + KCM (qml read).
- ubuntu/gnome-shell-extension-appindicator — GPL-2.0, v66 (2026-09-22),
  pushed 2026-10-05; gnome-shell @main verified to contain no SNI/tray code.

**At-rest crypto**
- keyring — 25.7.0 (2025-11-16), pushed 2026-10-29, MIT; live macOS 26.6
  exercise this survey (diagnose clean, silent cross-venv reads,
  ~24 ms set / ~1 ms get); issue history: #629 (PyInstaller adhoc re-prompt),
  #188/#302/#249 (locked-keychain -25308).
- SecretStorage 3.5.0 (2025-11-23), BSD-3. keyrings-alt 5.0.2 (2024-08,
  legacy); keyrings.cryptfile 1.3.9 (2022-11, stale — write your own on
  `cryptography` instead).
- SQLCipher — v4.20.0 (2026-10-27), BSD-3, 7.3k stars; design docs
  (zetetic.net): per-page AES-256-CBC, per-page IV, HMAC-SHA512 verified on
  read. sqlcipher3 0.6.4 — PyPI 2026-10-13, Zlib, wheels cp39–cp314 macOS
  arm64/universal2/x86_64 + manylinux/musllinux/win (PyPI file list read).
  pysqlcipher3 1.2.0 (2023-01) — stale, avoid. brew formula sqlcipher 4.20.0.
- cryptography — 50.0.2 (2026-09-30), Apache-2.0/BSD; PyPI file list read:
  macOS wheels arm64-only, no universal2/Intel.
- PyNaCl 1.6.2 (2026-01-01), Apache-2.0. argon2-cffi 25.1.0 (2025-06-03), MIT.
- age — pushed 2026-08-29, BSD-3; rage — MIT OR Apache-2.0 (LICENSE files
  verified); pyrage 1.4.0 (2026-08-23).
- Precedent apps: Signal Desktop (SQLCipher + key in OS keychain via Electron
  safeStorage), Standard Notes, Notesnook — public docs/architecture, not
  fresh code inspection; Joplin (plaintext local DB, E2EE sync only) and
  Obsidian (plaintext) are the counter-examples.
- SQLCipher micro-bench: **run this survey on the owner's Apple Silicon box**,
  SQLCipher 4.20.0 via Homebrew, WAL + synchronous=NORMAL, 2 stable reps;
  scripts were in /tmp/tuparles-gaps (bench.sh, bench2.sh).
- oo7 — linux-credentials/oo7, MIT, 439 stars, 0.6.0 (2026-02-21) /
  0.7.0.beta (2026-09-21); open issue 2026-10-26: no D-Bus activation outside
  GNOME. KeePassXC fdosecrets Secret Service docs; pass Secret Service
  bridges (2026-07).

**Cross-device**
- kdeconnect-kde / kdeconnect-android / GSConnect — all pushed 2026-10-31 /
  2026-11-01, GPL-2.0. Protocol wiki page empty — de-facto spec is the C++
  source. `kdeconnect-cli.cpp` line 87: `--share-text` (no --send-text).
- pykdeconnect — freundTech/pykdeconnect, MIT, pushed 2026-10-14; plugins =
  battery + ping only (code-reviewed). pykdeconn — dormant (2023-05).
  konnect (Rust) — 2025-05.
- KDE Connect macOS — README "no official release"; CI jobs craft-macos-arm64
  failed/logs-only; binary-factory.kde.org NXDOMAIN; signing logs show
  Developer ID "K Desktop Environment e.V." (2026-10-31).
- FUTO Voice Input — gitlab.futo.org/keyboard/voiceinput, active 2026-11-01,
  FUTO Source First License 1.0 — not OSI, excluded. whisperIME —
  github.com/woheller69/whisperIME, MIT, 655 stars, pushed 2026-10-28.
  scrcpy — Apache-2.0, pushed 2026-10-26.




 |
