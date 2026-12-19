"""The CUDA engine in a child process: pipe protocol, lifecycle, and the idle
release that makes the card sleepable. Real child process, fake model."""

import io
import os
import sys
from pathlib import Path

import numpy as np
import pytest

from tuparles import gpu_worker, settings
from tuparles.engine import ResilientEngine, _default_gpu_factory
from tuparles.gpu_proc import GpuProcessEngine

TESTS = str(Path(__file__).parent)
AUDIO = np.zeros(1600, dtype=np.int16)
SPEC = "fake_gpu_engine:FakeEngine"


def _env(**extra) -> dict:
    return {
        "PYTHONPATH": os.pathsep.join([TESTS, *[p for p in sys.path if p]]),
        **extra,
    }


@pytest.fixture
def engine():
    eng = GpuProcessEngine(engine_spec=SPEC, env=_env())
    yield eng
    eng.close()


def test_frames_roundtrip_and_truncation_is_eof() -> None:
    buf = io.BytesIO()
    gpu_worker.send(buf, ("ok", {"a": [1, 2]}, None))
    buf.seek(0)
    assert gpu_worker.recv(buf) == ("ok", {"a": [1, 2]}, None)
    assert gpu_worker.recv(buf) is None  # clean EOF
    short = io.BytesIO(buf.getvalue()[:-3])
    assert gpu_worker.recv(short) is None  # a cut frame is EOF, not garbage


def test_transcribe_and_partials_cross_the_pipe(engine) -> None:
    out = engine.transcribe(AUDIO, "ctx")
    assert out.text == "gpu:1600:ctx" and out.language == "fr"
    assert out.words and out.words[0].text == "bonjour"
    assert engine.transcribe_partial(AUDIO) == "partial"
    assert engine.partial_language == "en"  # rides back with every reply
    engine.reset_partial_language()
    assert engine.partial_language is None


def test_close_ends_the_child_and_later_calls_fail(engine) -> None:
    proc = engine._proc
    assert proc.poll() is None
    engine.close()
    assert proc.poll() is not None  # the context, VRAM and fds went with it
    with pytest.raises(RuntimeError):
        engine.transcribe(AUDIO)


def test_a_failing_engine_surfaces_as_a_start_error() -> None:
    with pytest.raises(RuntimeError, match="no CUDA-capable device"):
        GpuProcessEngine(engine_spec=SPEC, env=_env(FAKE_GPU_FAIL_INIT="1"))


def test_a_killed_child_raises_so_resilience_can_rebuild(engine) -> None:
    engine._proc.kill()
    engine._proc.wait()
    with pytest.raises(RuntimeError):
        engine.transcribe(AUDIO)


def test_idle_release_closes_the_child_and_the_next_decode_respawns() -> None:
    settings.put("gpu_idle_unload_s", 60)
    spawned: list[GpuProcessEngine] = []

    def factory():
        e = GpuProcessEngine(engine_spec=SPEC, env=_env())
        spawned.append(e)
        return e

    class Cpu:
        supports_partials = False

        def transcribe(self, audio, context=None):
            raise AssertionError("must not fall to CPU")

    eng = ResilientEngine(gpu_factory=factory, cpu_factory=Cpu)
    try:
        first = spawned[0]._proc
        eng._last_gpu_use -= 61
        eng._idle_check()
        assert first.poll() is not None and eng._gpu is None  # process gone
        assert eng.transcribe(AUDIO).text.startswith("gpu:")  # respawned lazily
        assert len(spawned) == 2 and spawned[1]._proc.poll() is None
    finally:
        if eng._idle_timer:
            eng._idle_timer.cancel()
        for e in spawned:
            e.close()


def test_default_factory_is_a_process_only_when_idle_unload_is_on(monkeypatch) -> None:
    made = []
    monkeypatch.setattr("tuparles.engine.GpuEngine", lambda: made.append("inproc") or 1)
    monkeypatch.setattr(
        "tuparles.gpu_proc.GpuProcessEngine", lambda: made.append("process") or 2
    )
    settings.put("gpu_idle_unload_s", 60)
    _default_gpu_factory()
    settings.put("gpu_idle_unload_s", 0)
    _default_gpu_factory()
    assert made == ["process", "inproc"]
