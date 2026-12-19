#!/usr/bin/env python3
"""Offline, paired Mac MLX A/B for incremental finalization.

Run with locally installed Piper, ffmpeg, both bundled voices and cached MLX
weights. No network, microphone, clipboard, or paste is used. JSON deliberately
contains metrics and case identifiers only, never prompts or transcripts.

    poetry run python scripts/bench_incremental.py --json-out /tmp/incremental.json
    python scripts/bench_incremental.py --self-test  # portable CI check
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

REPO = Path(__file__).resolve().parents[1]
for _root in ("tuparles-core", "tuparles-desktop"):
    sys.path.insert(0, str(REPO / "packages" / _root / "src"))
RATE = 16_000
VOICES = REPO / "tests/data/codeswitch/voices"
HISTORICAL_WER_REPORT = REPO / "docs/research/data/2026-12-18-incremental-mlx.json"


@dataclass
class Clip:
    id: str
    group: str
    audio: np.ndarray
    case: dict[str, Any]


def to_pcm(audio: np.ndarray) -> np.ndarray:
    """Convert build_clips' unit float to the raw microphone int16 format."""
    return np.rint(np.clip(audio, -1.0, 32767 / 32768) * 32768).astype(np.int16)


def _read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path)) as wav:
        if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (RATE, 1, 2):
            raise ValueError(f"unexpected WAV format: {path.name}")
        return np.frombuffer(wav.readframes(wav.getnframes()), dtype=np.int16).copy()


def _speak(text: str, language: str, folder: Path, cache: Path) -> np.ndarray:
    model = VOICES / (
        "en_US-amy-medium.onnx" if language == "en" else "fr_FR-siwis-medium.onnx"
    )
    if not model.is_file() or not model.with_suffix(".onnx.json").is_file():
        raise FileNotFoundError(f"local Piper voice missing: {model}")
    digest = hashlib.sha256(f"v1:{language}:{text}".encode()).hexdigest()[:20]
    cached = cache / f"{digest}.wav"
    if cached.is_file():
        return _read_wav(cached)
    if shutil.which("piper") is None or shutil.which("ffmpeg") is None:
        raise RuntimeError(
            "install Piper and ffmpeg locally; this benchmark never downloads voices"
        )
    source, target = folder / "voice.wav", folder / "mono.wav"
    subprocess.run(
        ["piper", "--model", str(model), "--output_file", str(source)],
        input=text,
        text=True,
        capture_output=True,
        check=True,
    )
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(source),
            "-ar",
            str(RATE),
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            str(target),
        ],
        capture_output=True,
        check=True,
    )
    cache.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(target, cached)
    return _read_wav(cached)


def _join(parts: list[np.ndarray]) -> np.ndarray:
    gap = np.zeros(RATE // 5, dtype=np.int16)
    return np.concatenate([piece for part in parts for piece in (part, gap)])


def _trim_edges(audio: np.ndarray) -> np.ndarray:
    """Keep 80 ms margins around detected speech on each side of a TTS clause."""
    active = np.flatnonzero(np.abs(audio.astype(np.int32)) > 128)
    if not active.size:
        return audio
    margin = int(0.08 * RATE)
    return audio[
        max(0, int(active[0]) - margin) : min(audio.size, int(active[-1]) + margin + 1)
    ]


def build_stress_cases(cache: Path) -> list[Clip]:
    """Tight intra-sentence language changes and a long French tech monologue."""
    from bench_mac_engines import build_clips

    clauses = {
        "en": [
            ("Check the staging branch", "staging branch"),
            ("before the release window", "release window"),
            ("then verify the rollback plan", "rollback plan"),
            ("and notify the support team", "support team"),
        ],
        "fr": [
            ("puis ouvre le tableau de bord", "tableau de bord"),
            ("avant la réunion du matin", "réunion du matin"),
            ("et vérifie la file d'attente", "file d attente"),
            ("sans oublier le rapport final", "rapport final"),
        ],
    }
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        spoken = {
            language: [
                (_trim_edges(_speak(text, language, folder, cache)), text, anchor)
                for text, anchor in items
            ]
            for language, items in clauses.items()
        }
    E, F = spoken["en"], spoken["fr"]

    def tight(name: str, group: str, parts: list[tuple]) -> Clip:
        return Clip(
            name,
            group,
            np.concatenate([p[0] for p in parts]),
            {
                "id": name,
                "text": " ".join(p[1] for p in parts),
                "must_contain": [p[2] for p in parts],
            },
        )

    cases = [
        tight("stress-tight-en-fr", "stress_en_to_fr", [E[0], F[0], E[1], F[1]]),
        tight("stress-tight-fr-en", "stress_fr_to_en", [F[2], E[2], F[3], E[3]]),
    ]
    source = [c for c in build_clips() if not c["concat"] and c["voice"] == "piper-fr"]
    selected = []
    total = 0
    for clip in source:
        selected.append(clip)
        total += len(clip["audio"])
        if total >= 75 * RATE:
            break
    if total < 75 * RATE:
        raise RuntimeError("bundled French tech corpus is under 75 s")
    anchors = list(
        dict.fromkeys(
            phrase
            for clip in selected
            for phrase in clip["case"].get("must_contain", [])
        )
    )
    forbidden = list(
        dict.fromkeys(
            phrase
            for clip in selected
            for phrase in clip["case"].get("must_not_contain", [])
        )
    )
    cases.append(
        Clip(
            "stress-fr-tech-monologue",
            "stress_fr_75s",
            np.concatenate([to_pcm(c["audio"]) for c in selected]),
            {
                "id": "stress-fr-tech-monologue",
                "text": " ".join(c["case"]["text"] for c in selected),
                "must_contain": anchors,
                "must_not_contain": forbidden,
            },
        )
    )
    return cases


def append_switch_at_end(base: list[Clip], stress: list[Clip]) -> list[Clip]:
    """Spoken monologue followed immediately by a tight language switch."""
    return [
        Clip(
            long.id + "-then-" + tail.id,
            "switch_at_end",
            np.concatenate([long.audio, tail.audio]),
            {
                "id": long.id + "-then-" + tail.id,
                "text": long.case["text"] + " " + tail.case["text"],
                "must_contain": long.case["must_contain"] + tail.case["must_contain"],
            },
        )
        for long, tail in zip(base[2:4], stress[:2], strict=True)
    ]


def build_cases(cache: Path | None = None) -> list[Clip]:
    """Existing adversarial clips plus genuine native-language switch takes."""
    from bench_mac_engines import build_clips

    source = build_clips()
    chosen = ("fanout-not-fais-un-air", "quick-fix-green-rollout")
    cases = [
        Clip(c["id"], "fr_to_en_corpus", to_pcm(c["audio"]), c["case"])
        for key in chosen
        for c in source
        if c["case"]["id"] == key and c["voice"] == "piper-fr" and not c["concat"]
    ]
    if len(cases) != len(chosen):
        raise RuntimeError("bundled code-switch WAV manifest is incomplete")

    # Each clause has a distinct anchor; no repeated slot is counted as a
    # separate success. These are native clauses, rendered by matching voices.
    en = [
        ("The north terminal opens before sunrise.", "north terminal"),
        ("A violet folder is waiting beside the printer.", "violet folder"),
        ("Please check the copper valve after lunch.", "copper valve"),
        ("The quiet station closes at midnight.", "quiet station"),
        ("Our silver compass points toward the harbor.", "silver compass"),
        ("The morning report lists seven new tickets.", "morning report"),
        ("A small lantern hangs above the doorway.", "small lantern"),
        ("The final package arrived on Tuesday.", "final package"),
        ("Please move the wooden table near the window.", "wooden table"),
        ("The winter garden needs fresh water today.", "winter garden"),
        (
            "The blue bicycle was parked beside the museum entrance this morning.",
            "blue bicycle",
        ),
        (
            "A paper calendar marks the next inspection on Thursday afternoon.",
            "paper calendar",
        ),
        (
            "The empty warehouse received a new shipment of glass panels.",
            "empty warehouse",
        ),
        (
            "Please ask the harbor master about the delayed ferry crossing.",
            "harbor master",
        ),
        (
            "A green notebook contains the updated schedule for the repair crew.",
            "green notebook",
        ),
        (
            "The eastern bridge will reopen after the safety inspection.",
            "eastern bridge",
        ),
        ("Our orange telescope is stored in the upper cabinet.", "orange telescope"),
        (
            "The train conductor announced a change at the next platform.",
            "train conductor",
        ),
        (
            "A marble staircase leads from the lobby to the archive room.",
            "marble staircase",
        ),
        ("The coffee supplier confirmed the order for next Monday.", "coffee supplier"),
    ]
    fr = [
        ("Le marché central ouvre demain matin.", "marché central"),
        ("Une valise rouge attend près de la porte.", "valise rouge"),
        ("Vérifie la pompe bleue avant midi.", "pompe bleue"),
        ("La petite librairie ferme à dix heures.", "petite librairie"),
        ("Notre carte verte indique le chemin du port.", "carte verte"),
        ("Le rapport du soir confirme six réservations.", "rapport du soir"),
        ("Une lampe jaune éclaire le couloir.", "lampe jaune"),
        ("Le colis fragile est arrivé vendredi.", "colis fragile"),
        ("Déplace la chaise blanche près du balcon.", "chaise blanche"),
        ("Le jardin public manque encore de lumière.", "jardin public"),
        ("Le vélo violet reste devant l'entrée de la mairie ce matin.", "vélo violet"),
        (
            "Un calendrier mural indique la prochaine visite jeudi après-midi.",
            "calendrier mural",
        ),
        (
            "Le vieux hangar accueille une nouvelle livraison de fenêtres.",
            "vieux hangar",
        ),
        (
            "Demande au capitaine du port pourquoi le bateau arrive en retard.",
            "capitaine du port",
        ),
        (
            "Un carnet orange contient les horaires de l'équipe de réparation.",
            "carnet orange",
        ),
        (
            "Le pont occidental ouvrira après le contrôle de sécurité.",
            "pont occidental",
        ),
        ("Notre télescope blanc se trouve dans l'armoire du haut.", "télescope blanc"),
        (
            "Le contrôleur du train annonce un changement de quai.",
            "contrôleur du train",
        ),
        (
            "Un escalier en pierre relie le hall à la salle des archives.",
            "escalier en pierre",
        ),
        (
            "Le vendeur de café confirme la commande pour lundi prochain.",
            "vendeur de café",
        ),
    ]
    cache = cache or Path(tempfile.gettempdir()) / "tuparles-incremental-fixtures"
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        spoken = {
            lang: [
                (_speak(text, lang, folder, cache), text, anchor)
                for text, anchor in clauses
            ]
            for lang, clauses in (("en", en), ("fr", fr))
        }

    def make(
        name: str, group: str, sequence: list[tuple[np.ndarray, str, str]]
    ) -> Clip:
        return Clip(
            name,
            group,
            _join([part[0] for part in sequence]),
            {
                "id": name,
                "text": " ".join(part[1] for part in sequence),
                "must_contain": [part[2] for part in sequence],
            },
        )

    E, F = spoken["en"], spoken["fr"]
    cases.extend(
        [
            make("mono-en", "monolingual_en", E[:12]),
            make("mono-fr", "monolingual_fr", F[:12]),
            make("switch-en-fr", "en_to_fr", E[:7] + F[:7]),
            make("switch-fr-en", "fr_to_en", F[7:14] + E[7:14]),
        ]
    )
    # Distinct anchors throughout; only speech duration, never silence
    # padding or repeated phrases, determines long-take eligibility.
    long_sequence = [part for pair in zip(E, F, strict=True) for part in pair]
    long_case = make("long-bilingual", "long_120s", long_sequence)
    if long_case.audio.size < 120 * RATE:
        raise RuntimeError(
            "spoken long fixture is under 120 s; increase unique clauses"
        )
    cases.append(long_case)
    return cases


def update_prefixes(
    state: Any, audio: np.ndarray, *, step_s: int = 1, window_s: int = 40
) -> int:
    """Virtual 1 Hz capture; keep the final second unseen until stop."""
    calls = 0
    for stop in capture_stops(audio, step_s):
        start = max(0, stop - window_s * RATE)
        state.update(audio[start:stop], offset=start)
        calls += 1
    return calls


def capture_stops(audio: np.ndarray, step_s: int = 1) -> range:
    """The same observed recording prefixes for both arms."""
    step = step_s * RATE
    end = max(0, audio.size - RATE)
    return range(step, end + 1, step)


def replay_baseline_previews(engine: Any, audio: np.ndarray) -> int:
    """Recreate the production sticky-language history without preview decode.

    This is before the timed baseline finalization. Fakes without the private
    language tracker use an empty history, as their final decode does.
    """
    language = getattr(engine, "_language", None)
    if not callable(language):
        return 0
    from tuparles.config import PARTIAL_WINDOW_S
    from tuparles.preprocess import prepare_pcm

    calls = 0
    for stop in capture_stops(audio):
        start = max(0, stop - PARTIAL_WINDOW_S * RATE)
        language(prepare_pcm(audio[start:stop]), final=False)
        calls += 1
    return calls


def _round(value: float) -> float:
    return round(value, 4)


def _compare_historical_wer(rows: list[dict], model: str, tolerance: float) -> None:
    reference = json.loads(HISTORICAL_WER_REPORT.read_text(encoding="utf-8"))
    historical_wer = (
        {
            (row["id"], row["pcm_sha256"]): row["incremental_wer"]
            for row in reference["rows"]
        }
        if reference["model"] == model
        else {}
    )
    for row in rows:
        previous = historical_wer.get((row["id"], row["pcm_sha256"]))
        row["historical_incremental_wer"] = previous
        # Both published WERs use four decimal places. Compare at that same
        # precision so an exact tolerance boundary isn't a float artifact.
        row["historical_wer_regression"] = (
            previous is not None
            and _round(row["incremental_wer"] - previous) > tolerance
        )


def _summary(rows: list[dict], stop_s: float, delivery_s: float) -> dict:
    n = len(rows)
    baseline = sorted(r["baseline_finalize_s"] for r in rows)
    incremental = sorted(r["incremental_finalize_s"] for r in rows)
    groups: dict[str, list[dict]] = {}
    for row in rows:
        groups.setdefault(row["group"], []).append(row)

    def median(values: list[float]) -> float:
        return _round(statistics.median(values)) if values else 0.0

    return {
        "cases": n,
        "fallback_count": sum(r["fallback"] for r in rows),
        "fallback_short_count": sum(r["fallback"] for r in rows if r["audio_s"] < 35),
        "fallback_long_count": sum(r["fallback"] for r in rows if r["audio_s"] >= 35),
        "slot_regression_count": sum(r["slot_regression"] for r in rows),
        "lost_anchor_count": sum(r["lost_anchor_count"] for r in rows),
        "newly_leaked_count": sum(r.get("newly_leaked_count", 0) for r in rows),
        "recovered_anchor_count": sum(r["recovered_anchor_count"] for r in rows),
        "wer_regression_count": sum(r["wer_regression"] for r in rows),
        "historical_wer_match_count": sum(
            r.get("historical_incremental_wer") is not None for r in rows
        ),
        "historical_wer_regression_count": sum(
            r.get("historical_wer_regression", False) for r in rows
        ),
        "baseline_finalize_median_s": median(baseline),
        "incremental_finalize_median_s": median(incremental),
        "baseline_stop_to_paste_estimate_median_s": _round(
            median(baseline) + stop_s + delivery_s
        ),
        "incremental_stop_to_paste_estimate_median_s": _round(
            median(incremental) + stop_s + delivery_s
        ),
        "by_group": {
            group: {
                "cases": len(items),
                "baseline_slot_pass": sum(r["baseline_slot_pass"] for r in items),
                "incremental_slot_pass": sum(r["incremental_slot_pass"] for r in items),
                "lost_anchor_count": sum(r["lost_anchor_count"] for r in items),
                "newly_leaked_count": sum(
                    r.get("newly_leaked_count", 0) for r in items
                ),
                "fallback_count": sum(r["fallback"] for r in items),
                "baseline_wer_macro": _round(
                    sum(r["baseline_wer"] for r in items) / len(items)
                ),
                "incremental_wer_macro": _round(
                    sum(r["incremental_wer"] for r in items) / len(items)
                ),
            }
            for group, items in sorted(groups.items())
        },
    }


def run_case(clip: Clip, engine: Any, state_factory: Any, wer_tolerance: float) -> dict:
    from tuparles.eval import score_case
    from tuparles.pipeline import postprocess

    engine.reset_partial_language()
    preview_start = time.perf_counter()
    baseline_previews = replay_baseline_previews(engine, clip.audio)
    preview_s = time.perf_counter() - preview_start
    start = time.perf_counter()
    baseline = engine.transcribe(clip.audio)
    baseline_s = time.perf_counter() - start
    base_score = score_case(clip.case, postprocess(baseline.text))

    engine.reset_partial_language()
    state = state_factory(engine)
    start = time.perf_counter()
    updates = update_prefixes(state, clip.audio)
    update_s = time.perf_counter() - start
    start = time.perf_counter()
    result = state.finish(clip.audio)
    incremental_s = time.perf_counter() - start
    inc_score = score_case(clip.case, postprocess(result.text))
    engine.reset_partial_language()
    lost = set(inc_score.missing) - set(base_score.missing)
    recovered = set(base_score.missing) - set(inc_score.missing)
    newly_leaked = set(inc_score.leaked) - set(base_score.leaked)
    return {
        "id": clip.id,
        "group": clip.group,
        "pcm_sha256": hashlib.sha256(clip.audio.tobytes()).hexdigest(),
        "audio_s": _round(clip.audio.size / RATE),
        "baseline_preview_probes": baseline_previews,
        "baseline_preview_compute_s": _round(preview_s),
        "updates": updates,
        "update_compute_s": _round(update_s),
        "committed_s": _round(state.committed_samples / RATE),
        "fallback": not state.used_incremental,
        "baseline_finalize_s": _round(baseline_s),
        "incremental_finalize_s": _round(incremental_s),
        "baseline_slot_pass": base_score.passed,
        "incremental_slot_pass": inc_score.passed,
        "baseline_wer": _round(base_score.wer),
        "incremental_wer": _round(inc_score.wer),
        "slot_regression": bool(lost or newly_leaked),
        "lost_anchor_count": len(lost),
        "recovered_anchor_count": len(recovered),
        "newly_leaked_count": len(newly_leaked),
        "wer_regression": inc_score.wer - base_score.wer > wer_tolerance,
    }


def _self_test() -> None:
    from tuparles.transcription import Transcription

    class Engine:
        def reset_partial_language(self):
            pass

        def transcribe(self, audio):
            return Transcription("bonjour hello")

    class State:
        used_incremental = True
        committed_samples = RATE

        def __init__(self, engine):
            self.engine = engine

        def update(self, audio, *, offset=0):
            assert offset + len(audio) <= 2 * RATE
            return "bonjour"

        def finish(self, audio, context=None):
            return self.engine.transcribe(audio)

    clip = Clip(
        "self-test",
        "en_to_fr",
        np.zeros(3 * RATE, dtype=np.int16),
        {
            "id": "self-test",
            "text": "bonjour hello",
            "must_contain": ["bonjour", "hello"],
        },
    )
    row = run_case(clip, Engine(), State, 0.15)
    assert row["updates"] == 2 and row["incremental_slot_pass"]
    report = _summary([row], 0.12, 0.30)
    assert report["fallback_count"] == report["slot_regression_count"] == 0
    print(json.dumps({"self_test": "ok"}))


def enforce_offline() -> None:
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"


def public_model_id(engine: Any) -> str:
    """Report a public HF repo ID; never serialize a local/private model path."""
    model = str(getattr(engine, "_repo", ""))
    if model.startswith("mlx-community/") and model.count("/") == 1:
        return model
    return "local-or-custom-model"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json-out", type=Path)
    parser.add_argument(
        "--fixture-dir",
        type=Path,
        default=Path(tempfile.gettempdir()) / "tuparles-incremental-fixtures",
    )
    parser.add_argument("--max-cases", type=int, help="quick local pilot only")
    parser.add_argument(
        "--stress", action="store_true", help="add hard switch and long French cases"
    )
    parser.add_argument(
        "--stress-only", action="store_true", help="run only hard cases"
    )
    parser.add_argument("--stop-s", type=float, default=0.12)
    parser.add_argument("--delivery-s", type=float, default=0.30)
    parser.add_argument("--wer-tolerance", type=float, default=0.0)
    parser.add_argument(
        "--strict-quality",
        action="store_true",
        help="fail on a paired quality regression or a WER regression against matching historical audio and model",
    )
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)
    enforce_offline()
    if args.self_test:
        _self_test()
        return 0
    if min(args.stop_s, args.delivery_s, args.wer_tolerance) < 0:
        parser.error("timing estimates and WER tolerance must be nonnegative")
    from tuparles.engine import MlxEngine
    from tuparles.incremental import IncrementalTake

    base = [] if args.stress_only else build_cases(args.fixture_dir)
    clips = list(base)
    if args.stress or args.stress_only:
        stress = build_stress_cases(args.fixture_dir)
        clips.extend(stress)
        if args.stress and not args.stress_only:
            clips.extend(append_switch_at_end(base, stress))
    if args.max_cases is not None:
        if args.max_cases < 1:
            parser.error("--max-cases must be positive")
        clips = clips[: args.max_cases]
    engine = MlxEngine()
    # Warm model/graph outside the timed pairs, using the same local weights.
    engine.transcribe(clips[0].audio)
    rows = [run_case(c, engine, IncrementalTake, args.wer_tolerance) for c in clips]
    model = public_model_id(engine)
    _compare_historical_wer(rows, model, args.wer_tolerance)
    summary = _summary(rows, args.stop_s, args.delivery_s)
    report = {
        "schema": 1,
        "offline": True,
        "engine": "MlxEngine",
        "model": model,
        "timing": {
            "stop_assumed_s": args.stop_s,
            "delivery_assumed_s": args.delivery_s,
            "paste_measured": False,
            "finalization_measured": True,
        },
        "quality_gate": {
            "wer_tolerance": args.wer_tolerance,
            "regression": bool(
                summary["slot_regression_count"]
                or summary["wer_regression_count"]
                or summary["historical_wer_regression_count"]
            ),
        },
        "summary": summary,
        "rows": rows,
    }
    payload = json.dumps(report, indent=2, allow_nan=False) + "\n"
    if args.json_out:
        args.json_out.write_text(payload)
    print(payload, end="")
    return 2 if args.strict_quality and report["quality_gate"]["regression"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
