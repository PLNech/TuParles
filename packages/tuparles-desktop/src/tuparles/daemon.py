"""The daemon: hotkey → record (live partials in the bubble) → final decode
→ punctuate → deliver into the focused window.

Threading map — Qt owns the main thread, everything else marshals in:
  pynput thread        → Bridge.toggled (queued)  → Controller.toggle (GUI)
  partials thread      → Bridge.partial (queued)  → Bubble.set_partial (GUI)
  final-decode thread  → Bridge.final / .error    → Bubble + deliver
A single engine lock serializes GPU calls so an in-flight partial can
never race the final beam decode.
"""

import os
import queue
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field

import numpy as np
from PySide6.QtCore import QMetaObject, QObject, Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import QApplication

from tuparles import (
    cue,
    history,
    mapping_canary,
    micwatch,
    permissions,
    privacy_policy,
    quickchat,
    settings,
    takes,
    telemetry,
)
from tuparles.audio import Recorder
from tuparles.commands import Command
from tuparles.commands import parse as parse_command
from tuparles.config import (
    HOTKEY_HOLD_S,
    IS_MACOS,
    IS_WAYLAND,
    PARTIAL_MIN_AUDIO_S,
    PARTIAL_PERIOD_S,
    PARTIAL_WINDOW_S,
    SAMPLE_RATE,
)
from tuparles.delivery import (
    DeliveryTarget,
    activate_window,
    capture_target,
    current_window_id,
    deliver,
    execute_command,
    to_clipboard,
)
from tuparles.engine import carryover_context, load_engine, locked_language
from tuparles.gpuwatch import GpuWatch
from tuparles.incremental import IncrementalTake
from tuparles.pipeline import postprocess, preview
from tuparles.preprocess import compress_speech, trim_silence
from tuparles.transcription import Transcription

# Quiet-take rescue (see Controller._rescue_quiet): a final decode carrying
# fewer than RESCUE_PARTIAL_RATIO of the last partial's words is suspect —
# the partials saw content the final lost. Below RESCUE_MIN_PARTIAL_WORDS the
# ratio is noise (a 3-word take), so the rescue never arms.
RESCUE_PARTIAL_RATIO = 0.6
RESCUE_MIN_PARTIAL_WORDS = 5
INCREMENTAL_WINDOW_S = 40


@dataclass
class _IncrementalDecode:
    state: IncrementalTake
    preview_failed: bool = False  # read and written under the engine lock


@dataclass
class _QueuedTake:
    """One stopped take waiting to be decoded + delivered, off the capture
    thread (#14). Carries everything the decode worker needs so an overlapping
    next take can't clobber it: its own audio, the window it was dictated into
    (`target`), the last partial shown (recovery forensics), the stop timing,
    and a monotonic seq (the mini-bubble's identity, #15)."""

    seq: int
    audio: np.ndarray  # int16 mono, the take (silence-trimmed at handoff, #131)
    target: DeliveryTarget = field(default_factory=DeliveryTarget)
    partial: str = ""
    stop_s: float = 0.0
    mode: str = "toggle"  # how the take ended: "hold" (combo released) | "toggle"
    raw_audio_s: float = 0.0  # duration BEFORE the silence trim, for forensics (#131)
    stop_requested_at: float | None = None  # monotonic, at the GUI toggle
    enqueued_at: float | None = None
    incremental: _IncrementalDecode | None = None
    audio_offset: int | None = 0  # leading samples removed, None if unmappable


class Bridge(QObject):
    """Thread-safe funnel: emitted anywhere, delivered on the GUI thread."""

    toggled = Signal()
    combo_released = Signal(float)  # hotkey combo let go after N seconds
    cancelled = Signal()  # Esc — abort an in-flight take
    preview_candidate = Signal(int, str, str)  # generation, raw, display text
    partial = Signal(str)
    final = Signal(str)
    command = Signal(str)  # a voice edit ran — short label for the toast
    status = Signal(str)  # a persistent-STATE notice (e.g. GPU→CPU) — survives a
    # busy bubble by queuing + re-firing on idle, never a silent drop (#132)
    error = Signal(str)
    state = Signal(str)  # idle | recording | processing — tray glyph follows
    queued = Signal(int)  # a take entered the decode queue (seq) — mini-bubble (#15)
    delivered = Signal(int)  # that take landed (seq) — mini-bubble clears (#15)
    recovered = Signal(str)  # final lost, the painted partial salvaged (#27) —
    # the bubble dissolves the dimmed partial in amber, never a red recant


def backend_shift_message(
    backend: str, already_announced: bool, reason: str | None = None
) -> str | None:
    """The one-time backend-shift toast (#27): the first time a decode lands on
    CPU after the GPU has given up mid-session, name the fallback so the bubble
    going green→blue reads as honest rather than broken. `reason` is the
    engine's `cpu_reason`: on battery the move is a choice, so the toast says
    so instead of sounding like a breakdown. Returns None while still on GPU or
    once already announced. Pure — headless-tested."""
    if backend == "cpu" and not already_announced:
        if reason == "battery":
            return "Sur batterie : passé sur CPU pour l'économiser"
        return "Passé sur CPU, un peu plus lent"
    return None


class Controller(QObject):
    """Owns recorder + engine + worker threads. Slots run on the GUI thread."""

    def __init__(
        self, engine, recorder: Recorder, bubble, bridge: Bridge, carnet=None
    ) -> None:
        super().__init__()
        self._engine = engine
        self._bubble = bubble
        self._bridge = bridge
        self._recorder = recorder
        # Le Carnet (duck-typed): when it is the focused window at take-start
        # the take lands in its buffer instead of pasting (see toggle/_deliver).
        self._carnet = carnet
        self._engine_lock = threading.Lock()  # partials vs final decode
        self._partial_stop: threading.Event | None = None
        self._incremental: _IncrementalDecode | None = None
        self._preview_generation = 0
        self._press_started_take = False  # hold-to-talk: release only stops
        # a recording the same press started, never an ongoing toggled take
        self._target = DeliveryTarget()  # window snapshotted when a take starts
        # (class → paste combo + newline mode; id → origin-window paste, #13/#14)
        self._last_edit: Command | None = None  # last delete, for "un peu plus"
        self._entry_source = "hotkey"  # how the current take was started (telemetry)
        self._last_partial = ""  # most recent partial shown — forensics for an
        # empty final decode ("partials showed text, then Rien entendu"; #10)
        self._stopping = False  # the recorder is being torn down off the GUI
        # thread; blocks a second toggle from racing stop() (#10 freeze fix).
        # Held only for the (usually fast) teardown — decode runs on the queue
        # worker, so the next take starts the moment stop() returns (#14).
        self._last_delivered = ""  # last delivered text + when, for onset
        self._last_delivered_t = 0.0  # context-carryover into the next take (#18)
        # The language of that delivery — the carryover's language gate reads
        # it (a French mistranslation must not bias the next English take,
        # 2026-11-13 forensics).
        self._last_delivered_lang: str | None = None
        # The decode queue (#14): stop() enqueues a _QueuedTake and re-arms
        # capture immediately; one persistent worker drains it in order so each
        # take's decode + delivery can lag behind the next take's capture — the
        # "speak, send, speak again, never blocked" flow. Depth is bounded at
        # start time (queue_depth_cap) so a wedged engine can't pile up audio.
        self._decode_q: queue.Queue[_QueuedTake | None] = queue.Queue()
        self._seq = 0  # monotonic take id, the mini-bubble's identity (#15)
        self._pending = 0  # takes enqueued or in-flight, not yet delivered
        self._pending_lock = threading.Lock()
        self._ending_via_hold = False  # the next stop came from a combo RELEASE
        # (push-to-talk), not a second press (toggle) — recorded per take so the
        # journal tells the two apart when a delivery goes wrong
        self._backend_announced = False  # the one-time GPU→CPU toast has fired (#27)
        self._gpu_watch = GpuWatch()  # desktop notification: GPU wanted, unused
        # Read-only keymap-churn gauge (#10): counts MappingNotify on the X
        # display so each take's delivery can report whether its pastes churned
        # the keymap (the gnome-shell rebind storm that froze the desktop).
        # Fail-open — start() disables itself on any error, never affects us.
        mapping_canary.start()

    @Slot()
    def toggle_from_hotkey(self) -> None:
        self._entry_source = "hotkey"
        self.toggle()

    @Slot()
    def toggle_from_tray(self) -> None:
        self._entry_source = "tray"
        self.toggle()

    @Slot()
    def toggle(self) -> None:
        if self._stopping:
            print("toggle ignored: recorder still tearing down (_stopping)")
            return  # the recorder is tearing down; ignore until it frees so a
            # fast second press can't race the off-GUI stop() (#10)
        if self._recorder.recording:
            stop_requested_at = time.monotonic()
            self._press_started_take = False
            self._stopping = True
            if self._partial_stop is not None:
                self._partial_stop.set()
            # stop() drains/closes the PortAudio stream and once stalled 65 s
            # (id 162). It used to run HERE on the GUI thread → whole-UI freeze.
            # Now stop() runs on a worker and ENQUEUES the take for decode; the
            # GUI thread only flips state and returns, and _stopping clears the
            # moment the recorder frees — so the NEXT take can start while this
            # one is still decoding (#14). The guard serializes only the (fast)
            # teardown, not the decode.
            partial, target = self._last_partial, self._target
            incremental, self._incremental = self._incremental, None
            mode = "hold" if self._ending_via_hold else "toggle"
            self._ending_via_hold = False
            self._bubble.start_processing()
            self._bridge.state.emit("processing")
            threading.Thread(
                target=self._stop_and_enqueue,
                args=(target, partial, mode, stop_requested_at, incremental),
                daemon=True,
            ).start()
        else:
            # Structural depth cap (#14): if decodes have stacked up to the cap a
            # wedged engine would otherwise grow RAM unbounded — refuse the new
            # take with a toast rather than pile on another audio buffer. Never a
            # silent drop; the user is told to wait.
            cap = int(settings.get("queue_depth_cap"))
            if self._pending >= cap:
                self._bridge.error.emit(f"File pleine ({self._pending}), patiente")
                return
            self._press_started_take = True
            self._last_partial = ""  # fresh take, no preview shown yet (#10)
            self._preview_generation += 1
            # The event belongs to this take. A later start cannot clear it.
            stop_event = self._partial_stop = threading.Event()
            self._incremental = None
            # Le Carnet preset: when the notepad holds focus at take-start the
            # destination is its editor buffer — anchor the live cursor here on
            # the GUI thread, before any decode, so the take lands where the
            # caret was when the user started speaking.
            preset: DeliveryTarget | None = None
            if self._carnet is not None and self._carnet.is_active_target():
                preset = DeliveryTarget(
                    wm_class="carnet",
                    sink="carnet",
                    anchor=self._carnet.begin_take(),
                )
            if getattr(self._engine, "supports_incremental", False) and settings.get(
                "incremental_mlx"
            ):
                state = IncrementalTake(self._engine)
                state.stop_requested = stop_event.is_set
                self._incremental = _IncrementalDecode(state)
            # The bubble and the tray go live NOW, before the mic opens.
            # Opening the stream on this thread stalled the whole UI 2.7 s on
            # the first Mac take (the watchdog logged it): the press felt dead
            # and the glyph froze until the stream answered. The open runs on
            # a worker; _stopping holds re-entry until it frees, the same guard
            # the teardown already uses.
            self._stopping = True
            self._bubble.start_recording()
            self._bridge.state.emit("recording")
            threading.Thread(
                target=self._arm_capture,
                args=(stop_event, self._preview_generation, self._incremental, preset),
                daemon=True,
                name="arm-capture",
            ).start()

    def _arm_capture(
        self,
        stop_event: threading.Event,
        generation: int,
        incremental: _IncrementalDecode | None,
        preset: DeliveryTarget | None = None,
    ) -> None:
        """Open the mic off the GUI thread, then say the take is armed.

        The destination window is snapshotted here, on the worker, while the
        bubble is still fading in and has not taken focus. Captures class +
        (X11) window id, so a take can paste back where it was dictated even
        after focus moves. Empty fields fall back to a live read at delivery.
        A Carnet preset is kept as-is: the worker must never overwrite it with
        whatever window happens to hold focus once the mic opens.
        """
        try:
            self._target = preset if preset is not None else capture_target()
            self._recorder.start()
            warm = getattr(self._engine, "warm", None)
            if callable(warm):
                warm()  # idle-unloaded GPU reloads while the user speaks
            cue.play_start()  # opt-in soft tick: capture is live, speak now
            telemetry.event("entry.dictation", source=self._entry_source)
            print(
                f"take armed: src={self._entry_source} "
                f"target={self._target.wm_class or '?'!r} @{self._target.window_id or '?'}"
            )
        except Exception as exc:
            stop_event.set()
            self._partial_stop = None
            self._incremental = None
            print(f"take arm failed: {str(exc)[:120]}")
            self._bridge.error.emit("Micro indisponible")
            self._bridge.state.emit("idle")
        else:
            threading.Thread(
                target=self._partials_loop,
                args=(stop_event, generation, incremental),
                daemon=True,
            ).start()
        finally:
            self._stopping = False

    @Slot()
    def cancel(self) -> None:
        """Esc: abort the current take. Stop the recorder and DISCARD its
        audio — no decode, no delivery, nothing recorded. No-op when idle so
        a global Esc never does anything except dismiss a live take."""
        if not self._recorder.recording or self._stopping:
            return
        self._press_started_take = False
        self._stopping = True  # block re-entry while the stream tears down
        if self._partial_stop is not None:
            self._partial_stop.set()
        self._incremental = None
        self._bubble.cancel()
        self._emit_state()
        print("take cancelled (Esc)")

        def _drain() -> None:
            # stop() off the GUI thread — Esc on a long take could stall in the
            # same 65 s PortAudio teardown and freeze the UI otherwise (#10).
            # Cancel DISCARDS the audio: no enqueue, no decode, no delivery.
            try:
                self._recorder.stop()  # return value dropped on purpose
            finally:
                self._stopping = False
                self._emit_state()

        threading.Thread(target=_drain, daemon=True).start()

    @Slot(float)
    def on_combo_release(self, held_s: float) -> None:
        """Hold-to-talk: combo held past the threshold → release ends the take.
        A short tap leaves the recording running (toggle mode)."""
        if (
            held_s >= HOTKEY_HOLD_S
            and self._recorder.recording
            and self._press_started_take
        ):
            self._ending_via_hold = True  # this stop is a push-to-talk release
            self.toggle()

    def _hide_bubble_for_paste(self) -> None:
        """Wayland only: the bubble steals keyboard focus (Mutter ignores the
        no-focus hints X11 honours), so a ydotool paste fired while it's up
        lands in the bubble, not the user's window. Hide it first — focus
        returns to the target — and the final-text emit re-shows it after.
        Called from the delivery worker thread, so the hide is marshalled onto
        the GUI thread and blocks until done before the keystroke fires."""
        QMetaObject.invokeMethod(
            self._bubble, "hide", Qt.ConnectionType.BlockingQueuedConnection
        )

    def _partials_loop(
        self,
        stop_event: threading.Event,
        generation: int,
        incremental: _IncrementalDecode | None,
    ) -> None:
        """Self-paced greedy preview of this recording's bounded audio tail."""
        if incremental is None:
            # The capability probe can switch backends. Serialize it and the
            # language reset with any decode left running from a prior take.
            with self._engine_lock:
                if stop_event.is_set() or not getattr(
                    self._engine, "supports_partials", False
                ):
                    return
                self._reset_partial_language()
        while not stop_event.is_set():
            started = time.monotonic()
            # Tail window only: the bubble elides left so older audio is
            # invisible anyway, and a bounded window bounds decode latency
            # (full-buffer re-decode fell behind ~1 Hz on long takes). The
            # engine owns the length — GPU keeps the long context window, the
            # CPU `base` model wants a short one so its one-language-per-window
            # detection tracks the current language (#3 follow-up). Hot-read so
            # a setting change applies to the next tick, no restart.
            window_s = getattr(self._engine, "partial_window_s", PARTIAL_WINDOW_S)
            if incremental is not None and not incremental.preview_failed:
                audio, offset = self._recorder.snapshot_with_offset(
                    max_samples=SAMPLE_RATE * INCREMENTAL_WINDOW_S
                )
            else:
                audio = self._recorder.snapshot(max_samples=SAMPLE_RATE * window_s)
                offset = 0
            if audio.size >= SAMPLE_RATE * PARTIAL_MIN_AUDIO_S:
                with self._engine_lock:
                    if stop_event.is_set():
                        return
                    try:
                        if incremental is not None and not incremental.preview_failed:
                            try:
                                text = incremental.state.update(audio, offset=offset)
                            except Exception:
                                incremental.preview_failed = True
                                if stop_event.is_set():
                                    return
                                print(
                                    "incremental preview failed; returning to full-take decoding"
                                )
                                text = incremental.state.transcribe_partial(audio)
                        elif incremental is not None:
                            text = incremental.state.transcribe_partial(audio)
                        else:
                            text = self._engine.transcribe_partial(audio)
                    except Exception:
                        text = ""  # a dropped partial is invisible; final decode rules
                if text and not stop_event.is_set():
                    # Cap what reaches the UI: a hallucination loop can emit
                    # thousands of chars and text layout is O(length) per
                    # frame. The bubble shows ~600 chars at most anyway.
                    if len(text) > 800:
                        text = "…" + text[-800:]
                    # Miss-forensics keep the RAW decoder text (what it actually
                    # said, #10); the bubble shows the display-only preview so
                    # what you watch matches what will land — punctuation,
                    # slashes, lexicon fixes live, no repeat-collapse, no command
                    # parsing (#132). The two stay separate on purpose.
                    self._bridge.preview_candidate.emit(generation, text, preview(text))
            elapsed = time.monotonic() - started
            stop_event.wait(max(0.1, PARTIAL_PERIOD_S - elapsed))

    def _reset_partial_language(self) -> None:
        reset_lang = getattr(self._engine, "reset_partial_language", None)
        if callable(reset_lang):
            reset_lang()

    @Slot(int, str, str)
    def _publish_partial(self, generation: int, raw: str, display: str) -> None:
        """Discard queued previews after stop/cancel or a later take starts."""
        if (
            generation != self._preview_generation
            or self._stopping
            or not self._recorder.recording
            or self._partial_stop is None
            or self._partial_stop.is_set()
        ):
            return
        self._last_partial = raw  # only text that actually reached the bubble
        self._bridge.partial.emit(display)

    def start(self) -> None:
        """Spawn the persistent decode worker. Called once from run(); kept out
        of __init__ so a Controller built in a test never spawns a thread that
        would block on an empty queue."""
        threading.Thread(target=self._decode_worker, daemon=True).start()

    def _emit_state(self) -> None:
        """The tray glyph reflects the whole pipeline, not just one take:
        recording while the mic is live, processing while any take is still
        decoding/queued, idle only when nothing is in flight (#14)."""
        if self._recorder.recording:
            state = "recording"
        elif self._pending > 0 or self._stopping:
            state = "processing"
        else:
            state = "idle"
        self._bridge.state.emit(state)

    def _stop_and_enqueue(
        self,
        target: DeliveryTarget,
        partial: str,
        mode: str = "toggle",
        stop_requested_at: float | None = None,
        incremental: _IncrementalDecode | None = None,
    ) -> None:
        """Worker entry for a toggle-stop: drain the recorder (the 65 s freeze
        risk, off the GUI thread) then ENQUEUE the take for decode. Clearing
        _stopping the instant stop() returns frees the recorder so the next take
        starts immediately — capture and decode are now decoupled (#14)."""
        t_stop = time.monotonic()
        try:
            audio = self._recorder.stop()
            stop_s = time.monotonic() - t_stop
            raw_s = audio.size / SAMPLE_RATE
            # Trim dead lead/tail before the take enters the queue (#131), so EVERY
            # engine (GPU, whisper.cpp, qwen) decodes the shorter buffer for free —
            # the CPU rungs, which decode every silent second, gain the most. Trims
            # the returned copy ONLY; Recorder._chunks (live capture) is untouched.
            # Never raises (see trim_silence); off → the raw buffer, unchanged.
            offset: int | None = 0
            if settings.get("trim_silence"):
                trimmed = trim_silence(audio)
                if incremental is not None and trimmed is not audio:
                    # Incremental timestamps refer to the untrimmed capture.
                    # A copy or a strided view cannot prove a contiguous span.
                    if (
                        trimmed.dtype == audio.dtype
                        and trimmed.flags.c_contiguous
                        and np.shares_memory(trimmed, audio)
                    ):
                        offset, remainder = divmod(
                            trimmed.ctypes.data - audio.ctypes.data, audio.itemsize
                        )
                        if (
                            remainder
                            or offset < 0
                            or offset + trimmed.size > audio.size
                        ):
                            offset = None
                    else:
                        offset = None
                audio = trimmed
            trimmed_s = audio.size / SAMPLE_RATE
            self._seq += 1
            take = _QueuedTake(
                seq=self._seq,
                audio=audio,
                target=target,
                partial=partial,
                stop_s=stop_s,
                mode=mode,
                raw_audio_s=raw_s,
                incremental=incremental,
                audio_offset=offset,
                stop_requested_at=t_stop
                if stop_requested_at is None
                else stop_requested_at,
            )
            with self._pending_lock:
                self._pending += 1
            take.enqueued_at = time.monotonic()
            self._decode_q.put(take)
            self._bridge.queued.emit(take.seq)
            # Forensics first-class: name the trim delta at the moment it happens.
            trim_note = (
                f" (trimmed {raw_s:.1f}→{trimmed_s:.1f}s)"
                if raw_s - trimmed_s > 0.05
                else ""
            )
            print(
                f"take #{take.seq} queued: {trimmed_s:.1f}s{trim_note}, "
                f"mode={mode}, pending={self._pending}"
            )
        finally:
            self._stopping = False  # recorder freed — the next take may start
            self._emit_state()

    def _decode_worker(self) -> None:
        """Drain the decode queue in order, one take at a time. Sequential by
        design: a single engine, and onset-carryover (#18) reads the previous
        delivery, so order matters. A None is the shutdown sentinel."""
        while True:
            take = self._decode_q.get()
            try:
                if take is None:
                    return
                self._finish(take)
            except Exception:  # _finish has its own belt; never kill the worker
                pass
            finally:
                self._decode_q.task_done()

    def _deliver(
        self, text: str, target: DeliveryTarget, seq: int | None = None
    ) -> None:
        """Route delivery to the take's origin window when asked (#14).

        Wayland keeps the bubble-hide path (no refocus-by-id there). On X11 in
        "origin" mode, if focus has ACTUALLY moved since the take was spoken,
        refocus the dictation window, paste, then hand focus back to where the
        user is now — so a queued take lands where it belongs without stranding
        them. No overlap (focus unchanged) → a plain paste in place, unchanged.

        `seq` is threaded into delivery so every `deliver:` log carries the take
        id — `journalctl | grep 'deliver:'` then tells the whole delivery story."""
        if target.sink == "carnet" and self._carnet is not None:
            # Le Carnet: straight into the document buffer — no clipboard, no
            # paste, no Wayland bubble-hide. commit_from_worker only emits, so
            # it is safe from the decode worker. If the Carnet is gone (None),
            # fall through to normal delivery so the text is never lost.
            self._carnet.commit_from_worker(text, target.anchor)
            return
        if IS_WAYLAND:
            # Wayland can't refocus a window by id, and the bubble steals
            # focus, so hide it before the paste. macOS does not: the bubble
            # is a no-focus overlay, and a blocking hide there stalled the
            # paste behind the GUI thread.
            deliver(text, target, before_paste=self._hide_bubble_for_paste, seq=seq)
            return
        origin = target.window_id
        if settings.get("deliver_to") == "origin" and origin:
            here = current_window_id()
            if here and here != origin:
                activate_window(origin)
                deliver(text, target, seq=seq)
                activate_window(here)  # polite: return the user where they were
                return
        deliver(text, target, seq=seq)

    def _rescue_quiet(self, take: _QueuedTake, text: str, result, context):
        """Rescue second pass for quiet takes (2026-07-15 forensics).
        Returns (text, result, adopted) — adopted is None when the rescue
        didn't arm, False when it fired but the original stayed richer, True
        when the re-decode won (persisted per-row as `rescued`).

        The failure signature: the user spoke quietly, the live partials caught
        the content (window-local normalization + sequential decode are
        resilient), but the FINAL decode lost large chunks — a loud transient
        (the push-to-talk clack) pinned the peak-driven normalization gain and
        the batched pipeline collapsed on the still-quiet speech. The last
        painted partial rides in the take (`take.partial`, recovery forensics),
        so a final that lands far below it is detectable on the spot: re-decode
        a speech-compressed copy (the lab's winning chain: recall 0.58 → 0.98,
        n=3 consented takes) and keep whichever result carries more words.

        Fires rarely by construction (partial ≥ RESCUE_MIN_PARTIAL_WORDS words
        AND final < RESCUE_PARTIAL_RATIO of it), costs one extra decode only
        then, and never makes a take worse: the richer text wins, and any
        failure keeps the original. It's a setting (`quiet_rescue`, default on).
        """
        if not settings.get("quiet_rescue"):
            return text, result, None
        final_words = len(text.split())
        partial_words = len(take.partial.split())
        if (
            partial_words < RESCUE_MIN_PARTIAL_WORDS
            or final_words >= partial_words * RESCUE_PARTIAL_RATIO
        ):
            return text, result, None
        try:
            conditioned = compress_speech(take.audio)
            with self._engine_lock:
                t0 = time.monotonic()
                result2 = self._transcribe_full(take, conditioned, context)
                redecode_s = time.monotonic() - t0
            # on_syntax_fire stays None: the first pass already counted this
            # take's syntax telemetry; a rescue must not double-count it.
            text2 = postprocess(result2.text)
            rescued_words = len(text2.split())
            verdict = "adopted" if rescued_words > final_words else "kept original"
            print(
                f"rescue: final {final_words}w < partial {partial_words}w, "
                f"re-decoded → {rescued_words}w ({verdict}, {redecode_s:.2f}s)"
            )
            telemetry.event(
                "rescue.fired",
                seq=take.seq,
                adopted=rescued_words > final_words,
                final_words=final_words,
                partial_words=partial_words,
                rescued_words=rescued_words,
            )
            if rescued_words > final_words:
                return text2, result2, True
            return text, result, False
        except Exception as exc:  # a failed rescue must never cost the take
            print(f"rescue failed ({str(exc)[:80]}); keeping original")
        return text, result, None

    def _take_language(
        self, incremental: _IncrementalDecode | None = None
    ) -> str | None:
        """The language the in-flight take will decode in, as far as it is
        knowable BEFORE the final decode — the carryover gate's other half.

        Priority: the language_lock, then a single selected language (both pin
        the decode structurally), then the partials' sticky detection for THIS
        take — the engine has been previewing the same audio, so its tracker
        is the only pre-decode signal in auto/multi mode. None when nothing
        pins it, and the gate then drops the carryover (in doubt, drop)."""
        lock = locked_language()
        if lock:
            return lock
        selected = settings.get("languages") or []
        if len(selected) == 1:
            return str(selected[0]).lower()
        if incremental is not None:
            return (
                None
                if incremental.preview_failed
                else incremental.state.partial_language
            )
        return getattr(self._engine, "partial_language", None)

    def _transcribe_full(
        self, take: _QueuedTake, audio: np.ndarray, context: str | None
    ) -> Transcription:
        if take.incremental is not None:
            return take.incremental.state.transcribe_full(audio, context)
        return self._engine.transcribe(audio, context)

    def _finish(self, take: _QueuedTake) -> None:
        started = time.monotonic()
        queue_s = started - take.enqueued_at if take.enqueued_at is not None else 0.0
        audio, stop_s = take.audio, take.stop_s
        try:
            # Acquiring the lock can block behind an in-flight partial decode:
            # measure that wait apart from the decode it gates.
            # Onset context-carryover (#18): a take starting soon after the last
            # delivery gets that tail as decode left-context, so the cold-started
            # first words ("on vient" → "rien") and a re-dictation after a delete
            # decode better. Bias-only; GPU-only in practice (qwen ignores it).
            t_lock = time.monotonic()
            used_incremental = False
            incremental = take.incremental
            with self._engine_lock:
                lock_wait_s = time.monotonic() - t_lock
                context = carryover_context(
                    self._last_delivered,
                    time.monotonic() - self._last_delivered_t,
                    enabled=bool(settings.get("context_carryover")),
                    window_s=float(settings.get("context_carryover_window_s")),
                    max_chars=int(settings.get("context_carryover_max_chars")),
                    # The hint rides only when both takes agree on language.
                    carried_lang=self._last_delivered_lang,
                    take_lang=(
                        self._take_language(incremental)
                        if incremental is not None
                        else self._take_language()
                    ),
                )
                t_decode = time.monotonic()
                if (
                    incremental is not None
                    and not incremental.preview_failed
                    and take.audio_offset is not None
                ):
                    try:
                        result = incremental.state.finish(
                            audio, context, offset=take.audio_offset
                        )
                        used_incremental = incremental.state.used_incremental
                    except Exception:
                        print("incremental final failed; decoding the full take")
                        result = self._transcribe_full(take, audio, context)
                else:
                    result = self._transcribe_full(take, audio, context)
                decode_s = time.monotonic() - t_decode
            t_post = time.monotonic()
            syntax_used: list[str] = []
            text = postprocess(result.text, on_syntax_fire=syntax_used.append)
            post_s = time.monotonic() - t_post
            if used_incremental:
                candidate = parse_command(text)
                if candidate is not None and candidate.action != "literal":
                    # A dropped or revised word can turn dictation into an
                    # edit. Only a full decode may authorize that edit.
                    t_lock = time.monotonic()
                    with self._engine_lock:
                        t_decode = time.monotonic()
                        lock_wait_s += t_decode - t_lock
                        result = self._transcribe_full(take, audio, context)
                        decode_s += time.monotonic() - t_decode
                    used_incremental = False
                    t_post = time.monotonic()
                    syntax_used.clear()
                    text = postprocess(result.text, on_syntax_fire=syntax_used.append)
                    post_s += time.monotonic() - t_post
            for name in syntax_used:
                telemetry.event("syntax.used", name=name)
            # Quiet-take rescue: when the final lands far below what the live
            # partials already showed, re-decode a speech-compressed copy and
            # keep the richer result (see _rescue_quiet).
            text, result, rescued = self._rescue_quiet(take, text, result, context)
            if incremental is not None:
                telemetry.event(
                    "decode.incremental",
                    seq=take.seq,
                    used=used_incremental and not rescued,
                    committed_s=incremental.state.committed_samples / SAMPLE_RATE,
                )
            # Command layer: a take is EITHER an edit command or text, never
            # both. A literal-escape ('dis "efface"') unwraps back to text.
            cmd = parse_command(text)
            if cmd is not None and cmd.action == "literal":
                text, cmd = cmd.text, None
            if cmd is not None:
                self._run_command(cmd)
                return  # an edit is not a transcript — no delivery, no history
            # Quick-chat (#89): a whole-take trigger expands to canned text, which
            # is then delivered + recorded like any dictation. None → pass through.
            expansion = quickchat.expand_active(text)
            if expansion is not None:
                telemetry.event("quickchat.fired")
                text = expansion
            if text:
                t1 = time.monotonic()
                mn0 = mapping_canary.count()
                self._deliver(text, take.target, take.seq)
                delivered_at = time.monotonic()
                deliver_s = delivered_at - t1
                mn_delta = mapping_canary.count() - mn0
                # Remember for the next take's onset carryover (#18) — text,
                # and the language the carryover gate compares against.
                self._last_delivered = text
                self._last_delivered_lang = result.language
                self._last_delivered_t = time.monotonic()
                audio_s = audio.size / SAMPLE_RATE
                # `from Xs` names the pre-trim length when the silence trim fired
                # (#131) — the decode below ran on the shorter buffer.
                trim_note = (
                    f" (from {take.raw_audio_s:.0f}s)"
                    if take.raw_audio_s - audio_s > 0.05
                    else ""
                )
                # Wall time also includes worker startup, trim, queue, rescue
                # and command parsing. Delivery returning does not establish
                # when the target app painted the paste.
                total_note = (
                    f", stop_to_delivery {delivered_at - take.stop_requested_at:.2f}s"
                    if take.stop_requested_at is not None
                    else ""
                )
                # On macOS these use the same clock as mach_absolute_time in
                # the paste receiver. Measure from the GUI stop, regardless
                # of when a log watcher reads this line.
                if IS_MACOS and take.stop_requested_at is not None:
                    total_note += (
                        f", stop_mono_s={take.stop_requested_at:.9f}"
                        f", delivery_mono_s={delivered_at:.9f}"
                    )
                print(
                    f"take #{take.seq} delivered: {audio_s:.0f}s audio{trim_note}, "
                    f"{len(text)} chars, lang={result.language}, mode={take.mode}, "
                    f"→{take.target.wm_class or '?'!r} | stop {stop_s:.2f}s, "
                    f"lock {lock_wait_s:.2f}s, decode {decode_s:.2f}s, "
                    f"post {post_s:.2f}s, deliver {deliver_s:.2f}s, "
                    f"queue {queue_s:.2f}s{total_note}"
                )
                # Keymap-churn canary (#10): how many MappingNotify this take's
                # delivery caused. +0 is the win (paste-only is layout-blind);
                # anything higher pins the gnome-shell rebind storm on us. Only
                # when the canary actually armed (X11 + python-xlib), else silent.
                if mapping_canary.enabled():
                    print(f"deliver: take #{take.seq} mapping_notify=+{mn_delta}")
                # A success event to pair against entry.dictation (the request):
                # requests minus deliveries = the deliveries that went missing.
                telemetry.event(
                    "deliver.done",
                    seq=take.seq,
                    mode=take.mode,
                    chars=len(text),
                    wm_class=take.target.wm_class,
                )
                try:
                    # Minimize before persist: the verbatim text was just
                    # delivered above; only block-tier PII is stripped from the
                    # stored record (#115). The metric drift from placeholders
                    # is within noise (each masked span ≈ one token).
                    take_id = history.record(
                        privacy_policy.redact_for_storage(text),
                        engine=getattr(
                            self._engine, "engine_name", type(self._engine).__name__
                        ),
                        audio_s=audio_s,
                        decode_s=decode_s,
                        deliver_s=deliver_s,
                        lang=result.language,
                        lang_prob=result.language_prob,
                        # The last painted partial, redacted exactly like the
                        # text (same speech, same PII strip, same per-row
                        # share_ok consent) — the durable witness the rescue
                        # arbitrates against (2026-07-15).
                        partial=(
                            privacy_policy.redact_for_storage(take.partial)
                            if take.partial
                            else None
                        ),
                        rescued=rescued,
                    )
                    # Dev-only (TUPARLES_DEV): stash the raw audio keyed to this
                    # row so it can be replayed across engines/seeds. No-op for
                    # everyone else; never the redacted text — replay needs the
                    # real acoustics. See takes.py / scripts/replay_takes.py.
                    if take_id is not None:
                        takes.save_take(take_id, audio)
                except Exception:
                    pass  # a lost history row must never cost a delivery
                self._bridge.final.emit(text)
                # Backend-shift toast (#27): if THIS decode is the one that fell
                # back to CPU, say so once — emitted after the final flash so the
                # notice wins the bubble (the text already landed in the window).
                msg = backend_shift_message(
                    getattr(self._engine, "active_backend", "gpu"),
                    self._backend_announced,
                    getattr(self._engine, "cpu_reason", None),
                )
                if msg and settings.get("backend_toast"):
                    # The status channel queues-and-re-fires if the bubble is
                    # busy, so marking it announced here is honest: the notice is
                    # never dropped, only deferred (#132). It used to ride
                    # `command`→show_final, which early-returns while recording —
                    # so a fallback landing mid-take-N+1 was announced-yet-unshown,
                    # the anatomy of "GPU→CPU went unnoticed for two days".
                    self._backend_announced = True
                    self._bridge.status.emit(msg)
                if settings.get("backend_toast"):
                    self._gpu_watch.check(self._engine)
            else:
                # Empty final decode — the "Rien entendu" black hole. It records
                # no history row (and so no id-keyed WAV), so without this the
                # one failure most worth debugging leaves zero trace. Print the
                # forensics (raw decode, what the partials showed, timings) and,
                # in dev mode, stash the audio under misses/ for replay (#10).
                audio_s = audio.size / SAMPLE_RATE
                miss_path = takes.save_miss(audio)
                signal = micwatch.assess(audio)
                telemetry.event(
                    "take.miss", seq=take.seq, mode=take.mode, mic=signal.verdict
                )
                print(
                    f"take #{take.seq} miss: {audio_s:.1f}s audio, empty final, "
                    f"mode={take.mode} | raw={result.text!r}, "
                    f"last_partial={take.partial!r} | decode {decode_s:.2f}s"
                    + (f" | saved {miss_path}" if miss_path else "")
                )
                if not self._recover_with_partial("Rien entendu", take.partial):
                    # A dead or near-silent signal is the MIC's miss, not the
                    # decoder's — say so, and log the fixes (never run them).
                    mic_msg = (
                        micwatch.bubble_message(signal)
                        if settings.get("mic_watch")
                        else None
                    )
                    if mic_msg:
                        print(
                            f"mic: {signal.verdict} (peak {signal.peak}, "
                            f"rms {signal.rms:.1f})"
                        )
                        for hint in micwatch.diagnose():
                            print(
                                f"mic hint: {hint.text}"
                                + (f"  fix: {hint.fix}" if hint.fix else "")
                            )
                        self._bridge.error.emit(mic_msg)
                    else:
                        # Softer copy (#27): a lost final isn't the user's fault —
                        # don't blame their voice ("Rien entendu"), own the miss.
                        self._bridge.error.emit("Je n'ai pas bien saisi")
        except Exception as exc:  # surface in the bubble, never crash
            if not self._recover_with_partial("Décodage raté", take.partial):
                self._bridge.error.emit(str(exc)[:120])
        finally:
            with self._pending_lock:
                self._pending -= 1
            self._bridge.delivered.emit(take.seq)  # mini-bubble clears (#15)
            self._emit_state()

    def _recover_with_partial(self, reason: str, partial: str = "") -> bool:
        """Recovery belt (#10): when the final decode is lost — an exception, or
        empty while a partial was visibly painted — salvage that take's last
        partial by copying it to the clipboard (NEVER auto-paste a provisional;
        the final is the truth and this isn't it) and telling the user it's
        there. Takes the partial per-take (#14: an overlapping next take may have
        already reset the live one). Returns True iff a partial was saved."""
        partial = partial.strip()
        if not partial:
            return False
        # Match what the eye saw: the bubble painted the previewed partial (#132),
        # so preview it here too — the words copied to the clipboard (and re-shown
        # in amber below) are byte-for-byte what was on screen, never a silent
        # recant to the raw decoder text. preview() is display-only + pure, so
        # this stays clipboard-safe and never parses a command.
        partial = preview(partial)
        try:
            to_clipboard(partial)
        except Exception:
            return False
        print(f"recovery: {reason}; partial copied ({len(partial)} chars)")
        # Never recant (#27): show the salvaged partial itself, dimmed and amber
        # with a 'Ctrl+V' badge — the words you saw stay on screen instead of
        # red-flipping to a failure. The reason stays in the journal for forensics.
        self._bridge.recovered.emit(partial)
        return True

    def _resolve_nudge(self, cmd: Command) -> Command | None:
        """'un peu plus' = one more unit of the last edit; 'un peu moins' = undo
        one step. No prior edit → None (nothing to nudge)."""
        if self._last_edit is None:
            return None
        if cmd.direction == "more":
            return Command("delete", unit=self._last_edit.unit, count=1)
        return Command("undo")

    def _run_command(self, cmd: Command) -> None:
        """Execute a voice edit on the focused window. Runs on the decode
        worker thread (like deliver), so the Wayland bubble-hide is marshalled
        to the GUI thread first — otherwise the keystroke lands in the focus-
        stealing bubble, not the user's window (see _hide_bubble_for_paste)."""
        telemetry.event("command.fired", name=cmd.action)
        if cmd.action == "nudge":
            resolved = self._resolve_nudge(cmd)
            if resolved is None:
                self._bridge.command.emit("rien à ajuster")
                return
            cmd = resolved
        if IS_WAYLAND or IS_MACOS:
            self._hide_bubble_for_paste()
        label = execute_command(cmd)
        # Remember the last destructive edit so a later "un peu plus" can chain;
        # an undo clears it (there's nothing left to extend).
        self._last_edit = cmd if cmd.action == "delete" else None
        self._bridge.command.emit(label)


def _rss_mb() -> float:
    """Current resident memory in MB, for the heartbeat — so the next freeze's
    timeline shows whether we were growing. Best-effort; 0.0 if /proc is absent."""
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024
    except OSError:
        pass
    return 0.0


def _macos_notify(title: str, body: str) -> None:
    """A notification that belongs to TuParles: clicking it activates the
    app, not Script Editor (osascript notifications are attributed there,
    and an empty AppleScript document is a poor landing page)."""
    try:
        from AppKit import NSUserNotification, NSUserNotificationCenter

        note = NSUserNotification.alloc().init()
        note.setTitle_(title)
        note.setInformativeText_(body)
        NSUserNotificationCenter.defaultUserNotificationCenter().deliverNotification_(
            note
        )
    except Exception:
        subprocess.run(
            ["osascript", "-e", f'display notification "{body}" with title "{title}"'],
            check=False,
        )


def _macos_executable_path() -> str:
    """The real Mach-O executable path of this process (macOS
    `_NSGetExecutablePath`), or '' when unavailable.

    The .app bundle's embedded-Python stub (scripts/macos_app_main.m) runs the
    boot script without populating sys.argv, but the kernel still knows which
    bundle binary is running."""
    try:
        import ctypes

        libc = ctypes.CDLL(None)
    except (OSError, ImportError):
        return ""
    get_path = getattr(libc, "_NSGetExecutablePath", None)
    if get_path is None:
        return ""
    size = 1024
    for _ in range(4):
        buffer = ctypes.create_string_buffer(size)
        needed = ctypes.c_uint32(size)
        try:
            result = get_path(buffer, ctypes.byref(needed))
        except (OSError, ValueError):
            return ""
        if result == 0:
            return os.fsdecode(buffer.value)
        if needed.value <= size or needed.value > 1_048_576:
            return ""
        size = int(needed.value)
    return ""


def _restart_command(argv: list[str] | None = None) -> tuple[str, list[str]] | None:
    """Resolve `(executable, argv)` for an in-place restart, or None if no
    executable path can be found.

    A normal CLI launch carries a real argv[0] and is exec'd unchanged. The
    macOS .app bundle stub leaves sys.argv[0] empty; resolve the bundle
    executable (falling back to sys.executable) and give execv a non-empty
    argv[0] — the stub ignores argv and boots its script anew."""
    args = list(sys.argv if argv is None else argv)
    if args and args[0]:
        return args[0], args
    executable = _macos_executable_path() or (sys.executable or "")
    if not executable:
        return None
    return executable, [executable, *args[1:]]


def _restart_daemon(recorder) -> None:
    """Become a fresh daemon in place. execv swaps the process image, so the
    instance flock (CLOEXEC) releases exactly when the new self takes over —
    no window for a double daemon or an orphaned one."""
    if recorder.recording:
        return  # never drop an in-flight take; stop dictating first
    command = _restart_command()
    if command is None:
        print(
            "Redémarrage impossible : chemin de l'exécutable introuvable — "
            "relance TuParles à la main."
        )
        return
    executable, argv = command
    print("Redémarrage…")
    os.execv(executable, argv)


def run() -> None:
    import fcntl
    from pathlib import Path

    # First breath, twice over. The locale first: a GUI/launchd launch has no
    # LANG/LC_CTYPE, and every text-converting child (pbcopy, osascript,
    # notify-send) would then speak Mac Roman — the accented-paste mojibake.
    # `cli.main()` already installs it; this covers a direct `daemon.run()`
    # (tests, embedding) and keeps the guarantee with the daemon itself.
    from tuparles import locale_env

    locale_env.ensure_process_locale()

    # Then the log, before any import that could die: a headless launch
    # (login item, Finder) must leave its prints — and its traceback — in
    # the boot log, or a silent death is undiagnosable (see bootlog.py).
    from tuparles import bootlog

    if bootlog.redirect_if_headless():
        from tuparles.bugreport import app_version

        print(f"TuParles {app_version()} — headless boot, log: {bootlog.LOG_FILE}")

    from tuparles.carnet import Carnet
    from tuparles.hotkey import HotkeyListener
    from tuparles.tray import Tray
    from tuparles.ui import BubbleGroup

    # GNOME launches us with stdout piped to journald, which Python block-
    # buffers: the forensic prints below never flushed during the freeze
    # hunts. Line-buffer explicitly so the journal sees them as they happen.
    sys.stdout.reconfigure(line_buffering=True)  # type: ignore[union-attr]  # always a TextIO here

    # Single instance: two daemons mean two hotkey listeners — every take
    # double-toggles and double-delivers. The flock dies with the process,
    # so a crashed daemon never wedges the next launch.
    # Held open for the whole process lifetime on purpose: closing it releases
    # the flock and defeats the single-instance guard. Not a leak.
    lock_file = open(  # noqa: SIM115
        Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "tuparles.lock", "w"
    )
    try:
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("TuParles tourne déjà, cette instance s'efface.")
        # Spotlight launches have no terminal. A silent exit is what made a
        # second open look like the app had not started.
        if IS_MACOS:
            _macos_notify(
                "TuParles",
                "Déjà lancé : l'icône est dans la barre de menus.",
            )
        return

    # Wayland: KWin/Mutter ignore client move()/xprop, so the frameless bubble
    # gets centred and can't pin itself. Render via XWayland (where both work
    # again) unless the user has deliberately forced a platform. Cheapest fix
    # that keeps the X11-isms; we still deliver via the Wayland path (ydotool/
    # wl-clipboard) since XDG_SESSION_TYPE stays "wayland".
    if IS_WAYLAND and not os.environ.get("QT_QPA_PLATFORM"):
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        print("Wayland: rendering the bubble via XWayland (QT_QPA_PLATFORM=xcb).")

    perm_missing: list[str] = []  # macOS only; the tray carries the standing note
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)  # the bubble hides, the daemon lives
    if IS_MACOS:
        # Tray-only: the menu-bar status item is the face of the app; a Dock
        # icon and a Cmd-Tab entry are noise for a push-to-talk daemon.
        # LSUIElement covers the .app bundle; this covers a terminal run,
        # which would otherwise land in the switcher as "Python".
        from AppKit import NSApplication, NSApplicationActivationPolicyAccessory

        NSApplication.sharedApplication().setActivationPolicy_(
            NSApplicationActivationPolicyAccessory
        )
        # Rebuild the .app and TCC forgets you: probe the grants the chord
        # and the mic depend on. Prompts only when a grant is missing, and
        # runs before the hotkey listener starts so a grant given on the
        # spot is used this boot. The tray repeats the warning (a boot
        # notification is gone before it's read).
        perm_missing = permissions.missing_macos_permissions(prompt=True)
        if perm_missing:
            print(
                f"Autorisations manquantes : {' et '.join(perm_missing)}. "
                "Réglages Système › Confidentialité et sécurité, puis relance."
            )
    if app.platformName() == "wayland":
        # Forced native Wayland (no XWayland / overridden): degrade gracefully —
        # bottom-centre placement and all-desktops stickiness are the
        # compositor's call now (see Bubble._make_sticky). Say so, don't pretend.
        print(
            "Note: native Wayland (Qt platform 'wayland'): the compositor "
            "controls bubble placement; bottom-centre and stickiness may not apply."
        )

    print("Warming up the engine…")
    engine = load_engine()

    recorder = Recorder()
    bridge = Bridge()
    # green=GPU, blue=CPU — a pull source for the ambient engine colour. The
    # ResilientEngine flips to "cpu" only on a sticky session fallback.
    backend_source = lambda: getattr(engine, "active_backend", "gpu")  # noqa: E731
    # A group, not a lone Bubble: "bubble_screen" can mirror on every monitor
    # ("all") or follow one, resolved fresh each take. Single-screen modes light
    # exactly one bubble, so this is identical to before on one monitor.
    bubble = BubbleGroup(
        level_source=lambda: recorder.level,
        view=settings.get("view"),
        backend_source=backend_source,
    )
    carnet = Carnet()  # Le Carnet: hidden until the tray opens it (or restored)
    controller = Controller(engine, recorder, bubble, bridge, carnet=carnet)
    controller.start()  # spin up the decode-queue worker (#14)
    if settings.get("backend_toast"):
        controller._gpu_watch.check(engine)  # started without the card? say so now

    bridge.toggled.connect(controller.toggle_from_hotkey)
    bridge.combo_released.connect(controller.on_combo_release)
    bridge.cancelled.connect(controller.cancel)
    bridge.preview_candidate.connect(controller._publish_partial)
    bridge.partial.connect(bubble.set_partial)
    bridge.final.connect(bubble.show_final)
    bridge.command.connect(bubble.show_final)  # edit confirmation toast
    bridge.status.connect(bubble.show_status)  # persistent-state notice (#132)
    bridge.error.connect(bubble.show_error)
    bridge.recovered.connect(bubble.show_recovered)  # never-recant salvage (#27)
    bridge.queued.connect(bubble.on_queued)  # queue chips (#15)
    bridge.delivered.connect(bubble.on_delivered)

    tray = Tray(backend_source=backend_source, level_source=lambda: recorder.level)
    bridge.state.connect(tray.set_state)
    bridge.final.connect(tray.on_final)
    tray.toggle_requested.connect(controller.toggle_from_tray)
    tray.view_changed.connect(bubble.set_view)
    tray.quit_requested.connect(app.quit)
    tray.carnet_requested.connect(carnet.toggle_visible)
    tray.settings_applied.connect(carnet.apply_settings)
    app.aboutToQuit.connect(carnet.save_now)
    if settings.get("carnet_visible"):
        carnet.show_restored()

    def _restart() -> None:
        _restart_daemon(recorder)

    tray.restart_requested.connect(_restart)
    if perm_missing:
        tray.warn_permissions(perm_missing)

    # Cross-env capability report (#29): probe what this box can actually do and
    # log it ONCE, so a gap (an absent xdotool subcommand, no paste tool) is
    # visible at boot instead of surfacing later as a failed paste. Verbose
    # per-tool breakdown when dev mode is on (the contributor surface, #8).
    from tuparles import capability, readiness

    caps = capability.probe()
    print(caps.report(verbose=takes.dev_recording_enabled()))
    issues = readiness.check(caps=caps)
    print(f"readiness: {readiness.describe(issues)}")
    if issues:
        # The tray can be hidden by a menu-bar manager (Ice) — never make it
        # the only voice. A native notification + bubble survive that.
        if IS_MACOS:
            _macos_notify(
                "TuParles — configuration incomplète",
                readiness.notification_text(issues),
            )
        bridge.status.emit(readiness.bubble_text(issues))

    listener = HotkeyListener(
        on_toggle=bridge.toggled.emit,
        on_combo_release=bridge.combo_released.emit,
        on_cancel=bridge.cancelled.emit,
    )
    listener.start()
    app.aboutToQuit.connect(listener.stop)
    chord = "Right Option + Right Command" if IS_MACOS else "Right Ctrl + Right Alt"
    print(f"TuParles daemon up: {chord} to dictate. Ctrl-C quits.")

    # Launch reminder (#8): raw-audio capture writes your UNREDACTED voice to
    # disk, so never let it run unannounced. The tray's red dot is the standing
    # indicator; this is the boot-time word for it.
    if takes.dev_recording_enabled():
        src = (
            "TUPARLES_DEV" if os.environ.get("TUPARLES_DEV") is not None else "Réglages"
        )
        print(
            f"⚠ Mode dev actif ({src}) : l'audio brut non masqué est enregistré sur le disque."
        )

    # First launch (or a release that added an axis): point at the personalization
    # walkthrough. The Qt carousel (#80 view) will surface this inline; until then
    # this nudge is the no-Qt path, gated by should_show() so it stops once done.
    from tuparles import onboarding

    if onboarding.should_show():
        print("Première fois ? Personnalise avec : tuparles onboarding")

    # Qt's loop won't run Python signal handlers unless the interpreter gets
    # scheduled; the no-op timer keeps Ctrl-C responsive.
    # SIGINT is Ctrl-C in a terminal. SIGTERM is what a relaunch sends. Without
    # the handler the Qt loop swallows it and the old daemon keeps the lock.
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    signal.signal(signal.SIGTERM, lambda *_: app.quit())
    waker = QTimer()
    waker.start(200)
    waker.timeout.connect(lambda: None)

    # GUI-stall watchdog: a heartbeat that arrives late means the main
    # thread was blocked — exactly the "UI frozen" reports. One journal
    # line per stall turns the next one from a guess into a measurement.
    stall_last = [time.monotonic()]

    def _stall_check() -> None:
        now = time.monotonic()
        gap = now - stall_last[0]
        if gap > 1.0:
            print(f"GUI stall: main thread blocked ~{gap:.1f}s")
        stall_last[0] = now

    watchdog = QTimer()
    watchdog.timeout.connect(_stall_check)
    watchdog.start(250)

    # Persistent heartbeat: the stall_check above only logs once the GUI thread
    # *resumes*, so a whole-system freeze that ends in a reboot kills us before
    # it ever fires. This beat — from a plain thread, into journald which
    # survives reboots — leaves a timeline: after the next freeze, the last `hb:`
    # line dates when we went silent. gui_lag (now − the GUI thread's last tick)
    # tells the two apart: a big gui_lag with beats still flowing = OUR GUI hung;
    # beats stopping cold until reboot = the whole box froze, not us (#10).
    hb_stop = threading.Event()

    def _heartbeat() -> None:
        from tuparles import delivery

        boot = time.monotonic()
        last_chars = delivery.injected_chars_total()
        last_t = boot
        while not hb_stop.wait(15.0):
            now = time.monotonic()
            gui_lag = now - stall_last[0]
            # chars/s injected since the last beat — an injection burst that
            # lines up with a stall is the freeze signature we chased tonight.
            chars = delivery.injected_chars_total()
            cps = (chars - last_chars) / max(now - last_t, 1e-3)
            last_chars, last_t = chars, now
            print(
                f"hb: up {now - boot:.0f}s "
                f"rss {_rss_mb():.0f}MB gui_lag {gui_lag:.1f}s inject {cps:.0f}c/s"
            )

    threading.Thread(target=_heartbeat, daemon=True).start()
    app.aboutToQuit.connect(hb_stop.set)

    app.exec()
    print("\nÀ la prochaine.")
