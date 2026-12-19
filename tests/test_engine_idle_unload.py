"""GPU idle unload: drop the CUDA engine after N quiet seconds so a hybrid
laptop's dGPU can power down, reload it while the user speaks. Timers are never
awaited — `_idle_check()` is driven by hand against a backdated clock."""

import numpy as np
import pytest

from tuparles import settings
from tuparles.engine import ResilientEngine, Transcription

AUDIO = np.zeros(16_000, dtype=np.int16)


class FakeGpu:
    supports_partials = True

    def transcribe(self, audio, context=None):
        return Transcription("gpu", language="fr")

    def transcribe_partial(self, audio):
        return "p"


class FakeCpu:
    supports_partials = False

    def transcribe(self, audio, context=None):
        return Transcription("cpu")


@pytest.fixture
def idle_setting():
    settings.put("gpu_idle_unload_s", 60)
    yield
    settings.put("gpu_idle_unload_s", 60)


def _engine(built=None, factory=None):
    def make():
        g = FakeGpu()
        if built is not None:
            built.append(g)
        return g

    eng = ResilientEngine(gpu_factory=factory or make, cpu_factory=FakeCpu)
    return eng


def _age(eng, seconds):
    eng._last_gpu_use -= seconds


def test_idle_gpu_is_released_then_rebuilt_for_the_next_final(idle_setting):
    built: list = []
    eng = _engine(built)
    try:
        assert eng._gpu is not None
        _age(eng, 61)
        eng._idle_check()
        assert eng._gpu is None and eng._idle_released
        assert eng.supports_partials is True  # previews stay on: warm is coming
        assert eng.transcribe_partial(AUDIO) == ""  # …and are quiet until ready
        out = eng.transcribe(AUDIO)  # the final WAITS for the card, not CPU
        assert out.text == "gpu"
        assert len(built) == 2 and not eng._idle_released
        assert eng.active_backend == "gpu"
    finally:
        eng._arm_idle()
        if eng._idle_timer:
            eng._idle_timer.cancel()


def test_not_yet_idle_keeps_the_card(idle_setting):
    eng = _engine()
    _age(eng, 30)
    eng._idle_check()
    assert eng._gpu is not None and not eng._idle_released
    eng._idle_timer.cancel()


def test_never_unloads_mid_decode(idle_setting):
    eng = _engine()
    eng._enter_gpu()
    _age(eng, 600)
    eng._idle_check()
    assert eng._gpu is not None  # a decode is in flight
    eng._idle_timer.cancel()


def test_zero_disables_unload(idle_setting):
    settings.put("gpu_idle_unload_s", 0)
    eng = _engine()
    _age(eng, 10_000)
    eng._idle_check()
    assert eng._gpu is not None and eng._idle_timer is None


def test_warm_reloads_in_the_background(idle_setting):
    eng = _engine()
    _age(eng, 61)
    eng._idle_check()
    eng._ensure_gpu()  # what warm()'s thread runs
    assert eng._gpu is not None and not eng._idle_released
    eng.warm()  # nothing released: a no-op, never a double build
    eng._idle_timer.cancel()


def test_failed_reload_means_the_card_is_gone(idle_setting):
    calls = []

    def factory():
        calls.append(1)
        if len(calls) > 1:
            raise RuntimeError("no CUDA-capable device")
        return FakeGpu()

    eng = _engine(factory=factory)
    _age(eng, 61)
    eng._idle_check()
    out = eng.transcribe(AUDIO)
    assert out.text == "cpu"  # a take never silently dies
    assert eng.active_backend == "cpu" and eng.cpu_reason == "failure"
