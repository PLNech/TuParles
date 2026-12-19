"""GpuProcessEngine: the CUDA engine behind a pipe, so releasing it is an exit.

Same surface as `engine.GpuEngine` (transcribe / transcribe_partial /
reset_partial_language / partial_language), so `ResilientEngine` treats it as
just another GPU engine; `close()` ends the child, and with it the CUDA
context, the VRAM and the /dev/nvidia fds — which is what lets the dGPU reach
D3 between dictations (see gpu_worker.py for the measurement behind this).

Calls are serialised by a lock: one decode on the card at a time was already
the daemon's contract, and a shared pipe needs it anyway. A child that dies
mid-call raises, which `ResilientEngine` already treats as "CUDA context gone":
rebuild once, then the CPU rung.
"""

import os
import subprocess
import sys
import threading

import numpy as np

from tuparles import gpu_worker
from tuparles.config import PARTIAL_WINDOW_S
from tuparles.transcription import Transcription


class GpuProcessEngine:
    supports_partials = True
    active_backend = "gpu"
    partial_window_s = PARTIAL_WINDOW_S

    def __init__(self, engine_spec: str | None = None, env: dict | None = None) -> None:
        child_env = dict(os.environ)
        # A bundle/boot script extends sys.path by hand; the child must see it.
        child_env["PYTHONPATH"] = os.pathsep.join(p for p in sys.path if p)
        if engine_spec:
            child_env[gpu_worker.ENGINE_ENV] = engine_spec
        child_env.update(env or {})
        self._lock = threading.Lock()
        self._partial_language: str | None = None
        self._proc = subprocess.Popen(
            [sys.executable, "-m", "tuparles.gpu_worker"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            env=child_env,
            bufsize=0,
        )
        hello = gpu_worker.recv(self._proc.stdout)
        if not hello or hello[0] != "ready":
            self.close()
            detail = hello[1] if hello and len(hello) > 1 else "worker exited"
            raise RuntimeError(f"GPU worker failed to start: {detail}")

    @property
    def partial_language(self) -> str | None:
        return self._partial_language

    def _call(self, op: str, *args):
        with self._lock:
            if self._proc.poll() is not None:
                raise RuntimeError("GPU worker is not running")
            try:
                gpu_worker.send(self._proc.stdin, (op, args))
                reply = gpu_worker.recv(self._proc.stdout)
            except (BrokenPipeError, OSError) as exc:
                raise RuntimeError(f"GPU worker pipe broke: {exc}") from exc
            if reply is None:
                raise RuntimeError("GPU worker died mid-call")
            if reply[0] == "err":
                raise RuntimeError(reply[1])
            self._partial_language = reply[2]
            return reply[1]

    def transcribe(
        self, audio: np.ndarray, context: str | None = None
    ) -> Transcription:
        return self._call("transcribe", audio, context)

    def transcribe_partial(self, audio: np.ndarray) -> str:
        return self._call("transcribe_partial", audio)

    def reset_partial_language(self) -> None:
        self._call("reset_partial_language")
        self._partial_language = None

    def close(self) -> None:
        """End the child and wait for it — the card is free once this returns."""
        proc = self._proc
        try:
            if proc.poll() is None and proc.stdin:
                try:
                    gpu_worker.send(proc.stdin, ("quit", ()))
                except (BrokenPipeError, OSError):
                    pass
            for stream in (proc.stdin, proc.stdout):
                if stream:
                    stream.close()
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
