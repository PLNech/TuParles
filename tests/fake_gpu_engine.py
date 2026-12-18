"""A stand-in CUDA engine for the child-process tests: imported by name inside
the real `gpu_worker` child via TUPARLES_GPU_WORKER_ENGINE, so the pipe, the
framing and the process lifecycle are exercised for real — only the model is fake."""

import os

from tuparles.transcription import Transcription, Word


class FakeEngine:
    def __init__(self) -> None:
        if os.environ.get("FAKE_GPU_FAIL_INIT"):
            raise RuntimeError("no CUDA-capable device is detected")
        self.partial_language = None
        self.calls = 0

    def transcribe(self, audio, context=None):
        self.calls += 1
        return Transcription(
            f"gpu:{len(audio)}:{context}",
            language="fr",
            words=[Word("bonjour", 0.9, 0.0, 0.5)],
        )

    def transcribe_partial(self, audio):
        self.partial_language = "en"
        return "partial"

    def reset_partial_language(self) -> None:
        self.partial_language = None
