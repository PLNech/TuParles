#!/usr/bin/env python3
"""Synthetic language-robustness eval for the Apple Silicon MLX path.

Builds pause-delimited EN / FR / code-switched / accented speech with the
bundled local Piper voices (offline, cached) and runs the production MLX engine
through both the whole-take path (with the live preview language tracker
replayed first, as the daemon does) and the incremental path. Each language
segment carries anchor words; a segment with zero anchors retained is a lost
segment (translation or drop). JSON carries metrics and case identifiers only,
never prompts or transcripts.

    poetry run python scripts/eval_language_robustness.py --strict
    poetry run python scripts/eval_language_robustness.py --json-out /tmp/lang.json
    python scripts/eval_language_robustness.py --self-test  # portable CI check
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
for _root in ("tuparles-core", "tuparles-desktop"):
    sys.path.insert(0, str(REPO / "packages" / _root / "src"))
RATE = 16_000
VOICES = REPO / "tests/data/codeswitch/voices"
GAP_S = 0.2

EN = [
    ("The north terminal opens before sunrise.", "north terminal"),
    ("A violet folder is waiting beside the printer.", "violet folder"),
    ("Please check the copper valve after lunch.", "copper valve"),
    ("The quiet station closes at midnight.", "quiet station"),
    ("Our silver compass points toward the harbor.", "silver compass"),
    ("The morning report lists seven new tickets.", "morning report"),
]
FR = [
    ("Le marché central ouvre demain matin.", "marché central"),
    ("Une valise rouge attend près de la porte.", "valise rouge"),
    ("Vérifie la pompe bleue avant midi.", "pompe bleue"),
    ("La petite librairie ferme à dix heures.", "petite librairie"),
    ("Notre carte verte indique le chemin du port.", "carte verte"),
    ("Le rapport du soir confirme six réservations.", "rapport du soir"),
]


@dataclass
class Case:
    id: str
    group: str
    audio: np.ndarray
    segments: list[tuple[str, list[str]]]
    diagnostic: bool = False


def _piper_cmd() -> list[str]:
    binary = shutil.which("piper")
    return [binary] if binary else [sys.executable, "-m", "piper"]


def _read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path)) as wav:
        if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (
            RATE,
            1,
            2,
        ):
            raise ValueError(f"unexpected WAV format: {path.name}")
        return np.frombuffer(wav.readframes(wav.getnframes()), dtype=np.int16).copy()


def _speak(text: str, lang: str, folder: Path, cache: Path) -> np.ndarray:
    model = VOICES / ("en_US-amy-medium.onnx" if lang == "en" else "fr_FR-siwis-medium.onnx")
    if not model.is_file() or not model.with_suffix(".onnx.json").is_file():
        raise FileNotFoundError(f"local Piper voice missing: {model}")
    digest = hashlib.sha256(f"v1:{lang}:{text}".encode()).hexdigest()[:20]
    cached = cache / f"{digest}.wav"
    if cached.is_file():
        return _read_wav(cached)
    if shutil.which("ffmpeg") is None:
        raise RuntimeError("ffmpeg is required (no network downloads)")
    source, target = folder / "voice.wav", folder / "mono.wav"
    subprocess.run(
        [*_piper_cmd(), "-m", str(model), "-f", str(source)],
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


def _trim_edges(audio: np.ndarray) -> np.ndarray:
    active = np.flatnonzero(np.abs(audio.astype(np.int32)) > 128)
    if not active.size:
        return audio
    margin = int(0.08 * RATE)
    return audio[
        max(0, int(active[0]) - margin) : min(audio.size, int(active[-1]) + margin + 1)
    ]


def _join(parts: list[np.ndarray], gap_s: float = GAP_S) -> np.ndarray:
    gap = np.zeros(int(gap_s * RATE), dtype=np.int16)
    return np.concatenate([piece for part in parts for piece in (part, gap)])


def _attenuate(audio: np.ndarray, db: float) -> np.ndarray:
    scaled = audio.astype(np.float32) * (10.0 ** (db / 20.0))
    return np.clip(np.rint(scaled), -32768, 32767).astype(np.int16)


def build_cases(cache: Path) -> list[Case]:
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        spoken = {
            "en": [
                (_trim_edges(_speak(text, "en", folder, cache)), text, anchor)
                for text, anchor in EN
            ],
            "fr": [
                (_trim_edges(_speak(text, "fr", folder, cache)), text, anchor)
                for text, anchor in FR
            ],
            "en_by_fr": [
                (_trim_edges(_speak(text, "fr", folder, cache)), text, anchor)
                for text, anchor in EN
            ],
        }

    def case(
        name: str,
        group: str,
        parts: list[tuple[str, int]],
        *,
        gap_s: float = GAP_S,
        diagnostic: bool = False,
        quiet_segments: set[int] | None = None,
    ) -> Case:
        chunks: list[np.ndarray] = []
        ordered: list[tuple[str, list[str]]] = []
        for index, (source, pos) in enumerate(parts):
            audio, _text, anchor = spoken[source][pos]
            if quiet_segments and index in quiet_segments:
                audio = _attenuate(audio, -18.0)
            chunks.append(audio)
            lang = source.split("_")[0]
            if ordered and ordered[-1][0] == lang:
                ordered[-1][1].append(anchor)
            else:
                ordered.append((lang, [anchor]))
        return Case(name, group, _join(chunks, gap_s), ordered, diagnostic)

    return [
        Case(
            "mono-en-native",
            "monolingual_path",
            _join([spoken["en"][i][0] for i in range(4)]),
            [("en", [anchor for _, _, anchor in spoken["en"][:4]])],
        ),
        Case(
            "mono-fr-native",
            "monolingual_path",
            _join([spoken["fr"][i][0] for i in range(4)]),
            [("fr", [anchor for _, _, anchor in spoken["fr"][:4]])],
        ),
        Case(
            "mono-en-fr-accent",
            "accent_trap",
            _join([spoken["en_by_fr"][i][0] for i in range(4)]),
            [("en", [anchor for _, _, anchor in spoken["en_by_fr"][:4]])],
            diagnostic=True,
        ),
        case("switch-en-fr", "en_to_fr", [("en", 0), ("en", 1), ("en", 2), ("fr", 0), ("fr", 1), ("fr", 2)]),
        case("switch-fr-en", "fr_to_en", [("fr", 3), ("fr", 4), ("fr", 5), ("en", 3), ("en", 4), ("en", 5)]),
        case(
            "switch-en-fr-en",
            "en_fr_en",
            [("en", 0), ("en", 1), ("fr", 0), ("fr", 1), ("en", 2), ("en", 3)],
        ),
        case(
            "switch-fr-en-fr",
            "fr_en_fr",
            [("fr", 3), ("fr", 4), ("en", 3), ("en", 4), ("fr", 5), ("en", 5)],
        ),
        case(
            "loud-en-quiet-fr",
            "quiet_switch",
            [("en", 0), ("en", 1), ("en", 2), ("fr", 0), ("fr", 1), ("fr", 2)],
            quiet_segments={3, 4, 5},
        ),
        case(
            "tight-en-fr-en",
            "tight_switch",
            [("en", 0), ("en", 1), ("fr", 0), ("fr", 1), ("en", 2), ("en", 3)],
            gap_s=0.0,
            diagnostic=True,
        ),
    ]


def normalize_words(text: str) -> list[str]:
    decomposed = unicodedata.normalize("NFD", text.lower())
    kept = "".join(c for c in decomposed if unicodedata.category(c) != "Mn")
    return "".join(c if c.isalnum() or c.isspace() else " " for c in kept).split()


def score_segments(
    text: str, segments: list[tuple[str, list[str]]]
) -> list[dict[str, int | str]]:
    words = set(normalize_words(text))
    rows = []
    for lang, anchors in segments:
        hits = sum(
            1
            for anchor in anchors
            if all(word in words for word in normalize_words(anchor))
        )
        rows.append({"lang": lang, "anchors": len(anchors), "hit": hits})
    return rows


def summarize(rows: list[dict[str, int | str]]) -> dict[str, int]:
    anchors = sum(int(row["anchors"]) for row in rows)
    hits = sum(int(row["hit"]) for row in rows)
    return {
        "segments": len(rows),
        "anchors": anchors,
        "anchors_hit": hits,
        "intact_segments": sum(row["hit"] == row["anchors"] for row in rows),
        "partial_segments": sum(
            0 < int(row["hit"]) < int(row["anchors"]) for row in rows
        ),
        "missing_segments": sum(int(row["hit"]) == 0 for row in rows),
    }


def _replay_previews(engine, audio: np.ndarray) -> None:
    """Seed the sticky tracker exactly as the daemon's 1 Hz previews do."""
    from tuparles.config import PARTIAL_WINDOW_S
    from tuparles.preprocess import prepare_pcm

    language = getattr(engine, "_language", None)
    if not callable(language):
        return
    for stop in range(RATE, max(RATE, audio.size - RATE + 1), RATE):
        start = max(0, stop - PARTIAL_WINDOW_S * RATE)
        language(prepare_pcm(audio[start:stop]), final=False)


def run_arm(engine, audio: np.ndarray, arm: str) -> tuple[str, str | None, bool, float]:
    from tuparles.incremental import IncrementalTake
    from tuparles.pipeline import postprocess

    decoder = engine.for_take()
    t0 = time.perf_counter()
    if arm == "full":
        _replay_previews(decoder, audio)
        result = decoder.transcribe(audio)
        used = False
    else:
        take = IncrementalTake(decoder)
        for stop in range(RATE, max(RATE, audio.size - RATE + 1), RATE):
            take.update(audio[:stop], offset=0)
        result = take.finish(audio, offset=0)
        used = take.used_incremental
    elapsed = time.perf_counter() - t0
    return postprocess(result.text), result.language, used, elapsed


def _engine():
    from tuparles.engine import MlxEngine

    return MlxEngine()


def evaluate(cases: list[Case], engine, arms: tuple[str, ...]) -> list[dict]:
    rows = []
    for case in cases:
        for arm in arms:
            text, language, used, elapsed = run_arm(engine, case.audio, arm)
            segments = score_segments(text, case.segments)
            summary = summarize(segments)
            rows.append(
                {
                    "case": case.id,
                    "group": case.group,
                    "diagnostic": case.diagnostic,
                    "arm": arm,
                    "language": language,
                    "used_incremental": used,
                    "audio_s": round(case.audio.size / RATE, 2),
                    "decode_s": round(elapsed, 2),
                    "summary": summary,
                    "segments": segments,
                }
            )
            print(
                f"{case.id:18s} {arm:11s} lang={language!s:3s} "
                f"used={int(used)} anchors={summary['anchors_hit']}/{summary['anchors']} "
                f"missing={summary['missing_segments']}/{summary['segments']} "
                f"{elapsed:.1f}s",
                flush=True,
            )
    return rows


def failed_gated(rows: list[dict]) -> list[dict]:
    return [
        row
        for row in rows
        if not row["diagnostic"] and row["summary"]["missing_segments"] > 0
    ]


def self_test() -> int:
    rows = score_segments(
        "The north terminal opens. Le marché central ouvre.",
        [("en", ["north terminal"]), ("fr", ["marche central"])],
    )
    assert rows == [
        {"lang": "en", "anchors": 1, "hit": 1},
        {"lang": "fr", "anchors": 1, "hit": 1},
    ]
    lost = summarize(
        score_segments(
            "Le marché central ouvre. The morning report is here.",
            [("en", ["north terminal", "violet folder"]), ("fr", ["marche central"])],
        )
    )
    assert lost["missing_segments"] == 1
    assert lost["anchors_hit"] == 1
    assert failed_gated(
        [
            {"diagnostic": False, "summary": {"missing_segments": 1}},
            {"diagnostic": True, "summary": {"missing_segments": 9}},
            {"diagnostic": False, "summary": {"missing_segments": 0}},
        ]
    ) == [{"diagnostic": False, "summary": {"missing_segments": 1}}]
    print(json.dumps({"self_test": "ok"}))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--json-out", type=Path)
    parser.add_argument(
        "--fixture-dir",
        type=Path,
        default=Path(tempfile.gettempdir()) / "tuparles-lang-eval-fixtures",
    )
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        return self_test()

    cases = build_cases(args.fixture_dir)
    engine = _engine()
    rows = evaluate(cases, engine, ("full", "incremental"))
    report = {
        "cases": len(cases),
        "gated_failures": len(failed_gated(rows)),
        "rows": rows,
    }
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"wrote {args.json_out}")
    if args.strict and failed_gated(rows):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
