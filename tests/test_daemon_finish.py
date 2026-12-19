"""The off-GUI stop + re-entry guard + partial recovery belt (#10), and the
decode queue that decouples capture from decode (#14).

The freeze was `recorder.stop()` blocking the GUI thread (65 s, id 162). The
fix moves stop()+decode off the GUI thread; #14 then enqueues the take so the
next one starts immediately while this one decodes. These pin that wiring with
fakes — no Qt event loop, no real audio, no engine.
"""

import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from tuparles.delivery import DeliveryTarget
from tuparles.engine import Transcription

# daemon.py imports Qt at module load (Controller is a QObject); skip the whole
# module where Qt is absent (CI's light install), like the other Qt-coupled tests.
pytest.importorskip("PySide6")

from tuparles import daemon as daemon_mod
from tuparles.daemon import Controller, _QueuedTake, backend_shift_message


def _take(audio=None, target=None, partial="", seq=1):
    return _QueuedTake(
        seq=seq,
        audio=np.zeros(16_000, dtype=np.int16) if audio is None else audio,
        target=target or DeliveryTarget(),
        partial=partial,
    )


class _Sig:
    """A stand-in for a Qt Signal: records every emit."""

    def __init__(self):
        self.emits = []
        self.emitted = threading.Event()

    def emit(self, *args):
        self.emits.append(args)
        self.emitted.set()


class _Bridge:
    def __init__(self):
        for name in (
            "preview_candidate",
            "partial",
            "final",
            "command",
            "status",
            "error",
            "recovered",
            "state",
            "queued",
            "delivered",
        ):
            setattr(self, name, _Sig())


class _Recorder:
    def __init__(self, recording=True, audio=None):
        self._recording = recording
        self._audio = np.zeros(16_000, dtype=np.int16) if audio is None else audio
        self.stop_calls = 0
        self.start_calls = 0

    @property
    def recording(self):
        return self._recording

    def stop(self):
        self.stop_calls += 1
        self._recording = False
        return self._audio

    def start(self):
        self.start_calls += 1
        self._recording = True

    def snapshot(self, max_samples=None):
        return self._audio[-max_samples:] if max_samples is not None else self._audio

    def snapshot_with_offset(self, max_samples):
        tail = self.snapshot(max_samples=max_samples)
        return tail, self._audio.size - tail.size


class _Bubble:
    def __init__(self):
        self.events = []

    def __getattr__(self, name):
        return lambda *a, **k: self.events.append(name)


def _controller(engine, recorder, bridge):
    return Controller(engine, recorder, _Bubble(), bridge)


def test_start_returns_before_the_mic_opens(monkeypatch):
    """The press must not wait on the mic. Opening the stream on the GUI
    thread stalled the first Mac take 2.7 s; the arm runs on a worker and
    the bubble is already recording when toggle() returns."""
    gate = threading.Event()
    monkeypatch.setattr(
        "tuparles.daemon.capture_target", lambda: DeliveryTarget(wm_class="term")
    )

    class _SlowRecorder:
        recording = False
        start_calls = 0

        def start(self):
            # Held shut until the press has returned, so the assertion below
            # observes the guard still held — the proof the open is off-thread.
            assert gate.wait(3)
            self.start_calls += 1

    rec = _SlowRecorder()
    c = _controller(SimpleNamespace(supports_partials=False), rec, _Bridge())
    c._entry_source = "hotkey"
    c.toggle()
    assert c._bubble.events[0] == "start_recording"  # painted before returning
    assert c._stopping  # the mic has not answered yet
    gate.set()
    _wait_for(lambda: not c._stopping)
    assert rec.start_calls == 1
    assert c._target.wm_class == "term"
    assert not c._stopping


def test_toggle_ignores_press_while_stopping(monkeypatch):
    """A second press during teardown must not race stop() (#10 guard)."""
    rec = _Recorder(recording=True)
    c = _controller(SimpleNamespace(), rec, _Bridge())
    c._stopping = True
    c.toggle()
    assert rec.stop_calls == 0  # guarded — no stop, no worker spawned
    assert rec.start_calls == 0


def test_stop_and_enqueue_drains_recorder_and_queues(monkeypatch):
    """The worker entry calls recorder.stop() (the slow part), enqueues a take
    carrying its target+partial, frees the recorder, and bumps pending (#14)."""
    rec = _Recorder(recording=True)
    bridge = _Bridge()
    c = _controller(SimpleNamespace(), rec, bridge)
    c._stopping = True
    tgt = DeliveryTarget(wm_class="code", window_id="42")
    c._stop_and_enqueue(tgt, "un partiel")
    assert rec.stop_calls == 1
    assert c._stopping is False  # recorder freed → next take may start
    assert c._pending == 1
    take = c._decode_q.get_nowait()
    assert take.target == tgt and take.partial == "un partiel" and take.seq == 1
    assert bridge.queued.emits == [(1,)]  # mini-bubble notified (#15)


def test_enqueue_records_mode(monkeypatch):
    """The take carries how it ended (hold vs toggle) for the journal."""
    c = _controller(SimpleNamespace(), _Recorder(recording=True), _Bridge())
    c._stop_and_enqueue(DeliveryTarget(), "", "hold")
    assert c._decode_q.get_nowait().mode == "hold"


def test_combo_release_marks_hold_then_stops(monkeypatch):
    """A push-to-talk release flags the stop as 'hold' and the enqueued take
    inherits it; a plain toggle stays 'toggle'."""
    from tuparles.config import HOTKEY_HOLD_S

    rec = _Recorder(recording=True)
    c = _controller(SimpleNamespace(), rec, _Bridge())
    captured = {}
    monkeypatch.setattr(
        c,
        "_stop_and_enqueue",
        lambda target, partial, mode, requested, incremental: captured.update(
            mode=mode, requested=requested
        ),
    )

    # Run the spawned worker inline so the assert isn't racing the thread.
    class _Inline:
        def __init__(self, target, args=(), daemon=False):
            self._t, self._a = target, args

        def start(self):
            self._t(*self._a)

    monkeypatch.setattr(daemon_mod.threading, "Thread", _Inline)
    c._press_started_take = True
    c.on_combo_release(HOTKEY_HOLD_S + 0.1)  # held long enough → release ends it
    assert captured["mode"] == "hold"
    assert captured["requested"] <= time.monotonic()
    assert c._ending_via_hold is False  # consumed, not left armed for the next


def _preview_controller(monkeypatch):
    class _Engine:
        supports_partials = True
        partial_window_s = 1

        def __init__(self):
            self.entered = threading.Event()
            self.release = threading.Event()
            self.calls = 0
            self.resets = 0

        def reset_partial_language(self):
            self.resets += 1

        def transcribe_partial(self, audio):
            self.calls += 1
            if self.calls == 1:
                self.entered.set()
                assert self.release.wait(3), "test failed to release first decode"
                return "old preview"
            return "new preview"

    monkeypatch.setattr(daemon_mod, "capture_target", DeliveryTarget)
    monkeypatch.setattr(daemon_mod.cue, "play_start", lambda: None)
    monkeypatch.setattr(daemon_mod.telemetry, "event", lambda *a, **k: None)
    monkeypatch.setattr(
        daemon_mod.settings,
        "get",
        lambda key: 3 if key == "queue_depth_cap" else False,
    )
    engine = _Engine()
    recorder = _Recorder(recording=False)
    bridge = _Bridge()
    controller = _controller(engine, recorder, bridge)
    return controller, engine, recorder, bridge


def _wait_for(predicate):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    pytest.fail("timed out waiting for preview worker")


def _start_take(controller):
    """toggle() returns once the bubble is up; the mic opens on a worker.
    A test that then stops the take waits for that arm to free the guard."""
    controller.toggle()
    _wait_for(lambda: not controller._stopping)


def test_rapid_stop_start_drops_inflight_preview(monkeypatch):
    """A blocked old decode cannot paint into the next recording or reset its
    language state after the next worker starts."""
    c, engine, rec, bridge = _preview_controller(monkeypatch)

    # Drain the recorder off-thread, as production does, without starting a
    # decode worker (which this lifecycle test does not need).
    def drain(*_args):
        rec.stop()
        c._stopping = False

    monkeypatch.setattr(c, "_stop_and_enqueue", drain)
    _start_take(c)
    old_generation = c._preview_generation
    assert engine.entered.wait(3)
    c.toggle()
    _wait_for(lambda: not c._stopping)
    c.toggle()
    new_generation = c._preview_generation
    assert new_generation != old_generation
    engine.release.set()
    _wait_for(lambda: bridge.preview_candidate.emitted.is_set())
    assert engine.calls >= 2
    assert engine.resets == 2  # each take reset under the model lock
    assert all(args[0] == new_generation for args in bridge.preview_candidate.emits)

    # A candidate already queued to the GUI before stop is also rejected when
    # it finally dispatches after the next take begins.
    c._publish_partial(old_generation, "queued old", "Queued old")
    assert bridge.partial.emits == []
    assert c._last_partial == ""
    c._publish_partial(*bridge.preview_candidate.emits[0])
    assert bridge.partial.emits == [("New preview",)]
    assert c._last_partial == "new preview"
    c._partial_stop.set()


def test_cancel_drops_inflight_and_queued_preview(monkeypatch):
    c, engine, rec, bridge = _preview_controller(monkeypatch)
    _start_take(c)
    generation = c._preview_generation
    assert engine.entered.wait(3)
    c.cancel()
    _wait_for(lambda: not c._stopping)
    assert not rec.recording
    engine.release.set()
    _wait_for(lambda: not c._engine_lock.locked())
    assert bridge.preview_candidate.emits == []
    c._publish_partial(generation, "queued old", "Queued old")
    assert bridge.partial.emits == []
    assert c._last_partial == ""


def test_incremental_reuses_only_its_own_take_and_preserves_offsets(monkeypatch):
    states = []
    entered = threading.Event()
    release = threading.Event()
    samples = daemon_mod.SAMPLE_RATE * daemon_mod.INCREMENTAL_WINDOW_S
    raw = np.zeros(samples + 29, dtype=np.int16)
    raw[29] = 42

    class _Incremental:
        def __init__(self, engine):
            self.calls = []
            states.append(self)

        def update(self, pcm, *, offset):
            self.calls.append((pcm.size, offset, pcm[0]))
            assert c._engine_lock.locked()
            assert not self.stop_requested()
            if self is states[0]:
                entered.set()
                assert release.wait(3)
                assert self.stop_requested()
                return "old preview"
            return "new preview"

    c, engine, rec, bridge = _preview_controller(monkeypatch)
    engine.supports_incremental = True
    rec._audio = raw
    monkeypatch.setattr(daemon_mod, "IncrementalTake", _Incremental)
    monkeypatch.setattr(daemon_mod, "trim_silence", lambda pcm: pcm[17:-23])
    monkeypatch.setattr(
        daemon_mod.settings,
        "get",
        lambda key: {
            "queue_depth_cap": 3,
            "incremental_mlx": True,
            "trim_silence": True,
        }.get(key),
    )

    _start_take(c)
    old_generation = c._preview_generation
    assert entered.wait(3)
    c.toggle()
    _wait_for(lambda: not c._stopping)
    queued = c._decode_q.get_nowait()
    assert queued.incremental.state is states[0]
    assert queued.audio_offset == 17
    assert np.shares_memory(queued.audio, raw)
    assert queued.audio.size == raw.size - 40

    _start_take(c)
    release.set()
    assert bridge.preview_candidate.emitted.wait(3)
    assert c._incremental.state is states[1]
    assert states[0].stop_requested()
    assert not states[1].stop_requested()
    assert states[0].calls == [(samples, 29, 42)]
    assert states[1].calls == [(samples, 29, 42)]
    assert engine.calls == 0
    assert bridge.preview_candidate.emits[0][:2] == (
        c._preview_generation,
        "new preview",
    )
    c._publish_partial(old_generation, "old preview", "Old preview")
    assert not bridge.partial.emits

    c.cancel()
    _wait_for(lambda: not c._stopping)
    assert c._incremental is None
    assert c._decode_q.empty()
    assert states[1].stop_requested()


def test_failed_capture_discards_incremental_state_without_preview(monkeypatch):
    c, engine, rec, bridge = _preview_controller(monkeypatch)
    engine.supports_incremental = True

    def failed_start():
        raise RuntimeError("no microphone")

    monkeypatch.setattr(rec, "start", failed_start)
    monkeypatch.setattr(
        daemon_mod.settings,
        "get",
        lambda key: 3 if key == "queue_depth_cap" else key == "incremental_mlx",
    )
    state = SimpleNamespace()
    monkeypatch.setattr(daemon_mod, "IncrementalTake", lambda engine: state)
    _start_take(c)
    assert c._incremental is None
    assert c._partial_stop is None
    assert state.stop_requested()
    assert not bridge.preview_candidate.emits
    assert bridge.error.emits == [("Micro indisponible",)]


def test_incremental_preview_exception_keeps_regular_preview_and_full_final(
    monkeypatch,
):
    class _Incremental:
        committed_samples = 0

        def __init__(self, engine):
            pass

        def update(self, pcm, *, offset):
            raise RuntimeError("incremental preview failed")

        def transcribe_partial(self, pcm):
            return "fallback preview"

        def transcribe_full(self, pcm, context):
            return Transcription("fallback final", language="fr")

    c, engine, _rec, bridge = _preview_controller(monkeypatch)
    engine.supports_incremental = True
    settings_get = daemon_mod.settings.get
    monkeypatch.setattr(
        daemon_mod.settings,
        "get",
        lambda key: True if key == "incremental_mlx" else settings_get(key),
    )
    monkeypatch.setattr(daemon_mod, "IncrementalTake", _Incremental)
    monkeypatch.setattr(daemon_mod, "postprocess", lambda text, **k: text)
    monkeypatch.setattr(daemon_mod.history, "record", lambda *a, **k: None)
    monkeypatch.setattr(c, "_deliver", lambda *a: None)
    _start_take(c)
    assert bridge.preview_candidate.emitted.wait(3)
    assert bridge.preview_candidate.emits[0][1] == "fallback preview"

    c.toggle()
    _wait_for(lambda: not c._stopping)
    queued = c._decode_q.get_nowait()
    assert queued.incremental.preview_failed
    c._finish(queued)
    assert bridge.final.emits == [("fallback final",)]


def test_depth_cap_refuses_new_take_with_toast(monkeypatch):
    """At the queue depth cap a new take is refused with a toast, never a silent
    drop and never another audio buffer piled on (#14)."""
    monkeypatch.setattr(
        daemon_mod.settings, "get", lambda k: 2 if k == "queue_depth_cap" else None
    )
    rec = _Recorder(recording=False)
    bridge = _Bridge()
    c = _controller(SimpleNamespace(), rec, bridge)
    c._pending = 2  # at cap
    c.toggle()
    assert rec.start_calls == 0  # no new recording started
    assert any("File pleine" in e[0] for e in bridge.error.emits)


def test_recover_with_partial_copies_to_clipboard(monkeypatch):
    clip = {}
    monkeypatch.setattr(daemon_mod, "to_clipboard", lambda t: clip.update(text=t))
    bridge = _Bridge()
    c = _controller(SimpleNamespace(), _Recorder(), bridge)
    assert c._recover_with_partial("Rien entendu", "  un partiel sauvé  ") is True
    # Stripped, never auto-pasted, and PREVIEWED (#132) — the line-head capital is
    # exactly what the bubble showed and what the final would have delivered, so
    # the salvage never silently recants to the raw decoder text.
    assert clip["text"] == "Un partiel sauvé"
    # Never recant (#27): the salvage rides the amber `recovered` channel carrying
    # the partial itself, NOT a red error flip. The 'Ctrl+V' hint is the badge now.
    assert bridge.recovered.emits == [("Un partiel sauvé",)]
    assert not bridge.error.emits


def test_recover_with_partial_noop_without_partial(monkeypatch):
    called = []
    monkeypatch.setattr(daemon_mod, "to_clipboard", lambda t: called.append(t))
    c = _controller(SimpleNamespace(), _Recorder(), _Bridge())
    assert c._recover_with_partial("Rien entendu", "   ") is False
    assert called == []  # never touches the clipboard with empty text


def test_finish_decrements_pending_and_signals_delivered(monkeypatch, capsys):
    """_finish must release its pending slot and emit `delivered` so the next
    take isn't blocked at the cap and the mini-bubble clears (#14/#15)."""

    class _Eng:
        def transcribe(self, audio, context=None):
            return Transcription("bonjour", language="fr", language_prob=1.0)

    monkeypatch.setattr(daemon_mod, "deliver", lambda *a, **k: None)
    monkeypatch.setattr(daemon_mod.history, "record", lambda *a, **k: None)
    monkeypatch.setattr(daemon_mod.takes, "save_take", lambda *a, **k: None)
    monkeypatch.setattr(daemon_mod, "postprocess", lambda text, **k: text)
    bridge = _Bridge()
    c = _controller(_Eng(), _Recorder(recording=False), bridge)
    c._pending = 1
    take = _take(seq=7)
    take.stop_requested_at = 10.0
    take.enqueued_at = 10.5
    monkeypatch.setattr(daemon_mod, "time", SimpleNamespace(monotonic=lambda: 12.0))
    c._finish(take)
    assert "queue 1.50s, stop_to_delivery 2.00s" in capsys.readouterr().out
    assert c._pending == 0
    assert bridge.delivered.emits == [(7,)]


def test_empty_final_with_partial_recovers(monkeypatch):
    """Empty decode while a partial was shown → recovery belt fires, not a bare
    'Rien entendu'. The partial comes from the take, not live controller state."""

    class _Eng:
        def transcribe(self, audio, context=None):
            return Transcription("", language=None)

    clip = {}
    monkeypatch.setattr(daemon_mod, "to_clipboard", lambda t: clip.update(text=t))
    monkeypatch.setattr(daemon_mod.takes, "save_miss", lambda audio: None)
    monkeypatch.setattr(daemon_mod, "postprocess", lambda text, **k: text)
    bridge = _Bridge()
    c = _controller(_Eng(), _Recorder(recording=False), bridge)
    c._finish(_take(partial="le partiel visible"))
    # Recovered text is the PREVIEWED partial (#132: what the eye saw), not raw.
    assert clip["text"] == "Le partiel visible"
    # Recovery rides the amber `recovered` channel (the partial), not a red error.
    assert bridge.recovered.emits == [("Le partiel visible",)]


def test_finish_gates_carryover_by_language(monkeypatch):
    """The carryover only rides into a take in the SAME language (2026-11-13:
    a French mistranslation snowballed into the next English take through this
    hint). The take's side of the comparison is the pre-decode signal: here
    the engine's partials-derived language."""

    contexts = []

    class _Eng:
        partial_language = "en"  # this take's partials detected English

        def transcribe(self, audio, context=None):
            contexts.append(context)
            return Transcription("hello there", language="en", language_prob=0.9)

    monkeypatch.setattr(daemon_mod, "deliver", lambda *a, **k: None)
    monkeypatch.setattr(daemon_mod.history, "record", lambda *a, **k: None)
    monkeypatch.setattr(daemon_mod.takes, "save_take", lambda *a, **k: None)
    monkeypatch.setattr(daemon_mod, "postprocess", lambda text, **k: text)
    bridge = _Bridge()
    c = _controller(_Eng(), _Recorder(recording=False), bridge)
    c._last_delivered = "phrase précédente"
    c._last_delivered_t = time.monotonic()
    c._last_delivered_lang = "fr"
    c._finish(_take())
    assert contexts[-1] is None  # French tail into an English take: dropped
    # The delivered language was remembered — the next take compares against it.
    assert c._last_delivered_lang == "en"
    c._finish(_take())
    # Same language: it rides (the tail now naturally being the previous
    # take's own delivery, recorded with its language).
    assert contexts[-1] == "hello there"


@pytest.mark.parametrize(
    ("incremental_text", "full_text", "expected_text", "command", "used"),
    [
        ("bonjour", None, "bonjour", None, True),
        ("annule", "j’annule mon rendez-vous", "j’annule mon rendez-vous", None, False),
        ("annule", "annule", None, "undo", False),
        ("dis annule", None, "annule", None, True),
        ("message court", None, "réponse prédéfinie", None, True),
        (None, "récupération", "récupération", None, False),
    ],
)
def test_incremental_finish_confirmation_and_fallback(
    monkeypatch, incremental_text, full_text, expected_text, command, used
):
    calls = []

    class _Incremental:
        partial_language = "fr"
        used_incremental = True
        committed_samples = daemon_mod.SAMPLE_RATE

        def finish(self, audio, context, *, offset):
            assert c._engine_lock.locked()
            assert audio is take.audio
            calls.append(("incremental", context, offset))
            if incremental_text is None:
                raise RuntimeError("remainder unavailable")
            return Transcription(incremental_text, language="fr")

        def transcribe_full(self, audio, context):
            assert c._engine_lock.locked()
            assert audio is take.audio
            calls.append(("full", context))
            return Transcription(full_text, language="fr")

    engine = SimpleNamespace(partial_language="en")
    bridge = _Bridge()
    c = _controller(engine, _Recorder(recording=False), bridge)
    c._last_delivered = "phrase précédente"
    c._last_delivered_t = time.monotonic()
    c._last_delivered_lang = "fr"
    c._pending = 1
    take = _take()
    take.incremental = daemon_mod._IncrementalDecode(_Incremental())
    take.audio_offset = 53

    seen_commands = []
    events = []
    monkeypatch.setattr(daemon_mod, "locked_language", lambda: None)
    monkeypatch.setattr(daemon_mod, "postprocess", lambda text, **k: text)
    monkeypatch.setattr(daemon_mod.history, "record", lambda *a, **k: None)
    monkeypatch.setattr(
        daemon_mod.telemetry, "event", lambda name, **k: events.append((name, k))
    )
    monkeypatch.setattr(
        daemon_mod.quickchat,
        "expand_active",
        lambda text: "réponse prédéfinie" if text == "message court" else None,
    )
    monkeypatch.setattr(c, "_deliver", lambda *a: None)
    monkeypatch.setattr(c, "_run_command", lambda cmd: seen_commands.append(cmd.action))

    c._finish(take)

    assert calls == [("incremental", "phrase précédente", 53)] + (
        [("full", "phrase précédente")] if full_text is not None else []
    )
    assert bridge.final.emits == ([(expected_text,)] if expected_text else [])
    assert seen_commands == ([command] if command else [])
    assert (
        "decode.incremental",
        {"seq": 1, "used": used, "committed_s": 1.0},
    ) in events


# ── backend-shift toast (#27) ───────────────────────────────────────────────


def test_backend_shift_message_pure():
    assert backend_shift_message("gpu", False) is None  # still on GPU, nothing to say
    assert backend_shift_message("cpu", True) is None  # already announced this session
    assert backend_shift_message("cpu", False) == "Passé sur CPU, un peu plus lent"


def test_backend_shift_message_names_the_battery():
    """On battery the move to CPU is a choice, not a breakdown — say so."""
    assert backend_shift_message("cpu", False, "battery") == (
        "Sur batterie : passé sur CPU pour l'économiser"
    )
    assert backend_shift_message("cpu", True, "battery") is None
    assert backend_shift_message("gpu", False, None) is None


def test_finish_announces_cpu_fallback_once(monkeypatch):
    """The first decode that lands on CPU emits the toast once; later takes stay
    quiet (the fallback is sticky — say it once, not every take)."""

    class _Eng:
        active_backend = "cpu"

        def transcribe(self, audio, context=None):
            return Transcription("salut", language="fr", language_prob=1.0)

    monkeypatch.setattr(daemon_mod, "deliver", lambda *a, **k: None)
    monkeypatch.setattr(daemon_mod.history, "record", lambda *a, **k: None)
    monkeypatch.setattr(daemon_mod.takes, "save_take", lambda *a, **k: None)
    monkeypatch.setattr(daemon_mod, "postprocess", lambda text, **k: text)
    bridge = _Bridge()
    c = _controller(_Eng(), _Recorder(recording=False), bridge)
    c._finish(_take(seq=1))
    c._finish(_take(seq=2))
    # Routed through the persistent-STATE channel (#132), not `command`→show_final
    # (which early-returns while recording and could swallow it for the session).
    toasts = [e[0] for e in bridge.status.emits if "CPU" in e[0]]
    assert toasts == ["Passé sur CPU, un peu plus lent"]
    assert not any("CPU" in e[0] for e in bridge.command.emits)
    assert c._backend_announced is True


def test_finish_no_toast_on_gpu(monkeypatch):
    """A healthy GPU decode never fires the backend toast."""

    class _Eng:
        active_backend = "gpu"

        def transcribe(self, audio, context=None):
            return Transcription("salut", language="fr", language_prob=1.0)

    monkeypatch.setattr(daemon_mod, "deliver", lambda *a, **k: None)
    monkeypatch.setattr(daemon_mod.history, "record", lambda *a, **k: None)
    monkeypatch.setattr(daemon_mod.takes, "save_take", lambda *a, **k: None)
    monkeypatch.setattr(daemon_mod, "postprocess", lambda text, **k: text)
    bridge = _Bridge()
    c = _controller(_Eng(), _Recorder(recording=False), bridge)
    c._finish(_take(seq=1))
    assert not any("CPU" in e[0] for e in bridge.command.emits)
    assert c._backend_announced is False


# ── origin-window delivery routing (#14) ────────────────────────────────────


def _deliver_controller(monkeypatch, *, deliver_to="origin", wayland=False):
    """A controller wired so _deliver's side effects are observable: the
    delivered (text, target) and the focus dance (activate calls)."""
    calls = {"delivered": [], "activated": []}
    monkeypatch.setattr(daemon_mod, "IS_WAYLAND", wayland)
    monkeypatch.setattr(
        daemon_mod.settings,
        "get",
        lambda k: deliver_to if k == "deliver_to" else None,
    )
    monkeypatch.setattr(
        daemon_mod,
        "deliver",
        lambda text, target, **k: calls["delivered"].append((text, target)),
    )
    monkeypatch.setattr(daemon_mod, "current_window_id", lambda: "here-7")
    monkeypatch.setattr(
        daemon_mod,
        "activate_window",
        lambda wid: calls["activated"].append(wid) or True,
    )
    c = _controller(SimpleNamespace(), _Recorder(recording=False), _Bridge())
    return c, calls


def test_deliver_origin_refocuses_when_focus_moved(monkeypatch):
    """Overlap: focus moved off the dictation window → refocus origin, paste,
    hand focus back where the user is now."""
    c, calls = _deliver_controller(monkeypatch, deliver_to="origin")
    c._deliver("salut", DeliveryTarget(wm_class="code", window_id="orig-1"))
    assert calls["activated"] == ["orig-1", "here-7"]  # to origin, then back
    assert calls["delivered"] == [("salut", DeliveryTarget("code", "orig-1"))]


def test_deliver_origin_skips_dance_without_overlap(monkeypatch):
    """No overlap (still focused on the dictation window) → plain paste, no
    focus dance at all."""
    c, calls = _deliver_controller(monkeypatch, deliver_to="origin")
    monkeypatch.setattr(daemon_mod, "current_window_id", lambda: "orig-1")
    c._deliver("salut", DeliveryTarget(wm_class="code", window_id="orig-1"))
    assert calls["activated"] == []  # focus never touched
    assert calls["delivered"] == [("salut", DeliveryTarget("code", "orig-1"))]


def test_deliver_current_mode_never_refocuses(monkeypatch):
    """deliver_to=current keeps the pre-queue behaviour: paste in place."""
    c, calls = _deliver_controller(monkeypatch, deliver_to="current")
    c._deliver("salut", DeliveryTarget(wm_class="code", window_id="orig-1"))
    assert calls["activated"] == []
    assert calls["delivered"] == [("salut", DeliveryTarget("code", "orig-1"))]


def test_deliver_wayland_uses_bubble_hide_not_refocus(monkeypatch):
    """Wayland can't refocus by id: keep the bubble-hide path, no activate."""
    c, calls = _deliver_controller(monkeypatch, deliver_to="origin", wayland=True)
    c._deliver("salut", DeliveryTarget(wm_class="code", window_id="orig-1"))
    assert calls["activated"] == []
    assert calls["delivered"] == [("salut", DeliveryTarget("code", "orig-1"))]


# ── quiet-take rescue second pass (2026-07-15) ───────────────────────────────


class _RescueEngine:
    """First transcribe = the collapsed final; second = the conditioned rescue."""

    def __init__(
        self,
        first="deux mots",
        second="une phrase bien plus riche que la toute première passe",
    ):
        self.first, self.second = first, second
        self.calls = []

    def transcribe(self, audio, context=None):
        self.calls.append(audio)
        text = self.first if len(self.calls) == 1 else self.second
        return Transcription(text, language="fr", language_prob=1.0)


def _rescue_controller(monkeypatch, engine, *, enabled=True, compressed=None):
    settings_map = {"quiet_rescue": enabled}
    monkeypatch.setattr(daemon_mod.settings, "get", lambda k: settings_map.get(k))
    monkeypatch.setattr(daemon_mod, "postprocess", lambda text, **k: text)
    monkeypatch.setattr(
        daemon_mod,
        "compress_speech",
        lambda a: (compressed if compressed is not None else a),
    )
    return _controller(engine, _Recorder(recording=False), _Bridge())


PARTIAL_8W = "un aperçu qui avait bien huit mots entiers"


def test_rescue_fires_and_adopts_richer_redecode(monkeypatch):
    """Final ≪ partial → re-decode the compressed copy, keep the richer text."""
    eng = _RescueEngine()
    marker = np.full(16, 7, dtype=np.int16)  # proves the CONDITIONED copy decoded
    c = _rescue_controller(monkeypatch, eng, compressed=marker)
    take = _take(partial=PARTIAL_8W)
    r1 = eng.transcribe(take.audio)  # the "final" pass
    text, result, adopted = c._rescue_quiet(take, r1.text, r1, None)
    assert text == eng.second  # adopted
    assert result.text == eng.second
    assert adopted is True  # persisted per-row as rescued=1
    assert len(eng.calls) == 2 and eng.calls[1] is marker


def test_rescue_keeps_original_when_redecode_not_richer(monkeypatch):
    eng = _RescueEngine(second="toujours pauvre")
    c = _rescue_controller(monkeypatch, eng)
    take = _take(partial=PARTIAL_8W)
    r1 = eng.transcribe(take.audio)
    text, result, adopted = c._rescue_quiet(take, r1.text, r1, None)
    assert text == eng.first and result is r1  # never made worse
    assert adopted is False  # fired, arbitrated, original won → rescued=0
    assert len(eng.calls) == 2


def test_rescue_silent_when_final_healthy(monkeypatch):
    """A final carrying ≥ the ratio of the partial's words must not re-decode."""
    eng = _RescueEngine(first="cinq mots sur huit déjà là")
    c = _rescue_controller(monkeypatch, eng)
    take = _take(partial=PARTIAL_8W)
    r1 = eng.transcribe(take.audio)
    text, _, adopted = c._rescue_quiet(take, r1.text, r1, None)
    assert text == eng.first
    assert adopted is None  # never armed → rescued stays NULL
    assert len(eng.calls) == 1  # no second decode


def test_rescue_silent_below_min_partial_words(monkeypatch):
    """A 3-word partial is noise for the ratio — the rescue never arms."""
    eng = _RescueEngine()
    c = _rescue_controller(monkeypatch, eng)
    take = _take(partial="trois petits mots")
    r1 = eng.transcribe(take.audio)
    text, _, adopted = c._rescue_quiet(take, r1.text, r1, None)
    assert text == eng.first and adopted is None and len(eng.calls) == 1


def test_rescue_respects_setting_off(monkeypatch):
    eng = _RescueEngine()
    c = _rescue_controller(monkeypatch, eng, enabled=False)
    take = _take(partial=PARTIAL_8W)
    r1 = eng.transcribe(take.audio)
    text, _, adopted = c._rescue_quiet(take, r1.text, r1, None)
    assert text == eng.first and adopted is None and len(eng.calls) == 1


def test_rescue_failure_keeps_original(monkeypatch):
    """A crash inside the rescue must never cost the take (contract)."""

    class _Boom(_RescueEngine):
        def transcribe(self, audio, context=None):
            self.calls.append(audio)
            if len(self.calls) > 1:
                raise RuntimeError("CUDA sneezed")
            return Transcription(self.first, language="fr", language_prob=1.0)

    eng = _Boom()
    c = _rescue_controller(monkeypatch, eng)
    take = _take(partial=PARTIAL_8W)
    r1 = eng.transcribe(take.audio)
    text, result, adopted = c._rescue_quiet(take, r1.text, r1, None)
    assert text == eng.first and result is r1
    assert adopted is None  # an errored rescue claims no arbitration


def test_finish_delivers_rescued_text(monkeypatch):
    """End-to-end through _finish: the rescued text is what gets delivered."""
    eng = _RescueEngine()
    delivered = []
    real_get = daemon_mod.settings.get  # keep real defaults for the other knobs
    monkeypatch.setattr(
        daemon_mod.settings,
        "get",
        lambda k: True if k == "quiet_rescue" else real_get(k),
    )
    monkeypatch.setattr(daemon_mod, "postprocess", lambda text, **k: text)
    monkeypatch.setattr(daemon_mod, "compress_speech", lambda a: a)
    monkeypatch.setattr(daemon_mod.history, "record", lambda *a, **k: None)
    monkeypatch.setattr(daemon_mod.takes, "save_take", lambda *a, **k: None)
    bridge = _Bridge()
    c = _controller(eng, _Recorder(recording=False), bridge)
    monkeypatch.setattr(
        c, "_deliver", lambda text, target, seq=None: delivered.append(text)
    )
    c._pending = 1
    c._finish(_take(partial=PARTIAL_8W, seq=3))
    assert delivered == [eng.second]  # the rescue's text landed
    assert bridge.final.emits == [(eng.second,)]
