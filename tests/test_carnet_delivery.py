"""Daemon integration: a take started while Le Carnet is focused lands in its
buffer through commit_from_worker and never touches OS delivery; a take
started elsewhere still pastes normally."""

import threading
import time

import numpy as np
import pytest

pytest.importorskip("PySide6")

from tuparles import daemon as daemon_mod
from tuparles.daemon import Controller
from tuparles.delivery import DeliveryTarget
from tuparles.engine import Transcription

_REAL_SETTINGS_GET = daemon_mod.settings.get


def _wait_for(predicate, message="timed out waiting for the take to flow"):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    pytest.fail(message)


class _Sig:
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
    def __init__(self, recording=False):
        self._recording = recording
        self._audio = np.zeros(16_000, dtype=np.int16)
        self.start_calls = 0
        self.stop_calls = 0

    @property
    def recording(self):
        return self._recording

    def start(self):
        self.start_calls += 1
        self._recording = True

    def stop(self):
        self.stop_calls += 1
        self._recording = False
        return self._audio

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


class _Carnet:
    """Duck-typed stand-in for tuparles.carnet.Carnet."""

    def __init__(self, active=True):
        self.active = active
        self.begun = 0
        self.commits = []
        self.anchor = object()  # opaque sentinel; the preset must carry it

    def is_active_target(self):
        return self.active

    def begin_take(self):
        self.begun += 1
        return self.anchor

    def commit_from_worker(self, text, anchor):
        self.commits.append((text, anchor))


class _Engine:
    def transcribe(self, audio, context=None):
        return Transcription("bonjour le carnet", language="fr", language_prob=1.0)


_TEST_SETTINGS = {
    "queue_depth_cap": 5,
    "incremental_mlx": False,
    "trim_silence": False,
    "quiet_rescue": False,
    "context_carryover": False,
    "backend_toast": False,
    "deliver_to": "current",
    "mic_watch": False,
}


def _settings_get(key):
    if key in _TEST_SETTINGS:
        return _TEST_SETTINGS[key]
    return _REAL_SETTINGS_GET(key)


def _wire(monkeypatch, carnet=None, *, deliver=None, capture=None):
    monkeypatch.setattr(daemon_mod.settings, "get", _settings_get)
    monkeypatch.setattr(daemon_mod, "postprocess", lambda text, **k: text)
    monkeypatch.setattr(daemon_mod.history, "record", lambda *a, **k: None)
    monkeypatch.setattr(daemon_mod.takes, "save_take", lambda *a, **k: None)
    monkeypatch.setattr(daemon_mod.takes, "save_miss", lambda audio: None)
    monkeypatch.setattr(daemon_mod.telemetry, "event", lambda *a, **k: None)
    monkeypatch.setattr(daemon_mod.cue, "play_start", lambda: None)
    if deliver is not None:
        monkeypatch.setattr(daemon_mod, "deliver", deliver)
    if capture is not None:
        monkeypatch.setattr(daemon_mod, "capture_target", capture)
    recorder = _Recorder()
    bridge = _Bridge()
    controller = Controller(_Engine(), recorder, _Bubble(), bridge, carnet=carnet)
    return controller, recorder, bridge


def _run_one_take(controller, bridge):
    """Press once (start), wait for the mic arm, press again (stop), wait for
    the queued take, and return it without starting the decode worker."""
    controller._entry_source = "hotkey"
    controller.toggle()
    _wait_for(lambda: not controller._stopping)
    controller.toggle()
    _wait_for(lambda: bridge.queued.emitted.is_set())
    _wait_for(lambda: not controller._stopping)
    return controller._decode_q.get_nowait()


def test_take_in_carnet_lands_via_commit_and_never_pastes(monkeypatch):
    def forbid_deliver(*args, **kwargs):
        raise AssertionError("Le Carnet delivery must not touch OS delivery")

    def forbid_capture():
        raise AssertionError("the carnet preset must not be overwritten by focus")

    carnet = _Carnet(active=True)
    controller, recorder, bridge = _wire(
        monkeypatch, carnet, deliver=forbid_deliver, capture=forbid_capture
    )
    controller.toggle()  # start while the Carnet is focused
    _wait_for(lambda: not controller._stopping)
    assert carnet.begun == 1
    assert recorder.start_calls == 1
    # Focus may move away while the take decodes: the destination was fixed at
    # take-start, so the stop still carries the Carnet sink + anchor.
    carnet.active = False
    controller.toggle()  # stop
    _wait_for(lambda: bridge.queued.emitted.is_set())
    _wait_for(lambda: not controller._stopping)
    take = controller._decode_q.get_nowait()
    assert take.target.sink == "carnet"
    assert take.target.wm_class == "carnet"
    assert take.target.anchor is carnet.anchor

    controller._finish(take)
    assert carnet.commits == [("bonjour le carnet", carnet.anchor)]
    assert bridge.final.emits == [("bonjour le carnet",)]
    assert controller._pending == 0


def test_take_started_elsewhere_uses_capture_target_and_normal_delivery(monkeypatch):
    delivered = []

    def fake_deliver(text, target, **kwargs):
        delivered.append((text, target))

    captured = []

    def fake_capture():
        target = DeliveryTarget(wm_class="code", window_id="orig-1")
        captured.append(target)
        return target

    carnet = _Carnet(active=False)
    controller, _recorder, bridge = _wire(
        monkeypatch, carnet, deliver=fake_deliver, capture=fake_capture
    )
    take = _run_one_take(controller, bridge)
    assert len(captured) == 1
    assert take.target.sink == ""
    assert take.target.wm_class == "code"
    assert carnet.begun == 0
    controller._finish(take)
    assert carnet.commits == []
    assert delivered == [("bonjour le carnet", DeliveryTarget("code", "orig-1"))]


def test_carnet_sink_without_carnet_falls_through_to_delivery(monkeypatch):
    """A carnet-sink take must never vanish if the Carnet is gone."""
    delivered = []
    monkeypatch.setattr(
        daemon_mod,
        "deliver",
        lambda text, target, **k: delivered.append((text, target)),
    )
    monkeypatch.setattr(daemon_mod.settings, "get", _settings_get)
    controller, _recorder, _bridge = _wire(monkeypatch, carnet=None)
    target = DeliveryTarget(wm_class="carnet", sink="carnet", anchor=object())
    controller._deliver("secours", target)
    assert delivered == [("secours", target)]
