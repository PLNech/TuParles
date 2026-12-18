#!/usr/bin/env python3
"""Engine A/B on Apple Silicon: large-v3-turbo vs Qwen3-ASR-1.7B vs parakeet-v3.

The Mac-side companion to the CUDA engine decision (#decide): does either
challenger earn the Mac default away from mlx-community/whisper-large-v3-turbo?
Each engine decodes the FULL code-switch corpus (36 cases x 4 voices) through
the user-facing path — prepare_pcm conditioning, decode, postprocess(),
score_case() — so the numbers are the product's numbers, not a model card's.

Engines (all local, all MLX/Metal):
  turbo-prompt   mlx-community/whisper-large-v3-turbo + production initial_prompt
  turbo-noprompt the same weights, initial_prompt=None (the challengers take
                 no prompt, so this isolates what the glossary bias buys)
  qwen3-1.7b     mlx-community/Qwen3-ASR-1.7B-8bit via mlx-audio
  parakeet-v3    mlx-community/parakeet-tdt-0.6b-v3 via parakeet-mlx

Latency buckets: the corpus has no long-form audio (max ~7 s), so real clips
are grouped by ACTUAL duration (2s / 5s / 7s bins) and each voice contributes
one synthetic-concat ~10 s and ~30 s clip (corpus wavs joined, reference =
joined references, scored but flagged "concat") so the 10/30 s latency rows
exist at all.

One engine per process (subprocess per --engine) so peak RSS is per-engine;
each process reports its own ru_maxrss and Metal peak. Warmup decode excluded
from timings.

    poetry run python scripts/bench_mac_engines.py            # all engines
    poetry run python scripts/bench_mac_engines.py --engine parakeet-v3

Writes docs/research/data/2026-11-13-mac-engine-ab/<engine>.json and the merged
docs/research/data/2026-11-13-mac-engine-ab.json.
"""

import argparse
import json
import math
import resource
import subprocess
import sys
import time
import wave
from collections import defaultdict
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
CORPUS = REPO / "tests" / "data" / "codeswitch" / "corpus.json"
WAV_DIR = REPO / "tests" / "data" / "codeswitch" / "wav"
DATA_DIR = REPO / "docs" / "research" / "data"
ENGINE_DIR = DATA_DIR / "2026-11-13-mac-engine-ab"
MERGED = DATA_DIR / "2026-11-13-mac-engine-ab.json"

MODEL_IDS = {
    "turbo-prompt": "mlx-community/whisper-large-v3-turbo",
    "turbo-noprompt": "mlx-community/whisper-large-v3-turbo",
    "qwen3-1.7b": "mlx-community/Qwen3-ASR-1.7B-8bit",
    "parakeet-v3": "mlx-community/parakeet-tdt-0.6b-v3",
}

# Latency buckets. 2s/5s/7s bins over ACTUAL corpus durations (1.7–7.0 s);
# 10s/30s rows are the synthetic concats described in the docstring.
BUCKET_EDGES = [(2.5, "2s"), (4.5, "5s"), (math.inf, "7s")]
CONCAT_TARGETS = [(9.5, "10s"), (29.5, "30s")]

# 2026-11-13: the first full bench ran on BATTERY (pmset: "Battery Power,
# 34% discharging", read right after the runs). macOS throttles GPU/CPU on
# battery, so the latency columns of that first run are PROVISIONAL —
# comparable between engines (same conditions) but not with AC-power
# numbers. WER/pass are power-state-independent and stand. Re-run on AC
# before quoting latencies anywhere official.
POWER_STATE_NOTE = (
    "first full run 2026-11-13 measured on battery power (pmset: Battery, "
    "34% discharging): latency provisional pending AC re-measure; "
    "quality (WER/pass) power-state-independent"
)


def load_wav(path: Path) -> np.ndarray:
    with wave.open(str(path)) as wav:
        pcm = np.frombuffer(wav.readframes(wav.getnframes()), dtype=np.int16)
    return pcm.astype(np.float32) / 32768.0


def bucket_of(seconds: float, is_concat: bool) -> str:
    if is_concat:
        return "10s" if seconds < 20 else "30s"
    for edge, name in BUCKET_EDGES:
        if seconds <= edge:
            return name
    return "7s"


def percentile(sorted_values: list[float], q: float) -> float:
    """Nearest-rank percentile on a pre-sorted list."""
    if not sorted_values:
        return float("nan")
    idx = max(0, math.ceil(q * len(sorted_values)) - 1)
    return sorted_values[idx]


def build_clips() -> list[dict]:
    """Corpus clips + per-voice ~10 s and ~30 s concats, in decode order."""
    corpus = json.loads(CORPUS.read_text())
    cases = {c["id"]: c for c in corpus["cases"]}
    manifest = json.loads((WAV_DIR / "manifest.json").read_text())["files"]

    clips: list[dict] = []
    audio_cache: dict[str, np.ndarray] = {}
    for entry in manifest:
        ref_case = cases[entry["case_id"]]
        audio = load_wav(WAV_DIR / entry["file"])
        audio_cache[entry["file"]] = audio
        seconds = audio.size / 16_000
        clips.append(
            {
                "id": entry["file"].removesuffix(".wav"),
                "case": ref_case,
                "voice": entry["voice"],
                "audio": audio,
                "seconds": seconds,
                "concat": False,
            }
        )

    # Concats: walk each voice's clips in corpus order, glue until the target
    # duration, reference = the joined references (score_case still applies).
    by_voice: dict[str, list[dict]] = defaultdict(list)
    for clip in clips:
        by_voice[clip["voice"]].append(clip)
    for voice, voice_clips in sorted(by_voice.items()):
        start = 0
        for target, label in CONCAT_TARGETS:
            chunk = voice_clips[start:]
            acc: list[dict] = []
            total = 0.0
            for clip in chunk:
                acc.append(clip)
                total += clip["seconds"]
                if total >= target:
                    break
            if total < target:
                continue  # voice too short for this bucket; say so in the JSON
            start += len(acc)
            audio = np.concatenate([c["audio"] for c in acc])
            clips.append(
                {
                    "id": f"concat-{label}-{voice}",
                    "case": {
                        "id": f"concat-{label}-{voice}",
                        "text": " ".join(c["case"]["text"] for c in acc),
                    },
                    "voice": voice,
                    "audio": audio,
                    "seconds": audio.size / 16_000,
                    "concat": True,
                }
            )
    return clips


def run_turbo(clips: list[dict], use_prompt: bool) -> tuple[list[dict], dict]:
    """The incumbent, via the production mlx_whisper decode parameters.

    engine.py's MlxEngine._decode: fp16, temperature 0, no conditioning across
    segments, word_timestamps on (the doubt UI needs words — challengers don't
    pay this, noted in the build note). Language left to auto-detect (the
    0-languages-selected mode); the production path detects once up front,
    mlx-whisper detects per segment — close, and it's what bench_mlx.py does.
    """
    import mlx_whisper

    from tuparles.preprocess import prepare_pcm

    prompt = None
    if use_prompt:
        from tuparles.seed_prompt import initial_prompt

        prompt = initial_prompt()

    def decode(audio: np.ndarray) -> str:
        result = mlx_whisper.transcribe(
            prepare_pcm(audio),
            path_or_hf_repo=MODEL_IDS["turbo-prompt"],
            verbose=None,
            fp16=True,
            temperature=0.0,
            condition_on_previous_text=False,
            word_timestamps=True,
            initial_prompt=prompt,
            language=None,
        )
        return (result.get("text") or "").strip()

    return decode, {"initial_prompt": prompt}


def run_qwen(clips: list[dict]) -> tuple:
    import mlx_audio  # noqa: F401  (registers the qwen3_asr model family)
    from mlx_audio.stt.utils import load_model

    from tuparles.preprocess import prepare_pcm

    model = load_model(MODEL_IDS["qwen3-1.7b"])

    def decode(audio: np.ndarray) -> str:
        out = model.generate(prepare_pcm(audio), temperature=0.0, language=None)
        return (getattr(out, "text", "") or "").strip()

    return decode, {"initial_prompt": None}


def run_parakeet(clips: list[dict]) -> tuple:
    """parakeet-mlx's transcribe() takes a file path only; the in-memory
    equivalent (load → get_logmel → generate) is exactly its non-chunked path,
    so the timed decode runs the same conditioned samples as the other engines
    with no file I/O in the loop."""
    import mlx.core as mx
    from parakeet_mlx import from_pretrained
    from parakeet_mlx.audio import get_logmel

    from tuparles.preprocess import prepare_pcm

    model = from_pretrained(MODEL_IDS["parakeet-v3"])

    def decode(audio: np.ndarray) -> str:
        mel = get_logmel(mx.array(prepare_pcm(audio)), model.preprocessor_config)
        result = model.generate(mel)[0]
        return (result.text or "").strip()

    return decode, {"initial_prompt": None}


RUNNERS = {
    "turbo-prompt": lambda clips: run_turbo(clips, use_prompt=True),
    "turbo-noprompt": lambda clips: run_turbo(clips, use_prompt=False),
    "qwen3-1.7b": run_qwen,
    "parakeet-v3": run_parakeet,
}


def summarize(rows: list[dict]) -> dict:
    real = [r for r in rows if not r["concat"]]
    buckets: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        buckets[row["bucket"]].append(row)
    bucket_stats = {}
    for name in ("2s", "5s", "7s", "10s", "30s"):
        group = buckets.get(name, [])
        if not group:
            continue
        lats = sorted(r["decode_s"] for r in group)
        rtfs = sorted(r["rtf"] for r in group if r["rtf"] is not None)
        bucket_stats[name] = {
            "n": len(group),
            "latency_median_s": round(percentile(lats, 0.5), 3),
            "latency_p95_s": round(percentile(lats, 0.95), 3),
            "rtf_median": round(percentile(rtfs, 0.5), 3) if rtfs else None,
        }
    all_lats = sorted(r["decode_s"] for r in rows)
    all_rtfs = sorted(r["rtf"] for r in rows if r["rtf"] is not None)
    return {
        "n": len(rows),
        "n_real": len(real),
        "passes": sum(1 for r in real if r["passed"]),
        "macro_wer": round(sum(r["wer"] for r in real) / len(real), 4)
        if real
        else None,
        "latency_median_s": round(percentile(all_lats, 0.5), 3),
        "latency_p95_s": round(percentile(all_lats, 0.95), 3),
        "rtf_median": round(percentile(all_rtfs, 0.5), 3) if all_rtfs else None,
        "buckets": bucket_stats,
    }


def run_engine(engine_id: str) -> dict:
    clips = build_clips()
    decode, extra = RUNNERS[engine_id](clips)

    # Warmup on the shortest clip: pays model load, graph compile, Metal
    # buffer pools. The timed rows below are the warm steady-state.
    warm = min(clips, key=lambda c: c["seconds"])
    decode(warm["audio"])

    rows = []
    for clip in clips:
        t0 = time.perf_counter()
        try:
            raw = decode(clip["audio"])
            error = None
        except Exception as exc:
            raw, error = "", f"{type(exc).__name__}: {exc}"[:200]
        elapsed = time.perf_counter() - t0

        from tuparles.eval import score_case
        from tuparles.pipeline import postprocess

        result = score_case(clip["case"], postprocess(raw)) if not error else None
        rows.append(
            {
                "id": clip["id"],
                "voice": clip["voice"],
                "bucket": bucket_of(clip["seconds"], clip["concat"]),
                "concat": clip["concat"],
                "seconds": round(clip["seconds"], 2),
                "decode_s": round(elapsed, 3),
                "rtf": round(elapsed / clip["seconds"], 3),
                "raw_decode": raw,
                "hypothesis": result.hypothesis if result else None,
                "wer": round(result.wer, 4) if result else None,
                "passed": result.passed if result else None,
                "missing": result.missing if result else None,
                "leaked": result.leaked if result else None,
                "error": error,
            }
        )
        status = "ERR" if error else ("PASS" if result.passed else "fail")
        print(
            f"  {status} {clip['id'][:44]:44} {clip['seconds']:5.1f}s "
            f"{elapsed:6.2f}s wer={result.wer if result else '-'}",
            flush=True,
        )

    peak_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    peak_rss_mb = (
        peak_rss / (1024 * 1024) if sys.platform == "darwin" else peak_rss / 1024
    )
    memory = {"peak_rss_mb": round(peak_rss_mb, 1)}
    try:
        import mlx.core as mx

        memory["metal_peak_mb"] = round(mx.get_peak_memory() / 2**20, 1)
        memory["metal_cache_mb"] = round(mx.get_cache_memory() / 2**20, 1)
        memory["metal_active_mb"] = round(mx.get_active_memory() / 2**20, 1)
    except Exception:
        pass

    summary = summarize(rows)
    return {
        "engine": engine_id,
        "model": MODEL_IDS[engine_id],
        **extra,
        "summary": summary,
        "memory": memory,
        "rows": rows,
    }


def main() -> int:
    ENGINE_DIR.mkdir(parents=True, exist_ok=True)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--engine", choices=sorted(RUNNERS), help="one engine; default = all"
    )
    parser.add_argument(
        "--merge",
        action="store_true",
        help="rebuild the merged JSON from existing per-engine runs, no decode",
    )
    args = parser.parse_args()

    if args.merge:
        results = {
            eid: json.loads((ENGINE_DIR / f"{eid}.json").read_text())
            for eid in sorted(RUNNERS)
        }
        write_merged(results)
        return 0

    engines = [args.engine] if args.engine else sorted(RUNNERS)
    results: dict[str, dict] = {}
    for engine_id in engines:
        print(f"\n=== {engine_id} ({MODEL_IDS[engine_id]}) ===", flush=True)
        if args.engine:
            # Single-engine mode runs in THIS process (the caller wanted one
            # engine); all-engine mode below uses one subprocess per engine so
            # peak RSS stays per-engine.
            results[engine_id] = run_engine(engine_id)
        else:
            proc = subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), "--engine", engine_id],
                capture_output=True,
                text=True,
            )
            if proc.returncode != 0:
                print(proc.stdout[-2000:], proc.stderr[-2000:], sep="\n", flush=True)
                print(f"engine {engine_id} FAILED", flush=True)
                results[engine_id] = {"engine": engine_id, "failed": True}
                continue
            out_path = ENGINE_DIR / f"{engine_id}.json"
            results[engine_id] = json.loads(out_path.read_text())

        if args.engine:
            out_path = ENGINE_DIR / f"{args.engine}.json"
            out_path.write_text(json.dumps(results[args.engine], indent=2) + "\n")
            print(f"wrote {out_path}", flush=True)
            return 0

    write_merged(results)
    return 0


def write_merged(results: dict[str, dict]) -> None:
    merged = {
        "date": "2026-11-13",
        "power_state_note": POWER_STATE_NOTE,
        "engines": results,
    }
    MERGED.write_text(json.dumps(merged, indent=2) + "\n")

    print("\n=== SUMMARY ===", flush=True)
    header = (
        f"{'engine':16} {'pass':>8} {'WER':>6} {'med lat':>8} {'p95 lat':>8} "
        f"{'rtf':>5} {'rss MB':>7} {'metal MB':>8}"
    )
    print(header, flush=True)
    for engine_id, data in results.items():
        if data.get("failed"):
            print(f"{engine_id:16} FAILED", flush=True)
            continue
        s, mem = data["summary"], data["memory"]
        print(
            f"{engine_id:16} {s['passes']:>3}/{s['n_real']:<4} "
            f"{s['macro_wer']:>6.3f} {s['latency_median_s']:>7.2f}s "
            f"{s['latency_p95_s']:>7.2f}s {s['rtf_median']:>5.2f} "
            f"{mem.get('peak_rss_mb', 0):>7.0f} {mem.get('metal_peak_mb', 0):>8.0f}",
            flush=True,
        )
    print(f"\nwrote {MERGED}", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
