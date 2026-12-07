# The paste that spoke Mac Roman

2026-12-07 · macOS (Darwin 25.6, M5 Max) · reproduction: `printf 'à même\n' |
LC_ALL=C pbcopy -pboard find; pbpaste -pboard find | xxd`

## Why

A dictation pasted into a terminal came back as:

```
Je pense que ... plusieurs threads √† Gentic en m√™me temps, plut√¥t que ...
```

`√†` for `à`, `√™` for `ême`, `√¥` for `ô`. That is not a decoder error and
not a keyboard-layout one: it is **UTF-8 bytes read as Mac Roman**. `à` is
`C3 A0` in UTF-8; Mac Roman renders `C3` as `√` and `A0` as `†`. Every
accented character in the take was doubled through the wrong charset.

The dictation itself was right — the history row and the journal held clean
Unicode. The corruption happened on the way to the pasteboard.

## What we measured

`pbcopy` converts stdin according to the locale. On macOS, with no locale at
all, the C library's fallback charset is Mac Roman:

| environment | bytes `pbpaste` returned | reads as |
|---|---|---|
| `LC_ALL=C` / `env -i` | `e2 88 9a e2 80 a0` | `√†` |
| `LANG=en_US.UTF-8` | `c3 a0` | `à` |
| `env -i LC_CTYPE=en_US.UTF-8` | `c3 a0` | `à` |
| `LC_ALL=C LC_CTYPE=en_US.UTF-8` | `e2 88 9a e2 80 a0` | `√†` |

Two facts fall out, both load-bearing:

1. **`LC_CTYPE` is enough** when nothing outranks it.
2. **`LC_ALL` outranks everything.** Setting a UTF-8 `LC_CTYPE` under
   `LC_ALL=C` fixes nothing. A helper that reaches for the same variable
   every time ("set LC_CTYPE") would have looked correct and stayed broken.

## Why the smoke tests were green

A terminal launch inherits the shell's `LANG=…UTF-8`. Spotlight, Finder and a
login item do not: they get the bare environment launchd built. So
`poetry run tuparles` pasted French perfectly while the installed
`TuParles.app` turned it into `√†` — the dev path and the shipped path
disagreed about their environment, and every smoke test ran the one that
worked. This is the same launchd gap that killed the headless boot banner on
2026-11-14 (`LANG` unset → stdout defaulted to ASCII). We fixed Python's own
streams then; we did not fix the children's.

## The fix

`packages/tuparles-desktop/src/tuparles/locale_env.py`:

- `utf8_env(environ)` returns a copy whose **effective** locale variable is
  UTF-8, honoring `LC_ALL > LC_CTYPE > LANG`. An already-UTF-8 setting is
  left alone; with nothing set, only `LC_CTYPE` is added (charset, not
  message language).
- `ensure_process_locale()` installs that into `os.environ` at the first
  breath of `cli.main()` and `daemon.run()`, so anything spawned later
  inherits it (including the `osascript` notifications).

`delivery.py` passes `env=locale_env.utf8_env()` to every child on the paste
path and encodes/decodes text explicitly as UTF-8 (`text.encode("utf-8")`,
`.decode("utf-8", "replace")`). Both halves are necessary: the env alone
still leaves a locale-dependent Python encode; the explicit bytes alone still
leave `pbcopy` converting them. `tuparles doctor` prints a `locale` row so a
bad launch context is visible before a demo.

## The tests

- `tests/test_locale_env.py` pins the helper: bare env, C `LANG`, `LC_ALL=C`,
  the `LC_ALL=C` + UTF-8 `LC_CTYPE` precedence trap, no mutation of input,
  idempotent process install.
- The same file carries the regression that matters:
  a **real** `pbcopy` → `pbpaste` round-trip on the `find` pasteboard, from
  an **empty** environment, asserting the accented sample survives. It runs
  on the `macos-latest` CI cell. Without the env override it yields Mac
  Roman — which is precisely the shipped bug.
- `tests/test_delivery.py` asserts `to_clipboard` hands `pbcopy` explicit
  UTF-8 bytes and a UTF-8-effective env, including under `LC_ALL=C`.

The lesson, for the SDLC as much as for this bug: **test in the launch
context, not only in the dev shell.** A smoke test that inherits the
terminal's environment is not testing the app a demo opens from Spotlight.
When an environment variable can change behaviour, the test should start
from an empty one.

## Coda: a read-only diagnostic must not ask for a password

While running the full suite, `tuparles doctor`'s login-item check
(`sfltool dumpbtm`) raised a macOS authorisation dialog — `sfltool` needs
admin on recent macOS. A read-only report (and every pytest run that calls
`run_doctor`) must never block behind a GUI prompt. It now uses
`sudo -n sfltool dumpbtm`: with a live sudo ticket it answers, otherwise it
fails immediately and the row points at Réglages → Général → Ouverture.
