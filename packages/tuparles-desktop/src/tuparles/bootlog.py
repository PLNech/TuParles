"""Where a headless launch's prints go instead of the void.

A bundle launch (Finder, Spotlight, login item) has no terminal: stdout and
stderr are nowhere, so a boot that dies — an import error, a half-made
engine — leaves no crash report (the process exits cleanly, rc=1) and no
trace. That silent-death class cost the 2026-11-05/06 session three
round-trips of "it doesn't start" with zero evidence. From now on, any
launch without a TTY tees both streams to ~/Library/Logs/TuParles/daemon.log:
the file exists ⇒ the launch happened, and the last lines name the death.

Terminal launches keep the console — `tuparles` in a terminal must stay a
foreground citizen, not grow a log file behind the user's back. Linux keeps
its journald story (the systemd unit pipes stdout); this is the macOS-bundle
hole only.
"""

import os
import sys
from datetime import UTC, datetime
from pathlib import Path

_LOG_DIR = Path.home() / "Library" / "Logs" / "TuParles"
LOG_FILE = _LOG_DIR / "daemon.log"
_ROTATE_BYTES = 1 << 20  # one rotation level, plenty for a boot log


def redirect_if_headless() -> Path | None:
    """Tee stdout+stderr to the log when no TTY owns them. Returns the log
    path, or None when this launch keeps the console (terminal, or not
    macOS). Idempotent-safe: a second call would re-append a banner, so
    call it once, at the very top of the daemon boot — before any import
    that could fail, which is exactly the death we want to catch."""
    if sys.platform != "darwin":
        return None
    if (
        getattr(sys.stdout, "isatty", lambda: False)()
        or getattr(sys.stderr, "isatty", lambda: False)()
    ):
        return None
    _LOG_DIR.mkdir(parents=True, exist_ok=True)
    try:
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > _ROTATE_BYTES:
            LOG_FILE.replace(_LOG_DIR / "daemon.log.old")
        log = open(LOG_FILE, "ab", buffering=0)  # noqa: SIM115 — process-lifetime
    except OSError:
        return None  # unwritable log beats a dead daemon: carry on headless
    os.dup2(log.fileno(), 1)
    os.dup2(log.fileno(), 2)
    banner = (
        f"\n===== boot {datetime.now(UTC).astimezone().isoformat(timespec='seconds')} "
        f"pid={os.getpid()} headless (no TTY — {', '.join(_launch_sources())}) =====\n"
    )
    log.write(banner.encode())
    # Re-wrap the Python-level objects: sys.stdout may already be a TextIO
    # bound to fd 1; a fresh TextIOWrapper guarantees writes route here even
    # if something swapped the objects before we ran. Explicit utf-8: launchd
    # sets no LANG/LC_CTYPE, so the implied locale encoding is ASCII — the
    # first banner with an em-dash died on UnicodeEncodeError before the
    # daemon ever imported (2026-11-14 boot). errors=replace so a stray
    # binary byte can never kill the boot again.
    sys.stdout = open(  # noqa: SIM115 — lives for the process
        1, "w", encoding="utf-8", errors="replace", buffering=1, closefd=False
    )
    sys.stderr = open(  # noqa: SIM115 — same
        2, "w", encoding="utf-8", errors="replace", buffering=1, closefd=False
    )
    return LOG_FILE


def _launch_sources() -> list[str]:
    """Best-effort guess at who launched us, for the banner. The login item
    and LaunchServices both come through launchd; a Spotlight click too."""
    srcs = []
    if os.environ.get("XPC_SERVICE_NAME"):
        srcs.append(f"xpc={os.environ['XPC_SERVICE_NAME']}")
    if os.environ.get("__CFBundleIdentifier"):  # noqa: SIM112 — Apple's spelling, not ours
        srcs.append(f"bundle={os.environ['__CFBundleIdentifier']}")  # noqa: SIM112 — Apple's spelling
    return srcs or ["launchd"]
