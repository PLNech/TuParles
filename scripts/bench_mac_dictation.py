"""Time one warm Mac backend on synthetic dictations. Run each in a fresh process.

    poetry run python scripts/bench_mac_dictation.py current

Uses cached weights and the generated code-switch WAVs. Reads local settings
and glossary for production parity. Prints aggregates only, with no recording,
delivery, prompt dump, history access or writes to previous benchmark results.
"""

import argparse
import os
import time
from unittest.mock import patch

import numpy as np
from bench_mac_engines import RUNNERS, build_clips

from tuparles import engine
from tuparles.eval import score_case, wer
from tuparles.pipeline import postprocess


def long_cases(clips):
    """Same corpus order for every backend. Labels refer to the TTS voice."""
    en = [c for c in clips if c["voice"] == "piper-en"]
    fr = [c for c in clips if c["voice"] == "piper-fr"]
    if min(len(en), len(fr)) < 20:
        raise ValueError("Generate the Piper English and French code-switch WAVs first")
    for label, group in (
        ("en", en[:20]),
        ("fr", fr[:20]),
        ("fr-en", fr[:10] + en[:10]),
    ):
        audio = np.concatenate([c["audio"] for c in group])
        yield label, audio, " ".join(c["case"]["text"] for c in group)


def measure(decode, clips):
    decode(clips[0]["audio"])  # warm-up
    timings, scores = [], []
    for clip in clips:
        start = time.perf_counter()
        raw = decode(clip["audio"])
        timings.append(time.perf_counter() - start)
        scores.append(score_case(clip["case"], postprocess(raw)))
    p50, p95 = np.percentile(timings, [50, 95])
    print(
        f"slots={sum(s.passed for s in scores)}/{len(scores)} "
        f"macro_wer={np.mean([s.wer for s in scores]):.3f} "
        f"decode_p50={p50:.3f}s decode_p95={p95:.3f}s",
        flush=True,
    )
    for label, audio, reference in long_cases(clips):
        start = time.perf_counter()
        raw = decode(audio)
        elapsed = time.perf_counter() - start
        print(
            f"{label} audio={audio.size / 16_000:.1f}s decode={elapsed:.3f}s "
            f"wer={wer(reference, postprocess(raw)):.3f}",
            flush=True,
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "backend", choices=["current", "bare", "parakeet-v3", "qwen3-1.7b"]
    )
    backend = parser.parse_args().backend
    os.environ["HF_HUB_OFFLINE"] = "1"
    clips = [c for c in build_clips() if not c["concat"]]
    if backend in ("current", "bare"):
        model = engine.MlxEngine()

        def decode(audio):
            return model.transcribe(audio).text

        if backend == "bare":
            with patch.object(engine, "_vocab_prompt", return_value=None):
                measure(decode, clips)
        else:
            measure(decode, clips)
    else:
        runner, _ = RUNNERS[backend](clips)
        measure(runner, clips)


if __name__ == "__main__":
    main()
