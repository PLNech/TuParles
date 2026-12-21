"""Tell the human when the GPU is wanted but not used.

The bubble colour and the one-time toast already say "CPU", but both are easy
to miss: a daemon once sat on CPU for 2.9 days and nobody noticed. This is the
louder channel: a desktop notification, raised the moment the engine reports
`gpu_wanted_unused`, repeated at most once an hour while it lasts, and closed
with a "GPU is back" note when the card returns.

A *chosen* CPU session (prefer-CPU, battery saving) never warns: the engine
only sets `gpu_wanted_unused` for a failure. Pure and clock-injectable so the
policy is tested without a desktop.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import time
from collections.abc import Callable

REMIND_S = 3600.0  # while the GPU stays unused, nag at most this often
_TITLE = "TuParles"


def _clip(reason: str | None) -> str:
    text = " ".join((reason or "").split())
    return text[:140]


def warn_text(reason: str | None) -> str:
    base = "GPU demandé mais non utilisé : décodage sur CPU, plus lent."
    detail = _clip(reason)
    tail = " Nouvel essai automatique à chaque prise."
    return base + (f" ({detail})" if detail else "") + tail


BACK_TEXT = "GPU de retour : qualité maximale rétablie."


def desktop_notify(title: str, body: str) -> None:
    """Best-effort native notification; never raises, never blocks dictation."""
    try:
        if sys.platform == "darwin":
            from tuparles.daemon import _macos_notify

            _macos_notify(title, body)
        elif shutil.which("notify-send"):
            subprocess.Popen(
                ["notify-send", "-a", _TITLE, "-u", "normal", title, body],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            print(f"{title}: {body}")
    except Exception:
        pass


class GpuWatch:
    def __init__(
        self,
        notify: Callable[[str, str], None] = desktop_notify,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._notify = notify
        self._clock = clock
        self._last_warn: float | None = None  # None = no warning outstanding

    def check(self, engine) -> None:
        """Call at startup and after every decode. Cheap and idempotent."""
        now = self._clock()
        if getattr(engine, "gpu_wanted_unused", False):
            if self._last_warn is None or now - self._last_warn >= REMIND_S:
                self._last_warn = now
                self._notify(_TITLE, warn_text(getattr(engine, "gpu_error", None)))
        elif self._last_warn is not None:
            self._last_warn = None
            self._notify(_TITLE, BACK_TEXT)
