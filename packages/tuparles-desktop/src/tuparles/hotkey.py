"""Global hotkey.

Linux: Right Ctrl + Right Alt pressed together.
macOS: Right Option + Right Command — the same corner of the keyboard. A
built-in Mac keyboard has no right Control, so the Linux chord cannot be
pressed there; the two right-hand modifiers sit where Right Ctrl and Right
Alt sit on the Linux board.

Tap = toggle (recording continues until the next tap). Hold = push-to-talk
(releasing the combo stops the take) — the listener only reports *what the
keys did* (combo engaged / combo released after N seconds); deciding what
that means for the recorder is the Controller's job.

Three backends, one contract:
- X11 and macOS: pynput hears every key (on macOS that needs Accessibility
  permission; without it the listener starts and hears nothing). X11 reports
  Right Alt as alt_r or alt_gr depending on layout, so both are accepted.
- Wayland: the compositor never forwards global keys to clients (that's
  the security model, not a bug), so pynput is deaf there. The evdev
  backend reads /dev/input *below* the compositor instead — needs the
  user in the `input` group; scripts/setup_wayland.sh sets that up.
"""

import os
import selectors
import subprocess
import threading
import time
from collections.abc import Callable
from typing import Any, cast

from tuparles.config import HOTKEY_DEBOUNCE_S, IS_MACOS, IS_WAYLAND

# evdev keycodes are layout-blind: AltGr on an azerty keyboard is still
# KEY_RIGHTALT at this level, so no alt_r/alt_gr split like X11 has.
_EV_KEY = 0x01
_KEY_ESC = 1
_KEY_RIGHTCTRL = 97
_KEY_RIGHTALT = 100


class _ComboState:
    """Edge detector shared by both backends: fires on_toggle when both
    keys go down, reports the hold duration when the combo lets go."""

    def __init__(
        self,
        on_toggle: Callable[[], None],
        on_combo_release: Callable[[float], None] | None,
    ) -> None:
        self._on_toggle = on_toggle
        self._on_combo_release = on_combo_release
        self._last_fire = 0.0
        self._combo_since: float | None = None  # set while both keys are down

    def update(self, has_ctrl: bool, has_alt: bool) -> None:
        if has_ctrl and has_alt:
            if self._combo_since is None:
                now = time.monotonic()
                self._combo_since = now
                gap = now - self._last_fire
                if gap >= HOTKEY_DEBOUNCE_S:
                    self._last_fire = now
                    self._on_toggle()
                else:
                    # A real re-press swallowed by the chatter guard — the
                    # "press didn't register" gap. Logged so it's a measurement,
                    # not a guess; if these show up for legit toggles, the
                    # debounce is still too long.
                    print(f"hotkey: press ignored, debounce {gap:.2f}s")
        elif self._combo_since is not None:
            held = time.monotonic() - self._combo_since
            self._combo_since = None
            if self._on_combo_release is not None:
                self._on_combo_release(held)


class _MacFocusWatcher:
    """Ends a held chord when this app becomes the active one.

    On macOS a click or Cmd-Tab that lands on TuParles swallows the key-up
    of the chord that was still held in the previous app. pynput never sees
    the release, so a push-to-talk take stays open and never pastes. The
    activation itself is the release: the fingers left the other app.

    Event-driven: NSWorkspace's activation notification, watched on a
    dedicated thread's run loop. The old 5×/s osascript poll cost a
    process spawn (~30 ms CPU, 160 ms wall) forever — invisible in the
    daemon's CPU count, real on the Energy pane. Falls back to a slow
    poll only if the bindings won't arm.
    """

    _FALLBACK_POLL_S = 2.0

    def __init__(self, on_lost: Callable[[], None]) -> None:
        self._on_lost = on_lost
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run, name="mac-focus-watch", daemon=True
        )

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        try:
            from AppKit import NSWorkspace
        except ImportError:
            self._run_poll()
            return
        try:
            self._run_observed(NSWorkspace)
        except Exception as e:
            print(f"focus-watch: observer down ({str(e)[:80]}), repli sur le sondage")
            self._run_poll()

    def _run_observed(self, ns_workspace) -> None:
        import objc
        from Foundation import NSDate, NSDefaultRunLoopMode, NSObject, NSRunLoop

        NSWorkspace = ns_workspace

        class _Observer(NSObject):
            # A new NSObject subclass per watcher: callbacks ride the run
            # loop of the thread that registered, which is our own thread.
            def onActivate_(self, note) -> None:  # ObjC selector naming
                app = note.userInfo().objectForKey_("NSWorkspaceApplicationKey")
                if app and app.processIdentifier() == os.getpid():
                    self.callback()

        obs = _Observer.alloc().init()
        obs.callback = self._on_lost
        center = NSWorkspace.sharedWorkspace().notificationCenter()
        center.addObserver_selector_name_object_(
            obs, "onActivate:", "NSWorkspaceDidActivateApplicationNotification", None
        )
        pool = objc.NSAutoreleasePool.alloc().init()
        try:
            rl = NSRunLoop.currentRunLoop()
            while not self._stop.is_set():
                rl.runMode_beforeDate_(
                    NSDefaultRunLoopMode,
                    NSDate.dateWithTimeIntervalSinceNow_(0.5),
                )
        finally:
            center.removeObserver_(obs)
            del pool

    def _run_poll(self) -> None:
        was_front = False
        while not self._stop.wait(self._FALLBACK_POLL_S):
            try:
                out = subprocess.run(
                    [
                        "osascript",
                        "-e",
                        'tell application "System Events" to get unix id of first process whose frontmost is true',
                    ],
                    capture_output=True,
                    text=True,
                    timeout=1,
                    check=False,
                ).stdout.strip()
                front = out == str(os.getpid())
            except (OSError, subprocess.SubprocessError):
                continue
            if front and not was_front:
                self._on_lost()
            was_front = front


class _MacMonitorListener:
    """NSEvent monitors — the AppKit way to see other apps' keys.

    Global + local monitors on flagsChanged ride the run loop the Qt event
    loop already pumps: no extra thread, no CGEventTap, and the only TCC
    grant they need is Accessibility (already required for the paste).
    pynput's tap, by contrast, needs Input Monitoring and dies silently
    without it (its IS_TRUSTED check is a different grant from delivery —
    the deaf-listener bug this backend exists to retire). Right Command
    (54) + Right Option (61): keyCodes, so left/right stay distinct, and
    bare modifiers are visible — Carbon's RegisterEventHotKey can do
    neither. Observe-only: keys keep reaching the focused app.
    """

    _RIGHT_CMD, _RIGHT_OPT, _ESC = 54, 61, 53

    def __init__(
        self,
        on_toggle: Callable[[], None],
        on_combo_release: Callable[[float], None] | None = None,
        on_cancel: Callable[[], None] | None = None,
    ) -> None:
        self._state = _ComboState(on_toggle, on_combo_release)
        self._on_cancel = on_cancel
        self._down: set[int] = set()
        self._monitors: list = []

    def start(self) -> None:
        from AppKit import (
            NSEvent,
            NSEventMaskFlagsChanged,
            NSEventMaskKeyDown,
        )

        mask = NSEventMaskFlagsChanged | NSEventMaskKeyDown
        # Global = other apps' keys; local = our own windows focused (the
        # local handler must return the event — returning None consumes it,
        # and Esc must keep reaching the focused field).
        self._monitors.append(
            NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(mask, self._handle)
        )
        self._monitors.append(
            NSEvent.addLocalMonitorForEventsMatchingMask_handler_(
                mask, self._handle_local
            )
        )

    def stop(self) -> None:
        from AppKit import NSEvent

        for m in self._monitors:
            NSEvent.removeMonitor_(m)
        self._monitors.clear()

    def join(self) -> None:
        pass  # no thread: handlers ride the main run loop

    def force_release(self) -> None:
        """The chord's key-up will not arrive (app switch). Both keys up."""
        if not self._down:
            return
        self._down.clear()
        self._state.update(False, False)

    def _handle_local(self, ev):
        self._handle(ev)
        return ev  # never consume: monitors observe, they don't swallow

    def _handle(self, ev) -> None:
        from AppKit import NSEventModifierFlagCommand, NSEventModifierFlagOption

        code = ev.keyCode()
        if code == self._ESC:
            # Observe-only cancel: Esc still reaches the focused app, the
            # controller no-ops unless a take is live — same as pynput's.
            if self._on_cancel is not None:
                self._on_cancel()
            return
        if code not in (self._RIGHT_CMD, self._RIGHT_OPT):
            return
        flag = (
            NSEventModifierFlagCommand
            if code == self._RIGHT_CMD
            else NSEventModifierFlagOption
        )
        self._apply(code, bool(ev.modifierFlags() & flag))

    def _apply(self, code: int, is_down: bool) -> None:
        """Pure state transition — the testable seam (no AppKit needed)."""
        if is_down:
            self._down.add(code)
        else:
            self._down.discard(code)
        self._state.update(self._RIGHT_CMD in self._down, self._RIGHT_OPT in self._down)


class _PynputListener:
    def __init__(
        self,
        on_toggle: Callable[[], None],
        on_combo_release: Callable[[float], None] | None = None,
        on_cancel: Callable[[], None] | None = None,
    ) -> None:
        from pynput import keyboard

        if IS_MACOS:
            # Right Option + Right Command. pynput names the right Command
            # key cmd_r; alt_r is Right Option.
            self._right_ctrl = {keyboard.Key.cmd_r}
            self._right_alt = {keyboard.Key.alt_r}
        else:
            self._right_ctrl = {keyboard.Key.ctrl_r}
            self._right_alt = {keyboard.Key.alt_r, keyboard.Key.alt_gr}
        self._esc = keyboard.Key.esc  # _on_press runs after __init__ returns,
        # where the local `keyboard` is gone — capture the key object now.
        self._state = _ComboState(on_toggle, on_combo_release)
        self._on_cancel = on_cancel
        self._pressed: set = set()
        self._listener = keyboard.Listener(
            on_press=self._on_press, on_release=self._on_release
        )
        # Only the Mac chord loses its key-up across an app switch. Linux
        # hears the release through evdev or X, below the focus change.
        self._focus_watch: _MacFocusWatcher | None = (
            _MacFocusWatcher(self.force_release) if IS_MACOS else None
        )

    def start(self) -> None:
        self._listener.start()
        if IS_MACOS:
            # pynput's tap dies silently when AXIsProcessTrusted() is False
            # at listener start: no exception, no key ever arrives — only a
            # logging warning nobody configured. Its own signal is
            # Listener.IS_TRUSTED, set once the listener thread has probed
            # TCC. Print it: under Spotlight/launchd stdout is the only log.
            trusted: bool | None = None
            for _ in range(20):  # ≤2s: the thread probes TCC at startup
                time.sleep(0.1)
                trusted = self._listener.__dict__.get("IS_TRUSTED")
                if trusted is not None:
                    break
            if trusted is False:
                print(
                    "hotkey: pynput IS_TRUSTED=False — l'event tap est mort. "
                    "Réglages Système › Confidentialité et sécurité › "
                    "Accessibilité › TuParles."
                )
        if self._focus_watch is not None:
            self._focus_watch.start()

    def join(self) -> None:
        self._listener.join()

    def stop(self) -> None:
        if self._focus_watch is not None:
            self._focus_watch.stop()
        self._listener.stop()

    def force_release(self) -> None:
        """The chord's key-up will not arrive. Treat both keys as up."""
        if not self._pressed:
            return
        self._pressed.clear()
        self._update()

    def _update(self) -> None:
        self._state.update(
            bool(self._pressed & self._right_ctrl),
            bool(self._pressed & self._right_alt),
        )

    def _on_press(self, key) -> None:
        # Esc aborts an in-flight take. We only *observe* it (pynput doesn't
        # suppress), so Esc still reaches the focused app — the controller
        # no-ops unless we're recording, making this a free global cancel.
        if key == self._esc and self._on_cancel is not None:
            self._on_cancel()
        self._pressed.add(key)
        self._update()

    def _on_release(self, key) -> None:
        self._pressed.discard(key)
        self._update()


class _EvdevListener:
    """Reads keyboards straight from /dev/input — works under any
    compositor, X11 included. Devices are rescanned every few seconds so
    a keyboard plugged in mid-session still triggers takes."""

    _RESCAN_S = 5.0

    def __init__(
        self,
        on_toggle: Callable[[], None],
        on_combo_release: Callable[[float], None] | None = None,
        on_cancel: Callable[[], None] | None = None,
    ) -> None:
        self._state = _ComboState(on_toggle, on_combo_release)
        self._on_cancel = on_cancel
        self._stop_evt = threading.Event()
        self._thread = threading.Thread(
            target=self._loop, name="hotkey-evdev", daemon=True
        )

    @staticmethod
    def keyboard_paths(skip=()) -> list[str]:
        """Readable devices that physically have a Right Ctrl key, minus any
        path in `skip` (already-watched ones — no point reopening them every
        rescan). Skips ydotool's virtual keyboard: watching our own delivery
        tool would let a pasted take re-trigger the listener."""
        import evdev

        paths = []
        for path in evdev.list_devices():
            if path in skip:
                continue
            try:
                dev = evdev.InputDevice(path)
            except OSError:
                continue
            try:
                if "ydotool" in (dev.name or "").lower():
                    continue
                if _KEY_RIGHTCTRL in dev.capabilities().get(_EV_KEY, []):
                    paths.append(path)
            finally:
                dev.close()
        return paths

    def start(self) -> None:
        self._thread.start()

    def join(self) -> None:
        self._thread.join()

    def stop(self) -> None:
        # Signal only — don't join. The daemon thread notices within its
        # select() timeout and closes the devices itself; blocking the GUI
        # thread on the join would stall quit/restart by up to a second, and
        # process teardown closes the fds regardless (they're read, not
        # exclusively grabbed, so nothing else is waiting on them).
        self._stop_evt.set()

    def _loop(self) -> None:
        import evdev

        sel = selectors.DefaultSelector()
        watched: dict[str, evdev.InputDevice] = {}
        # Modifier state per device: Ctrl on one keyboard must not combine
        # with Alt on another (or a stuck modifier on an idle second board)
        # into a phantom combo. Both keys must be down on the same device.
        down: dict[str, dict[int, bool]] = {}
        warned: set[str] = set()
        last_scan = -self._RESCAN_S
        while not self._stop_evt.is_set():
            now = time.monotonic()
            if now - last_scan >= self._RESCAN_S:
                last_scan = now
                for path in self.keyboard_paths(skip=watched):
                    try:
                        dev = evdev.InputDevice(path)
                        sel.register(dev, selectors.EVENT_READ)
                        watched[path] = dev
                        down[path] = {_KEY_RIGHTCTRL: False, _KEY_RIGHTALT: False}
                    except OSError as e:
                        if path not in warned:
                            warned.add(path)
                            print(f"hotkey: {path} illisible ({e}) — ignoré")
            for key, _ in sel.select(timeout=1.0):
                # The selector holds our evdev InputDevice; typeshed types
                # key.fileobj as int|HasFileno, and evdev is an optional Linux
                # dep absent on CI runners — cast to Any so the type-check is
                # consistent whether or not evdev's stubs are installed.
                dev = cast(Any, key.fileobj)
                try:
                    events = list(dev.read())
                except OSError:  # unplugged mid-read
                    sel.unregister(dev)
                    watched.pop(dev.path, None)
                    down.pop(dev.path, None)
                    dev.close()
                    continue
                dev_down = down[dev.path]
                for ev in events:
                    if ev.type != _EV_KEY:
                        continue
                    # Esc press aborts an in-flight take. Unlike pynput we
                    # don't suppress, so Esc still reaches the focused app;
                    # the controller no-ops unless recording (free cancel).
                    if (
                        ev.code == _KEY_ESC
                        and ev.value == 1
                        and self._on_cancel is not None
                    ):
                        self._on_cancel()
                        continue
                    # value: 1 press, 0 release, 2 autorepeat (ignored —
                    # a held combo must not re-toggle the recorder).
                    if ev.code in dev_down and ev.value in (0, 1):
                        dev_down[ev.code] = bool(ev.value)
                        self._state.update(
                            dev_down[_KEY_RIGHTCTRL],
                            dev_down[_KEY_RIGHTALT],
                        )
        for dev in watched.values():
            dev.close()


def HotkeyListener(
    on_toggle: Callable[[], None],
    on_combo_release: Callable[[float], None] | None = None,
    on_cancel: Callable[[], None] | None = None,
):
    """Pick the backend that can actually hear the keys in this session."""
    if IS_MACOS:
        from tuparles import settings

        backend = settings.get("hotkey_mac_backend") or "auto"
        if backend in ("auto", "monitors"):
            try:
                listener = _MacMonitorListener(on_toggle, on_combo_release, on_cancel)
                print(
                    "Hotkey: NSEvent monitors (macOS, Right Option + Right "
                    "Command — Accessibility only, no Input Monitoring)"
                )
                return listener
            except Exception as e:
                print(
                    f"hotkey: NSEvent monitors indisponible ({str(e)[:100]}) — "
                    "repli sur pynput"
                )
        pynput_listener = _PynputListener(on_toggle, on_combo_release, on_cancel)
        print("Hotkey: pynput (macOS, Right Option + Right Command)")
        return pynput_listener
    if IS_WAYLAND:
        try:
            if _EvdevListener.keyboard_paths():
                print("Hotkey: evdev (Wayland)")
                return _EvdevListener(on_toggle, on_combo_release, on_cancel)
        except Exception as e:
            print(f"Hotkey: evdev indisponible ({e})")
        print(
            "Wayland sans accès /dev/input : le raccourci global ne marchera "
            "que dans les fenêtres X11. Lance scripts/setup_wayland.sh puis "
            "rouvre ta session."
        )
    return _PynputListener(on_toggle, on_combo_release, on_cancel)
