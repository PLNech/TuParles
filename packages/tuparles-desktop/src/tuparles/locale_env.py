"""A UTF-8 locale for the child processes that carry our text.

macOS launches a GUI app (Finder, Spotlight, a login item) and a launchd
daemon with the environment launchd built, and that environment has no
``LANG``/``LC_CTYPE``. C programs then convert text using the C locale's
fallback charset, which on macOS is **Mac Roman**. ``pbcopy`` is where it
bit: fed our UTF-8 bytes it decoded them as Mac Roman and put ``√†``, ``√™``,
``√¥`` on the pasteboard, so every accented dictation (à, ê, ô, …) pasted as
mojibake. A terminal launch never showed it — the shell supplies a UTF-8
locale — which is exactly how a smoke test and the shipped app disagreed
about their environment, and how this reached a demo.

The fix is structural, not a ``pbcopy`` patch:

* every child the paste path spawns gets :func:`utf8_env`;
* the daemon installs one in its own environment at boot
  (:func:`ensure_process_locale`), so anything spawned later inherits it;
* text crossing the Python boundary is encoded/decoded as explicit UTF-8,
  so nothing depends on the locale Python happened to boot with.

Precedence matters: ``LC_ALL`` beats ``LC_CTYPE``, which beats ``LANG``.
Overriding a non-UTF-8 ``LC_CTYPE`` while ``LC_ALL=C`` is set does nothing —
the hammer wins. So the helper overrides whichever variable is effective,
and leaves an already-UTF-8 setting alone.
"""

import os
import sys
from collections.abc import Mapping

# The locale variables in precedence order (setlocale semantics: LC_ALL, then
# the category, then LANG). Only the first non-empty one is effective.
_LOCALE_VARS = ("LC_ALL", "LC_CTYPE", "LANG")


def _fallback_locale() -> str:
    """A UTF-8 locale that exists on this platform. macOS ships no C.UTF-8;
    en_US.UTF-8 is always present there. Linux (glibc ≥ 2.35, musl) has
    C.UTF-8, which keeps the user's message language out of the decision —
    LC_ALL/LC_MESSAGES are separate categories anyway."""
    return "en_US.UTF-8" if sys.platform == "darwin" else "C.UTF-8"


def is_utf8_locale(value: str | None) -> bool:
    """True for any locale name whose charset is UTF-8 (en_US.UTF-8, C.utf8,
    UTF-8, fr_FR.UTF-8 …). Case- and separator-insensitive."""
    if not value:
        return False
    return "utf8" in value.strip().lower().replace("-", "").replace("_", "")


def effective_locale(environ: Mapping[str, str] | None = None) -> str:
    """The locale C code will actually use: the first non-empty of
    LC_ALL, LC_CTYPE, LANG. '' when the environment carries none (the
    launchd/GUI case)."""
    env = os.environ if environ is None else environ
    for var in _LOCALE_VARS:
        value = env.get(var, "")
        if value:
            return value
    return ""


def utf8_env(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """A copy of ``environ`` guaranteed to resolve to a UTF-8 locale.

    If the effective variable is already UTF-8, the copy is returned
    untouched (the user's choice stands). Otherwise the effective variable is
    replaced — not a lower-precedence one, which LC_ALL would override. With
    no locale variables at all, ``LC_CTYPE`` is set: it fixes charset
    conversion without changing message language.
    """
    env = dict(os.environ if environ is None else environ)
    for var in _LOCALE_VARS:
        value = env.get(var, "")
        if not value:
            continue  # empty means "unset" to setlocale — look at the next
        if is_utf8_locale(value):
            return env
        env[var] = _fallback_locale()
        return env
    env["LC_CTYPE"] = _fallback_locale()
    return env


def ensure_process_locale() -> bool:
    """Install a UTF-8 locale into ``os.environ`` so every child spawned later
    inherits it. Idempotent; returns True when anything changed. Called at the
    first breath of the CLI/daemon, before any subprocess exists.

    This does not change Python's own already-initialised stream encodings —
    those are made explicit where the strings are written (see bootlog.py).
    It changes what children see, which is what ``pbcopy`` converts with.
    """
    env = utf8_env()
    changed = any(os.environ.get(key) != value for key, value in env.items())
    if changed:
        os.environ.update(env)
    return changed
