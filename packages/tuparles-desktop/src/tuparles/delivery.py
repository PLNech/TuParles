"""Deliver final text: paste into the focused window, via the clipboard.

On X11 EVERYTHING is pasted through the clipboard (xsel) + a single Ctrl+V
(`xdotool key ctrl+v`) — never typed. `xdotool type` binds a scratch keycode
per off-keymap character (é/à/ç/«»/— on a US or azerty layout) via
XChangeKeyboardMapping, and each remap broadcasts MappingNotify to every
client; gnome-shell answers by re-grabbing its ENTIRE keybinding table
(the "Overwriting binding of keysym 31..39" workspace-grab storm), on its
main loop — enough churn to jank or freeze the whole desktop. Measured under
Xvfb: `xdotool type` of a 44-char accented take = 16 MappingNotify, even 32
ASCII chars = 2; a clipboard paste = 0. So paste is the only injection path;
it uses existing keycodes and is layout-blind. When no clipboard tool exists at
all the text is LEFT ON THE CLIPBOARD with a loud notification to paste by hand
— typing is no longer the silent default (it froze GNOME once). Typing survives
only as an explicit opt-in, TUPARLES_ALLOW_TYPE_FALLBACK=1, for a box where
losing the take is judged worse than a transient churn.

On Wayland there is no xdotool: everything goes through the clipboard
(wl-copy) and a Ctrl+V sent by ydotool's uinput keyboard. Typing is never
attempted there — ydotool assumes a US keymap, so on an azerty layout `a`
lands as `q`.

On macOS the clipboard is NSPasteboard with `pbcopy` as a fallback. The paste
keystroke is Cmd+V via Quartz when event posting is permitted, or System
Events otherwise. When focus cannot be confirmed or key posting fails, the
user can paste manually.

Long or multi-line text is pasted PROGRESSIVELY — several small single-line
pastes instead of one big one. Editors like Claude Code collapse a single
large/multi-line paste into a "[Pasted text]" placeholder you can't reread
before sending; collapse is judged per paste event, so small pieces stay
visible inline. Still paste-only — chunking never reintroduces typing."""

import os
import re
import shutil
import string
import subprocess
import time
from dataclasses import dataclass

from tuparles import locale_env, settings
from tuparles.config import IS_MACOS as _MACOS
from tuparles.config import IS_WAYLAND as _WAYLAND

# Which display session the paste path follows. Defaults track the host, and
# a test pins the pair explicitly: setting only one flag used to leave a Mac
# run on the Mac path while it thought it was testing X11.
_SESSION = {"macos": _MACOS, "wayland": _WAYLAND}


def _on_macos() -> bool:
    return _SESSION["macos"] and not _SESSION["wayland"]


def _on_wayland() -> bool:
    return _SESSION["wayland"] and not _SESSION["macos"]


# Every modifier the stop-tap (RCtrl+RAlt/AltGr) or a hasty hand might hold
# when typing starts. Released explicitly *before* typing instead of using
# xdotool --clearmodifiers: that flag re-presses the modifiers afterward even
# if the user physically released them mid-type (jordansissel/xdotool#43),
# leaving phantom stuck Ctrl/Alt/AltGr — the "keyboard locked" bug. A keyup
# on an already-released key is a no-op, so this list errs generous.
_MODIFIERS = [
    "Control_L",
    "Control_R",
    "Alt_L",
    "Alt_R",
    "ISO_Level3_Shift",
    "Shift_L",
    "Shift_R",
    "Super_L",
    "Super_R",
]


@dataclass
class DeliveryTarget:
    """Where + how a take is delivered, snapshotted at take-START (#13).

    The window it was dictated into: `wm_class` drives the paste combo and the
    newline mode; `window_id` (X11) is for origin-window refocus once takes
    deliver asynchronously (the queue, #14) — so a take pastes back where it was
    spoken, with that window's newline semantics, even after focus moved on.
    Empty fields = unknown; delivery falls back to a live read.
    """

    wm_class: str = ""
    window_id: str = ""
    # macOS: pid of the frontmost app when the take started. Paste activates
    # it first, so a click or Cmd-Tab onto TuParles mid-chord still delivers
    # into the app the user was dictating into.
    pid: str = ""
    # Le Carnet sink: "carnet" delivers straight into the notebook buffer (no
    # clipboard, no paste), at the live QTextCursor captured at take-start.
    # Empty = the normal OS paste path.
    sink: str = ""
    anchor: object = None


def capture_target() -> DeliveryTarget:
    """Snapshot the focused window at take-start: class (+ id on X11) for
    delivery routing (#13). Runs on the GUI thread at take-start (calm then), so
    the calls are short-capped. Wayland has no id — clients can't refocus, so
    origin-window paste stays X11-only for now (the GNOME extension would need an
    ActivateById, #14). Empty fields when unreadable; delivery re-reads live."""
    if _on_wayland():
        return DeliveryTarget(wm_class=_focus_wm_class(timeout=0.5))
    if _on_macos():
        # No window id. The frontmost pid is enough to activate that app
        # again before Cmd+V, which is what a click onto TuParles breaks.
        return DeliveryTarget(pid=_macos_front_pid())
    try:
        wid = subprocess.run(
            ["xdotool", "getactivewindow"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=locale_env.utf8_env(),
            check=False,
            timeout=1,
        ).stdout.strip()
    except (subprocess.SubprocessError, OSError):
        wid = ""
    # Class via xprop, NOT xdotool getwindowclassname (absent on xdotool 3.x —
    # the long-standing "everything pastes Ctrl+V even into terminals" bug).
    return DeliveryTarget(wm_class=_x11_wm_class(wid), window_id=wid)


def current_window_id() -> str:
    """The focused X11 window's id right now, or '' (unreadable / Wayland). Used
    to remember where the user is before a queued take steals focus to its origin
    window, so we can hand focus back afterward (#14). Short-capped, best-effort."""
    if _on_wayland() or _on_macos():
        return ""
    try:
        return subprocess.run(
            ["xdotool", "getactivewindow"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=locale_env.utf8_env(),
            check=False,
            timeout=1,
        ).stdout.strip()
    except (subprocess.SubprocessError, OSError):
        return ""


def _x11_wm_class(window_id: str) -> str:
    """The WM_CLASS of an X11 window as "instance|class", via xprop.

    The cross-version-reliable path: xdotool only grew `getwindowclassname` in
    later releases (the box here ships 3.20160805 — `Unknown command`), so every
    class read through it silently returned '' and terminals fell back to plain
    Ctrl+V (a no-op control char in a tty — the "nothing pasted" misses). xprop
    is part of base X11 and has always exposed WM_CLASS, so it works everywhere
    this daemon can run. '' when unreadable (no id, window gone, xprop absent) —
    delivery then assumes not-a-terminal, the safe default. Both halves are kept
    ("kitty|kitty") so terminal/chat detection can match either."""
    if not window_id:
        return ""
    try:
        out = subprocess.run(
            ["xprop", "-id", window_id, "WM_CLASS"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=locale_env.utf8_env(),
            check=False,
            timeout=1,
        ).stdout
    except (subprocess.SubprocessError, OSError):
        return ""
    # WM_CLASS(STRING) = "instance", "class"  → keep both, pipe-joined.
    vals = re.findall(r'"((?:[^"\\]|\\.)*)"', out)
    return "|".join(vals) if vals else ""


def _macos_front_pid() -> str:
    """Unix pid of the frontmost app, or '' if neither backend can read it."""
    pid = _macos_native_front_pid()
    if pid:
        return pid
    try:
        out = subprocess.run(
            [
                "osascript",
                "-e",
                'tell application "System Events" to get unix id of first process whose frontmost is true',
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=locale_env.utf8_env(),
            check=False,
            timeout=1,
        ).stdout.strip()
    except (subprocess.SubprocessError, OSError):
        return ""
    return out if out.isascii() and out.isdecimal() and int(out) > 0 else ""


def _macos_native_front_pid() -> str:
    try:
        from AppKit import NSWorkspace

        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        pid = app.processIdentifier() if app is not None else 0
        return str(pid) if pid > 0 else ""
    except Exception:
        return ""


def _macos_native_activate(pid: str) -> bool:
    from AppKit import NSApplicationActivateIgnoringOtherApps, NSRunningApplication

    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(int(pid))
    if app is None or not app.activateWithOptions_(
        NSApplicationActivateIgnoringOtherApps
    ):
        return False
    # AppKit only confirms the request was sent. Wait briefly for the target
    # to actually become frontmost, then let System Events try if necessary.
    deadline = time.monotonic() + 0.12
    while _macos_native_front_pid() != pid:
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.01)
    return True


def activate_window(window_id: str) -> bool:
    """Best-effort raise+focus of an X11 window by id, so a queued take pastes
    back where it was dictated even after focus moved on (#14). --sync waits for
    the activation to take so the paste that follows lands in the right window.
    Wayland has no client-facing "activate by id", so this is X11-only; a missing
    id or a since-closed window just leaves focus where it is (graceful)."""
    if _on_wayland() or _on_macos() or not window_id:
        return False
    try:
        subprocess.run(
            ["xdotool", "windowactivate", "--sync", window_id],
            check=False,
            timeout=2,
            env=locale_env.utf8_env(),
        )
        return True
    except (subprocess.SubprocessError, OSError):
        return False


# Running total of characters handed to injection, for the daemon heartbeat's
# chars/s gauge (#10): correlating an injection burst with a gnome-shell stall
# is exactly how tonight's freeze was pinned on us. Cheap monotonic counter; the
# heartbeat diffs it against its own last read to get a rate.
_injected_chars = 0


def injected_chars_total() -> int:
    return _injected_chars


def _notify(title: str, body: str) -> None:
    """Best-effort desktop toast via notify-send. subprocess.run (not Popen) so
    the short-lived process is reaped inline — no zombie — and a missing/hanging
    notify-send never aborts a delivery decision. Silent when absent."""
    if not shutil.which("notify-send"):
        return
    try:
        subprocess.run(
            ["notify-send", "-a", "TuParles", title, body],
            check=False,
            timeout=5,
            env=locale_env.utf8_env(),
        )
    except (subprocess.SubprocessError, OSError):
        pass


def _seq_tag(seq: "int | None") -> str:
    """'#N ' when a take seq is known, '' otherwise — so every delivery-branch
    log can carry the take id when the daemon threads it in, and read cleanly
    when a bare caller (tests, older paths) doesn't."""
    return f"#{seq} " if seq is not None else ""


def deliver(
    text: str,
    target: "DeliveryTarget | str | None" = None,
    before_paste=None,
    seq: "int | None" = None,
) -> None:
    if not text:
        return
    # Back-compat: a bare wm_class string still works (older callers, tests).
    if isinstance(target, str):
        target = DeliveryTarget(wm_class=target)
    elif target is None:
        target = DeliveryTarget()
    t0 = time.monotonic()
    # "auto_paste" off = clipboard-only delivery: set the transcript and send
    # no keystroke. Explicitly `is not False` so an absent/failed read keeps
    # the shipped default (on), never silently turning auto-paste off.
    auto_paste = settings.get("auto_paste") is not False
    # Snapshot the user's clipboard first, when asked AND it's safely text (#28).
    # With auto-paste off the clipboard IS the delivery, so never restore it.
    restore = (
        from_clipboard() if auto_paste and settings.get("clipboard_restore") else None
    )
    # Initial set stays UNGUARDED on purpose: the paste below depends on it, so
    # if it raises (xsel gone/timeout), the take SHOULD fail loudly — deliver()
    # aborts and the daemon's recovery belt copies the partial (see daemon.py
    # _recover_with_partial). to_clipboard uses check=True, so this can raise.
    macos = _on_macos()
    write_start = time.monotonic() if macos else t0
    t1 = None
    try:
        to_clipboard(text)
        t1 = time.monotonic()
        if auto_paste:
            global _injected_chars
            _injected_chars += len(text)
            _type_into_focus(text, target, before_paste, seq=seq)
        else:
            hint = "Cmd+V" if macos else "Ctrl+V"
            print(
                f"deliver: {_seq_tag(seq)}auto-paste désactivé — transcript au "
                f"presse-papiers, colle avec {hint}"
            )
    finally:
        t2 = time.monotonic()
        if macos:
            label = "slow" if t2 - write_start > 1.0 else "timing"
            clipboard_ms = ((t1 if t1 is not None else t2) - write_start) * 1000
            injection = f"{(t2 - t1) * 1000:.1f}ms" if t1 is not None else "skipped"
            print(
                f"deliver: {_seq_tag(seq)}macos {label}: clipboard {clipboard_ms:.1f}ms, "
                f"focus-injection {injection} ({len(text)} chars)"
            )
    if restore is not None:
        time.sleep(
            _CLIPBOARD_RESTORE_SETTLE
        )  # let the paste land before we put it back
        # Best-effort, mirroring _recover_with_partial: the take is ALREADY
        # delivered, so a failed clipboard-restore must never turn a good take
        # into an error. Swallow + log one line; the user keeps our pasted text.
        try:
            to_clipboard(restore)
        except Exception as exc:
            print(
                f"deliver: clipboard-restore failed ({str(exc)[:80]}); "
                f"left the dictation on the clipboard"
            )
    # Pastes have clocked at ~3 s where ~0.3 s is expected — when delivery
    # drags, say which leg (clipboard vs xdotool) so the journal can tell.
    # Skip the warning for a chunked delivery: its pacing is deliberate
    # (one settle + gap per piece), not a stall, so it must not cry wolf.
    if not macos and t1 is not None and t2 - t0 > 1.0 and not _should_chunk(text):
        print(
            f"deliver: {_seq_tag(seq)}slow: clipboard {t1 - t0:.1f}s, "
            f"focus-injection {t2 - t1:.1f}s ({len(text)} chars)"
        )


# Above this, char-by-char typing takes whole seconds (10 ms/char) and the
# focused app feels frozen — paste instead. Below it, typing is sub-2s and
# works everywhere, including paste-hostile fields.
PASTE_THRESHOLD_CHARS = 200

# Cap per pasted piece. Kept well under the size at which editors collapse a
# paste into "[Pasted text]" so every piece lands visible-and-rereadable. A
# paragraph longer than this is re-split at sentence ends; a runaway sentence
# is hard-cut. Tunable: too low = many pieces (slow, janty), too high = the
# editor swallows a piece into the placeholder we're trying to avoid.
MAX_CHUNK_CHARS = 200

# Between pieces: let the clipboard owner (wl-copy/xsel) actually offer the
# new content before the next Ctrl+V fires, and don't flood a busy app (an
# echo of the freeze saga — a saturated X server drops/reorders fast input).
_CHUNK_CLIP_SETTLE = 0.05
_CHUNK_PASTE_GAP = 0.12

# Printable ASCII exists on every layout in the user's switcher (us and fr
# alike). Anything beyond it can be MISSING from the active layout — é/à on
# QWERTY — and xdotool then remaps a scratch keycode per occurrence. Each
# remap broadcasts MappingNotify to every X client and gnome-shell re-grabs
# all its keybindings in response: a short accented take froze the whole
# desktop (Super/expose included) for ~30 s. Such text always goes through
# the clipboard instead — paste is layout-blind.
_KEYMAP_SAFE = set(string.printable)


def _should_paste(text: str) -> bool:
    return len(text) > PASTE_THRESHOLD_CHARS or any(c not in _KEYMAP_SAFE for c in text)


def _should_chunk(text: str) -> bool:
    # Chunk only when a single paste would collapse into "[Pasted text]":
    # over the per-piece cap, or already multi-line (the editor collapses any
    # multi-line paste regardless of length). A short single-line take pastes
    # in one shot, unchanged.
    return len(text) > MAX_CHUNK_CHARS or "\n" in text


# A sentence end (.!?… plus any trailing quote/bracket) followed by whitespace
# — the preferred place to break an over-long paragraph. The whitespace stays
# with the piece (break is *after* it) so the chunks rejoin into the exact
# original, no glued sentences.
_SENTENCE_END = re.compile(r'[.!?…]["»”\'\)\]]*\s')


def _last_break(window: str) -> int:
    """Index to cut `window` at: just after the last sentence end if any, else
    just after the last space, else the whole window (hard cut — a single
    unbroken run longer than the cap, rare in speech)."""
    best = 0
    for m in _SENTENCE_END.finditer(window):
        best = m.end()
    if best:
        return best
    space = window.rfind(" ")
    if space > 0:
        return space + 1
    return len(window)


def _split_paragraph(part: str, max_chars: int) -> list[str]:
    """One newline-free paragraph → pieces ≤ max_chars, rejoining to `part`
    exactly (separators kept). [] for an empty paragraph."""
    if not part:
        return []
    if len(part) <= max_chars:
        return [part]
    pieces = []
    rest = part
    while len(rest) > max_chars:
        cut = _last_break(rest[:max_chars])
        pieces.append(rest[:cut])
        rest = rest[cut:]
    if rest:
        pieces.append(rest)
    return pieces


def _chunk_for_paste(text: str, max_chars: int = MAX_CHUNK_CHARS) -> list[str]:
    """Paragraph-first split for progressive pasting. Newlines become their
    own one-char pieces (a pasted '\\n' is a literal newline, NOT Enter — it
    never submits, where typing Enter into Claude Code would). The pieces
    concatenate back to `text` byte-for-byte, and no text piece carries an
    embedded newline (so none of them trips the multi-line collapse)."""
    chunks: list[str] = []
    parts = text.split("\n")
    for i, part in enumerate(parts):
        chunks.extend(_split_paragraph(part, max_chars))
        if i < len(parts) - 1:
            chunks.append("\n")
    return chunks


# Window classes that want Ctrl+Shift+V (Ctrl+V is a control char in a tty).
# "gnome-terminal" covers the res_class form ("Gnome-terminal"); the
# -server form is the instance — Wayland reports whichever, so list both.
_TERMINALS = {
    "gnome-terminal-server",
    "gnome-terminal",
    "org.gnome.terminal",
    "kgx",
    "org.gnome.console",
    "alacritty",
    "kitty",
    "konsole",
    "xterm",
    "terminator",
    "tilix",
    "st",
    "urxvt",
    "wezterm",
    "ghostty",
}


def _is_terminal(wm_class: str) -> bool:
    return wm_class.strip().casefold() in _TERMINALS


def _paste_combo(is_terminal: bool) -> str:
    # Terminals read Ctrl+V as a literal control char; they paste on
    # Ctrl+Shift+V. Both delivery backends pick the combo through here.
    return "ctrl+shift+v" if is_terminal else "ctrl+v"


# GUI apps that SUBMIT on Enter and insert a newline on Shift+Enter — a pasted
# lone LF is swallowed by their input, so we send Shift+Enter instead (#5).
# Matched against the window class. Terminals are deliberately absent: a shell
# needs a literal newline, and we can't tell a chat-TUI-in-a-terminal (Claude
# Code) from a shell by class alone — that case is the explicit setting override.
_SUBMIT_ON_ENTER = {
    "slack",
    "discord",
    "telegram",
    "telegramdesktop",
    "signal",
    "element",
    "whatsapp",
    "teams",
    "microsoft teams",
}


def resolve_newline_mode(wm_class: str) -> str:
    """How to emit a dictated newline into this target (#5). The `newline_mode`
    setting: 'auto' (smart default) | 'lf' (paste literal — editors/terminals/
    shells) | 'shift-enter' (soft newline — submit-on-Enter inputs) | 'enter'.
    In 'auto' we upgrade to shift-enter only for known GUI chat apps; everything
    else stays lf (today's safe behaviour). Dictating into Claude Code? A
    chat-TUI in a terminal is indistinguishable from a shell by class — set
    'shift-enter' explicitly."""
    mode = settings.get("newline_mode") or "auto"
    if mode != "auto":
        return mode
    parts = [p.strip().casefold() for p in wm_class.split("|") if p.strip()]
    return "shift-enter" if any(p in _SUBMIT_ON_ENTER for p in parts) else "lf"


def _emit_newline(send, mode: str) -> None:
    """Send a newline as a KEYSTROKE (layout-blind keyname, never per-char
    injection — stays clear of the keymap-remap freeze). lf is handled by the
    caller (pasted literal), so this only fires for shift-enter/enter/crlf."""
    send("shift+Return" if mode == "shift-enter" else "Return")


# The focuswindow@tuparles.local GNOME extension publishes the focused
# window's class here — Wayland's only way for a client to read it.
_FOCUS_DEST = "org.tuparles.FocusWindow"
_FOCUS_PATH = "/org/tuparles/FocusWindow"


def _focus_wm_class(timeout: float = 2.0) -> str:
    """'class|instance' of the focused window from the GNOME extension, or
    '' if it isn't installed/enabled (older sessions, KDE, …). Quiet and
    fast: a short cap so a missing or busy service never stalls delivery."""
    try:
        proc = subprocess.run(
            [
                "gdbus",
                "call",
                "--session",
                "--dest",
                _FOCUS_DEST,
                "--object-path",
                _FOCUS_PATH,
                "--method",
                f"{_FOCUS_DEST}.GetClass",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=timeout,
            env=locale_env.utf8_env(),
        )
    except (subprocess.SubprocessError, OSError):
        return ""
    if proc.returncode != 0:
        return ""
    # gdbus prints a GVariant tuple, e.g.  ('Gnome-terminal|gnome-terminal-server',)
    return proc.stdout.strip().lstrip("(").rstrip(")").rstrip(",").strip("'\"")


def _pair_is_terminal(wm_class: str) -> bool:
    # "class|instance" (X11 reports just one token) → does either half name a
    # known terminal? Shared by the live gdbus reply and a class captured at
    # record-start.
    return any(_is_terminal(part) for part in wm_class.split("|") if part)


def _focus_is_terminal() -> bool:
    return _pair_is_terminal(_focus_wm_class())


def capture_focus_class() -> str:
    """The focused window's class, read the moment a take STARTS — the target
    window is reliably focused then, before the bubble appears and gnome-shell
    starts animating. Querying instead at delivery time raced that animation:
    gdbus returned '' under load, delivery fell back to plain Ctrl+V, and a
    terminal silently swallowed it (Ctrl+V is a control char there, not paste)
    — the "nothing pasted" bug. '' if unreadable; delivery then re-queries
    live (after the bubble is hidden) as a fallback.

    Wayland-only: the daemon gates this behind IS_WAYLAND. X11 never steals
    focus with its bubble, so it keeps reading focus live at delivery and has
    no need for a start-time snapshot. The cap is short because this runs on
    the GUI thread at take-start — a stalled gnome-shell must not freeze it
    (it's calm then, so the call is normally a few ms)."""
    return _focus_wm_class(timeout=0.5)


# Both senders are best-effort: the clipboard already holds what should land,
# so a nonzero exit or a timeout must NOT raise — that would make deliver()
# report a correctly transcribed take as failed and skip history. A missed
# paste just leaves the text one manual paste away. Whether the tool *returns*
# promptly under load is irrelevant — the keystroke is dispatched to the
# server/uinput synchronously. OSError too: the tool could vanish between a
# which() check and here.
def _x11_paste_key(combo: str) -> None:
    try:
        subprocess.run(
            ["xdotool", "key", combo],
            check=False,
            timeout=10,
            env=locale_env.utf8_env(),
        )
    except (subprocess.SubprocessError, OSError):
        pass


# Two incompatible ydotool CLIs in the wild:
#  - Ubuntu's 0.1.8 is daemon-less and `key` takes a chord string ("ctrl+v").
#  - Modern ydotool (≥1.0, Arch/Fedora) talks to a ydotoold daemon and `key`
#    takes <keycode>:<state> pairs — it does NOT parse "ctrl+v". The keycodes
#    are the Linux input-event codes the daemon feeds straight to uinput.
# Presence of the `ydotoold` binary is the clean discriminator (modern ships it,
# 0.1.8 doesn't); scripts/setup_wayland.sh sets up the daemon to match.
_YDOTOOL_MODERN = shutil.which("ydotoold") is not None

# linux/input-event-codes.h — only the keys our paste/newline chords use.
_EVDEV_CODES = {"ctrl": 29, "shift": 42, "v": 47, "return": 28}


def _ydotool_key_argv(combo: str) -> list[str]:
    """The `ydotool key …` argv for `combo` ("ctrl+v", "ctrl+shift+v",
    "shift+Return"), in the syntax this host's ydotool understands."""
    if not _YDOTOOL_MODERN:
        # --delay gives 0.1.8's freshly created uinput keyboard time to be
        # recognized before the keys fire.
        return ["ydotool", "key", "--delay", "200", combo]
    codes = [_EVDEV_CODES[k.casefold()] for k in combo.split("+")]
    # press in order, release in reverse — a real chord.
    seq = [f"{c}:1" for c in codes] + [f"{c}:0" for c in reversed(codes)]
    return ["ydotool", "key", *seq]


def _wayland_paste_key(combo: str) -> None:
    try:
        subprocess.run(
            _ydotool_key_argv(combo),
            check=False,
            timeout=10,
            env=locale_env.utf8_env(),
        )
    except (subprocess.SubprocessError, OSError):
        pass


def _paste_chunks(
    text: str,
    combo: str,
    send,
    label: str = "",
    newline_mode: str = "lf",
    seq: "int | None" = None,
) -> None:
    """Paste `text` as several small pieces (see _chunk_for_paste), each set on
    the clipboard then pasted via `send` (the backend's paste-key sender),
    paced so the editor keeps every piece visible instead of folding the lot
    into "[Pasted text]". Restores the FULL text to the clipboard at the end,
    so the manual-paste backup still gives the whole take.

    Newline pieces ("\\n") are emitted as a KEYSTROKE for non-lf modes (#5):
    a pasted lone LF is swallowed by submit-on-Enter inputs, so Shift+Enter is
    the only newline they keep."""
    chunks = _chunk_for_paste(text)
    for chunk in chunks:
        if chunk == "\n" and newline_mode != "lf":
            _emit_newline(send, newline_mode)
            time.sleep(_CHUNK_PASTE_GAP)
            continue
        to_clipboard(chunk)
        time.sleep(_CHUNK_CLIP_SETTLE)
        send(combo)
        time.sleep(_CHUNK_PASTE_GAP)
    to_clipboard(text)
    print(
        f"deliver: {_seq_tag(seq)}paste chunked: {len(chunks)} pieces, "
        f"{combo} nl={newline_mode} {label}".rstrip()
    )


def _wayland_combo(focus_class: str = "") -> str:
    # Terminal vs app from the class captured at take-start when given, else a
    # live read of the GNOME focus-window extension; no class and no extension
    # falls back to Ctrl+V (the pre-extension behaviour).
    is_terminal = (
        _pair_is_terminal(focus_class) if focus_class else _focus_is_terminal()
    )
    return _paste_combo(is_terminal)


def _x11_focus_combo(focus_class: str = "") -> tuple[str, str]:
    """(wm_class, combo). `focus_class` (captured at take-start) is preferred
    over a live read, which can race a window switch between stop and paste."""
    wm_class = focus_class
    if not wm_class:
        # Live re-read via xprop (xdotool 3.x has no getwindowclassname); a window
        # switch between stop and paste is rare on the synchronous path.
        wm_class = _x11_wm_class(current_window_id())
    return wm_class, _paste_combo(_pair_is_terminal(wm_class))


def _wayland_paste(
    focus_class: str = "", before_paste=None, seq: "int | None" = None
) -> None:
    """Single-shot Wayland paste. The clipboard already holds the text
    (deliver() set it first). For long/multi-line text the caller chunks
    instead — see _type_into_focus.

    Ubuntu ships ydotool 0.1.8: no ydotoold, so each call creates its own
    uinput keyboard (needs the udev rule from scripts/setup_wayland.sh).

    `before_paste`, if given, runs FIRST: the daemon hides the focus-stealing
    bubble there, so the paste lands in the user's window and not the bubble
    (Mutter ignores the bubble's no-focus hints — see capture_focus_class).
    Running it before the combo decision also lets the live fallback read the
    real target's focus, not the bubble's. Best-effort: a hide that throws
    must not abort a take whose text is already on the clipboard."""
    if shutil.which("ydotool") is None:
        print(
            f"deliver: {_seq_tag(seq)}ydotool absent — transcript au "
            f"presse-papiers, colle avec Ctrl+V"
        )
        return
    if before_paste is not None:
        try:
            before_paste()
        except Exception:
            pass
    combo = _wayland_combo(focus_class)
    _wayland_paste_key(combo)
    print(f"deliver: {_seq_tag(seq)}paste (wayland): {combo}")


def _paste_into_focus(focus_class: str = "", seq: "int | None" = None) -> None:
    """Single-shot best-effort Ctrl+V into the focused window. The clipboard
    already holds the text (deliver() set it first). For long/multi-line text
    the caller chunks instead — see _type_into_focus.

    Never falls back to typing: typing long/accented text on a mismatched
    layout both corrupts it and triggers the keymap-remap freeze. The old
    fallback bit hard — on a saturated X server `xdotool key ctrl+v` pasted
    fine but timed out *waiting to return*, so we wrongly concluded failure
    and re-typed all 1127 chars on top (paste-then-type-during-freeze)."""
    wm_class, combo = _x11_focus_combo(focus_class)
    _x11_paste_key(combo)
    print(f"deliver: {_seq_tag(seq)}paste: {combo} into '{wm_class.strip() or '?'}'")


def _macos_paste_script(pid: str) -> str:
    # Keep focus verification and the keystroke in the same invocation. If
    # the target quit, refused activation, or lost focus, bail before Cmd+V.
    lines = ['tell application "System Events"']
    if pid:
        lines += [
            f"set targetApp to first application process whose unix id is {pid}",
            "if not frontmost of targetApp then",
            "set frontmost of targetApp to true",
            "repeat 12 times",
            "if frontmost of targetApp then exit repeat",
            "delay 0.01",
            "end repeat",
            "end if",
        ]
    lines.append(
        "set frontPID to unix id of first application process whose frontmost is true"
    )
    if pid:
        lines.append(
            f'if frontPID is not {pid} then error "Paste target is not frontmost"'
        )
    # Press and release once. Holding `keystroke ... using command down`
    # across a System Events call has triggered key repeat on busy machines.
    lines += [
        "try",
        "key down command",
        'key down "v"',
        'key up "v"',
        "key up command",
        "on error errorText number errorNumber",
        "try",
        'key up "v"',
        "end try",
        "try",
        "key up command",
        "end try",
        "error errorText number errorNumber",
        "end try",
        "end tell",
    ]
    return "\n".join(lines)


def _macos_native_paste(pid: str) -> bool:
    """Return False only before any key event has been posted."""
    try:
        from Quartz import (
            CGEventCreateKeyboardEvent,
            CGEventPostToPid,
            CGEventSetFlags,
            CGPreflightPostEventAccess,
            kCGEventFlagMaskCommand,
        )

        if not CGPreflightPostEventAccess():
            return False
        front = _macos_native_front_pid()
        if pid and front != pid and not _macos_native_activate(pid):
            return False
        destination = pid or front
        if not destination:
            return False
        # kVK_ANSI_V. Flags on the events avoid posting separate modifier
        # presses that can leave Command down if posting is interrupted.
        down = CGEventCreateKeyboardEvent(None, 9, True)
        up = CGEventCreateKeyboardEvent(None, 9, False)
        if down is None or up is None:
            return False
        CGEventSetFlags(down, kCGEventFlagMaskCommand)
        CGEventSetFlags(up, 0)
        if _macos_native_front_pid() != destination:
            return False
    except Exception:
        return False

    process_id = int(destination)
    # Posting to a PID binds both halves of the tap even if focus changes
    # here. Quartz provides no delivery acknowledgment, so never retry once
    # the key-down call starts. Still attempt to release the key on error.
    try:
        CGEventPostToPid(process_id, down)
    finally:
        CGEventPostToPid(process_id, up)
    return True


def _macos_paste(seq: "int | None" = None, pid: str = "") -> None:
    """One Cmd+V into the captured app, or the current app if no PID is set."""
    try:
        if pid and (not pid.isascii() or not pid.isdecimal() or int(pid) <= 0):
            raise ValueError("PID de destination invalide")
        # A take started from TuParles' panel deliberately follows focus.
        if pid == str(os.getpid()):
            pid = ""
        native = _macos_native_paste(pid)
        if not native:
            subprocess.run(
                ["osascript", "-e", _macos_paste_script(pid)],
                check=True,
                timeout=10,
                capture_output=True,
                env=locale_env.utf8_env(),
            )
    except Exception as exc:
        # Surface the child's own stderr — the CalledProcessError repr stops
        # at the truncated command and hides the reason (missing Accessibility,
        # target no longer frontmost, …).
        detail = str(exc)
        if isinstance(exc, subprocess.CalledProcessError) and exc.stderr:
            stderr = exc.stderr
            if isinstance(stderr, bytes):
                stderr = stderr.decode("utf-8", "replace")
            detail = " ".join(stderr.split()) or detail
        print(
            f"deliver: {_seq_tag(seq)}paste macOS échoué ({detail[:180]}) — "
            f"transcript au presse-papiers, colle avec Cmd+V "
            f"(Réglages Système › Confidentialité › Accessibilité)"
        )
        return
    backend = "quartz" if native else "system-events"
    print(f"deliver: {_seq_tag(seq)}paste (macos/{backend}): cmd+v")


def _type_into_focus(
    text: str,
    target: "DeliveryTarget | str | None" = None,
    before_paste=None,
    seq: "int | None" = None,
) -> None:
    # Callers used to pass a bare wm_class. Keep that shape working.
    if isinstance(target, str) or target is None:
        focus_class = target or ""
        pid = ""
    else:
        focus_class = target.wm_class
        pid = target.pid
    if _on_macos():
        if before_paste is not None:
            try:
                before_paste()
            except Exception:
                pass
        _macos_paste(seq, pid=pid if settings.get("deliver_to") == "origin" else "")
        return
    if _on_wayland():
        # Wayland always pastes (typing garbles azerty). Chunk the long/
        # multi-line ones so the editor doesn't fold them into "[Pasted text]".
        if _should_chunk(text):
            if shutil.which("ydotool") is None:
                print(
                    f"deliver: {_seq_tag(seq)}ydotool absent — transcript au "
                    f"presse-papiers, colle avec Ctrl+V"
                )
                return
            if before_paste is not None:
                try:
                    before_paste()
                except Exception:
                    pass
            _paste_chunks(
                text,
                _wayland_combo(focus_class),
                _wayland_paste_key,
                label="(wayland)",
                newline_mode=resolve_newline_mode(focus_class),
                seq=seq,
            )
        else:
            _wayland_paste(focus_class, before_paste, seq=seq)
        return
    subprocess.run(
        ["xdotool", "keyup", *_MODIFIERS],
        check=False,
        timeout=5,
        env=locale_env.utf8_env(),
    )
    # Paste, don't type. `xdotool type` remaps the keymap per off-keymap char and
    # storms gnome-shell into re-grabbing all its bindings (see module docstring);
    # even short ASCII fires a couple of MappingNotify. The clipboard already
    # holds the exact text (deliver() set it first), and `xdotool key ctrl+v` uses
    # only existing keycodes → zero keymap churn. So paste UNCONDITIONALLY —
    # never re-type (see _paste_into_focus). Long/multi-line text pastes
    # progressively so it stays rereadable before you send.
    if shutil.which("xsel") is not None:
        if _should_chunk(text):
            wm_class, combo = _x11_focus_combo(focus_class)
            _paste_chunks(
                text,
                combo,
                _x11_paste_key,
                label=f"into '{wm_class.strip() or '?'}'",
                newline_mode=resolve_newline_mode(wm_class),
                seq=seq,
            )
        else:
            _paste_into_focus(focus_class, seq=seq)
        return
    # No clipboard tool at all. This app froze GNOME once by TYPING (the
    # per-off-keymap-char remap → MappingNotify storm → gnome-shell rebind →
    # desktop freeze), so typing is NO LONGER the silent default here. The text
    # is already on the clipboard (deliver() set it via to_clipboard, which
    # itself warns + no-ops when xsel is gone), so the honest degrade is: leave
    # it there, tell the user loudly, and let them paste by hand or install xsel.
    # Typing is a deliberate opt-in for a box where losing the take is worse than
    # a transient churn — TUPARLES_ALLOW_TYPE_FALLBACK=1.
    if os.environ.get("TUPARLES_ALLOW_TYPE_FALLBACK") != "1":
        msg = (
            "xsel absent — text left on the clipboard, paste it manually (install "
            "xsel for automatic paste; set TUPARLES_ALLOW_TYPE_FALLBACK=1 to type)"
        )
        print(f"deliver: {_seq_tag(seq)}{msg}")
        _notify("TuParles", msg)
        return
    # Opt-in typing path. delay 10: at 2 ms, ibus/app input queues drop and
    # reorder chars under load ("l'application et" landed as "l'applicat ionet"
    # while the history DB held the correct text). The old "frozen keyboard"
    # complaint that motivated delay 2 was the stuck-modifier bug above.
    print(
        f"deliver: {_seq_tag(seq)}xsel absent — TYPING directly "
        f"(TUPARLES_ALLOW_TYPE_FALLBACK=1; off-keymap/long text may churn the "
        f"keymap and jank the desktop)"
    )
    subprocess.run(
        ["xdotool", "type", "--delay", "10", "--", text],
        check=True,
        timeout=120,
        env=locale_env.utf8_env(),
    )


# --- Voice command execution -------------------------------------------------
# Editing commands (see commands.py) act on the focused window with the SAME
# backends as paste — xdotool on X11, ydotool on Wayland — and the same
# best-effort contract (a failed keystroke is logged, never raised; the worst
# case is the user redoes it). Key NAMES (BackSpace, ctrl+z) are used on both;
# the Wayland/ydotool path mirrors the shipped paste path and still wants live
# validation on a real Wayland session (dev machine is X11).

# Universal editing keystrokes. ctrl+BackSpace deletes a word backward in
# essentially every text widget; shift+Home selects to line start so the
# follow-up BackSpace clears the line.
_DELETE_KEYS = {
    "word": "ctrl+BackSpace",
    "char": "BackSpace",
}


# Voice-edit key names → the macOS key code System Events understands.
# cmd is the Mac equivalent of the ctrl these chords use on Linux.
_MACOS_KEY_CODES = {
    "BackSpace": 51,
    "delete": 51,
    "Home": 115,
    "Return": 36,
    "enter": 36,
    "z": 6,
    "a": 0,
    "v": 9,
}


def _macos_keystroke(combo: str) -> None:
    """One chord via System Events, pressed and released with no gap.

    `key code N using {modifier down}` holds the key for the whole call, and
    key repeat fires it again. down/up is one tap. Best-effort: a refused
    keystroke is logged, never raised — the same contract as xdotool/ydotool."""
    parts = combo.split("+")
    key = parts[-1]
    code = _MACOS_KEY_CODES.get(key)
    if code is None:
        print(f"deliver: touche macOS inconnue « {key} » — ignorée")
        return
    modifiers = []
    for mod in parts[:-1]:
        name = {
            "ctrl": "command",
            "cmd": "command",
            "shift": "shift",
            "alt": "option",
        }.get(mod.lower())
        if name:
            modifiers.append(name)
    # Modifiers go down, the key taps once, modifiers come up. `key code`
    # while a modifier is held is one tap; a `using` clause holds the key
    # for the whole call and key repeat fires it again.
    lines = [f"key down {name}" for name in modifiers]
    lines.append(f"key code {code}")
    lines.extend(f"key up {name}" for name in reversed(modifiers))
    script = 'tell application "System Events"\n' + "\n".join(lines) + "\nend tell"
    try:
        subprocess.run(
            ["osascript", "-e", script],
            check=False,
            timeout=10,
            env=locale_env.utf8_env(),
        )
    except (subprocess.SubprocessError, OSError) as exc:
        print(f"deliver: touche macOS échouée ({str(exc)[:80]})")


def _send_key(combo: str) -> None:
    if _on_macos():
        _macos_keystroke(combo)
    elif _on_wayland():
        _wayland_paste_key(combo)
    else:
        _x11_paste_key(combo)


def _send_key_n(combo: str, n: int) -> None:
    for _ in range(max(1, n)):
        _send_key(combo)


def _execute_delete(cmd) -> str:
    if cmd.unit == "all":
        _send_key("ctrl+a")
        _send_key("BackSpace")
        return "tout effacé"
    if cmd.unit == "line":
        # Select to line start and delete; the extra BackSpace between lines
        # eats the joining newline so successive lines actually collapse.
        for i in range(max(1, cmd.count)):
            if i:
                _send_key("BackSpace")
            _send_key("shift+Home")
            _send_key("BackSpace")
        n = max(1, cmd.count)
        return f"{n} ligne{'s' if n > 1 else ''} effacée{'s' if n > 1 else ''}"
    combo = _DELETE_KEYS.get(cmd.unit, "ctrl+BackSpace")
    _send_key_n(combo, cmd.count)
    noun = "caractère" if cmd.unit == "char" else "mot"
    s = "s" if cmd.count > 1 else ""
    return f"{cmd.count} {noun}{s} effacé{s}"


# Fire-and-forget children (a launched terminal, a notify-send) are spawned
# detached — we never wait on them. But an un-waited child lingers as a
# <defunct> zombie until its parent reaps it, and this daemon runs for hours, so
# they would slowly accumulate. Keep a small bag of handles and poll() them on
# each new spawn: a finished child is harvested on the next launch, bounding the
# count without ever blocking on a still-open terminal.
_detached: "list[subprocess.Popen]" = []


def _spawn_detached(argv: list[str]) -> bool:
    """Launch `argv` detached, best-effort, reaping any finished prior children
    first. Returns True if the spawn was issued. Tolerant of a test double whose
    Popen returns a non-process (only real handles are tracked/polled)."""
    survivors = []
    for p in _detached:
        try:
            if p.poll() is None:  # still running → keep; finished → reaped by poll
                survivors.append(p)
        except Exception:
            pass  # not a real Popen (test) or already gone — drop it
    _detached[:] = survivors
    try:
        proc = subprocess.Popen(
            argv,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            env=locale_env.utf8_env(),
        )
    except OSError:
        return False
    # Track only a real handle (a test double may return None); the poll loop
    # above tolerates anything, so this just avoids churn.
    if proc is not None and hasattr(proc, "poll"):
        _detached.append(proc)
    return True


def _open_terminal() -> str:
    for term in (
        "gnome-terminal",
        "kgx",
        "org.gnome.Console",
        "konsole",
        "alacritty",
        "kitty",
        "xterm",
    ):
        if shutil.which(term) and _spawn_detached([term]):
            return "terminal ouvert"
    return "terminal indisponible"


def execute_command(cmd) -> str:
    """Run a parsed voice Command against the focused window. Returns a short
    French label for the confirmation toast. Never raises — like delivery, a
    command that misfires at the OS layer is logged, not crashed (a failed
    edit just means the user retries; a crash loses the daemon)."""
    if cmd.action == "delete":
        label = _execute_delete(cmd)
    elif cmd.action == "undo":
        _send_key("ctrl+z")
        label = "annulé"
    elif cmd.action == "open_terminal":
        label = _open_terminal()
    elif cmd.action == "help":
        label = _show_help()
    else:
        label = cmd.action
    print(f"command: {cmd.action} → {label}")
    return label


def _show_help() -> str:
    """Spoken help (#85): pop the cheat-sheet summary as a desktop notification,
    fire-and-forget (notify-send blocks if waited on). The full searchable panel
    is the tray/settings view (#83); this answers 'que peux-tu faire' on the
    spot. No notify-send → just point at the CLI in the confirmation toast."""
    from tuparles import cheatsheet

    if not shutil.which("notify-send"):
        return "aide : tuparles cheatsheet"
    body = cheatsheet.as_text(brief=True)
    _spawn_detached(
        ["notify-send", "-a", "TuParles", "TuParles — que puis-je faire ?", body]
    )
    return "aide affichée"


def _macos_write_clipboard(text: str) -> bool:
    """Write a Unicode string directly, including from the decode worker."""
    try:
        from AppKit import NSPasteboard, NSPasteboardTypeString
        from objc import autorelease_pool

        with autorelease_pool():
            board = NSPasteboard.generalPasteboard()
            if board is None:
                return False
            board.clearContents()
            return bool(board.setString_forType_(text, NSPasteboardTypeString))
    except Exception:
        return False


def to_clipboard(text: str) -> None:
    """Put `text` on the clipboard, passing explicit UTF-8 to clipboard tools.

    The bytes are explicit (`encode("utf-8")`), and so is the child's locale
    (`env=locale_env.utf8_env()`): a GUI/launchd launch has no LANG/LC_CTYPE,
    and macOS `pbcopy` then decodes stdin as Mac Roman — every accented take
    landed on the pasteboard as `√†`/`√™`/`√¥`. Both halves are load-bearing;
    the env alone would leave a locale-dependent Python encode, and the
    explicit bytes alone would leave pbcopy converting them.
    """
    if _on_macos():
        if _macos_write_clipboard(text):
            return
        print("deliver: macos clipboard fallback: pbcopy")
        subprocess.run(
            ["pbcopy"],
            input=text.encode("utf-8"),
            check=True,
            timeout=10,
            env=locale_env.utf8_env(),
        )
        return
    # On Wayland only wl-copy reaches the clipboard ydotool pastes from; xsel
    # writes the XWayland clipboard, which GNOME doesn't sync back, so the
    # paste would deliver stale/empty text. Don't fall through to it silently
    # — warn and bail (a broken setup, since setup_wayland.sh installs it).
    if _on_wayland():
        if shutil.which("wl-copy") is None:
            print("wl-copy absent — installe wl-clipboard, sinon le collage échoue")
            return
        subprocess.run(
            ["wl-copy"],
            input=text.encode("utf-8"),
            check=True,
            timeout=10,
            env=locale_env.utf8_env(),
        )
        return
    # X11: xsel owns the clipboard. Absent → don't raise (deliver() would abort a
    # correctly-decoded take); warn and let _type_into_focus fall back to typing.
    if shutil.which("xsel") is None:
        print(
            "xsel absent — installe xsel, sinon le presse-papiers et le collage échouent"
        )
        return
    subprocess.run(
        ["xsel", "--clipboard", "--input"],
        input=text.encode("utf-8"),
        check=True,
        timeout=10,
        env=locale_env.utf8_env(),
    )


# Clipboard preserve/restore (#28). Pasting clobbers whatever the user had
# copied; with `clipboard_restore` on we snapshot it first and put it back after
# the paste settles. The clipboard is TYPED, though — it can hold an image or
# files, not just text. A text-only snapshot of an image is empty, and writing
# that back would DESTROY the image (implicit data loss). So we only ever
# snapshot+restore when the clipboard is genuinely text; anything else, we leave
# our pasted text in place rather than nuke a payload we can't faithfully hold.

# Let the target app actually consume the paste (Ctrl+V) before we hand the old
# clipboard back — otherwise a late-reading app could paste the restored value
# instead of the dictation. Generous: the decode worker is sequential, so a beat
# here costs nothing the next take would notice.
_CLIPBOARD_RESTORE_SETTLE = 0.4

# X11 selection targets that mean "plain text" (xclip TARGETS / wl-paste types).
_TEXT_TARGETS = {"UTF8_STRING", "STRING", "TEXT", "COMPOUND_TEXT"}


def is_text_clipboard(targets: "list[str] | None") -> bool:
    """True iff the clipboard's advertised types are safe to snapshot+restore as
    text. None/empty (we couldn't tell) → False: when unsure, don't risk
    clobbering a non-text payload. An image/files/app type → False. Pure —
    headless-tested, no subprocess."""
    if not targets:
        return False
    saw_text = False
    for t in targets:
        tl = t.lower()
        # Reject FIRST: a non-text payload bails before any text/* match, so
        # "text/uri-list" (a FILE list, not plain text) is caught, not mistaken
        # for text by its "text/" prefix.
        if (
            tl.startswith(("image/", "application/", "x-special/", "audio/", "video/"))
            or "uri-list" in tl
        ):
            return False  # a richer payload a text-only restore would destroy
        if t in _TEXT_TARGETS or tl.startswith("text/"):
            saw_text = True
    return saw_text


def _clipboard_targets() -> "list[str] | None":
    """The types currently on the clipboard, or None if we can't enumerate them
    (tool missing / error). Wayland via `wl-paste --list-types`; X11 via `xclip
    -t TARGETS` when present (xsel can't list targets, so no xclip → None → we
    skip restore rather than guess). macOS has no type probe here, so restore
    declines and the dictated text stays on the pasteboard."""
    if _on_macos():
        return None
    if _on_wayland():
        cmd = ["wl-paste", "--list-types"]
    elif shutil.which("xclip"):
        cmd = ["xclip", "-selection", "clipboard", "-o", "-t", "TARGETS"]
    else:
        return None
    try:
        out = subprocess.run(
            cmd,
            capture_output=True,
            check=False,
            timeout=5,
            env=locale_env.utf8_env(),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return [
        ln.strip()
        for ln in out.stdout.decode("utf-8", errors="replace").splitlines()
        if ln.strip()
    ]


def from_clipboard() -> "str | None":
    """The current clipboard text to restore later, or None when it isn't safely
    text (image/files/unknown) or can't be read — in which case deliver() leaves
    the clipboard alone rather than destroy a non-text payload (#28)."""
    if not is_text_clipboard(_clipboard_targets()):
        return None
    if _on_macos():
        read = ["pbpaste"]
    elif _on_wayland():
        read = ["wl-paste", "--no-newline"]
    else:
        read = ["xsel", "--clipboard", "--output"]
    try:
        out = subprocess.run(
            read,
            capture_output=True,
            check=False,
            timeout=10,
            env=locale_env.utf8_env(),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return out.stdout.decode("utf-8", errors="replace")
