"""Portable checks for the paired benchmark's timing and quality accounting."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import bench_incremental as bench


def test_headless_cli_self_test():
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/bench_incremental.py"), "--self-test"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(result.stdout) == {"self_test": "ok"}


def test_virtual_capture_excludes_last_second_and_offsets_tail():
    class State:
        def __init__(self):
            self.bounds = []

        def update(self, audio, *, offset=0):
            self.bounds.append((offset, offset + len(audio)))
            return ""

    state = State()
    audio = np.zeros(43 * bench.RATE, dtype=np.int16)
    assert bench.update_prefixes(state, audio) == 42
    assert state.bounds[0] == (0, bench.RATE)
    assert state.bounds[-1] == (2 * bench.RATE, 42 * bench.RATE)


def test_summary_uses_even_median_and_separates_estimates():
    rows = [
        {
            "group": "short",
            "audio_s": 4,
            "fallback": True,
            "slot_regression": False,
            "lost_anchor_count": 0,
            "recovered_anchor_count": 0,
            "wer_regression": False,
            "baseline_finalize_s": 1.0,
            "incremental_finalize_s": 0.3,
            "baseline_slot_pass": True,
            "incremental_slot_pass": True,
            "baseline_wer": 0.1,
            "incremental_wer": 0.1,
        },
        {
            "group": "long",
            "audio_s": 120,
            "fallback": False,
            "slot_regression": True,
            "lost_anchor_count": 2,
            "recovered_anchor_count": 1,
            "wer_regression": True,
            "baseline_finalize_s": 3.0,
            "incremental_finalize_s": 0.5,
            "baseline_slot_pass": True,
            "incremental_slot_pass": False,
            "baseline_wer": 0.2,
            "incremental_wer": 0.3,
        },
    ]
    result = bench._summary(rows, 0.12, 0.30)
    assert result["baseline_finalize_median_s"] == 2.0
    assert result["incremental_finalize_median_s"] == 0.4
    assert result["incremental_stop_to_paste_estimate_median_s"] == 0.82
    assert result["fallback_short_count"] == 1
    assert result["fallback_long_count"] == 0
    assert result["lost_anchor_count"] == 2


def _historical_reference(tmp_path, monkeypatch):
    model = "mlx-community/whisper-large-v3-turbo"
    row = {"id": "long-bilingual", "pcm_sha256": "a" * 64, "incremental_wer": 0.0147}
    history = tmp_path / "historical.json"
    history.write_text(json.dumps({"model": model, "rows": [row]}), encoding="utf-8")
    monkeypatch.setattr(bench, "HISTORICAL_WER_REPORT", history)
    return model, row


@pytest.mark.parametrize("mismatch", ["model", "id", "pcm_sha256"])
def test_historical_wer_ignores_any_nonidentical_reference(
    tmp_path, monkeypatch, mismatch
):
    model, historical = _historical_reference(tmp_path, monkeypatch)
    row = {**historical, "incremental_wer": 0.9}
    if mismatch == "model":
        model = "mlx-community/whisper-large-v3"
    else:
        row[mismatch] = "different"

    bench._compare_historical_wer([row], model, 0.0)

    assert row["historical_incremental_wer"] is None
    assert row["historical_wer_regression"] is False


@pytest.mark.parametrize(
    ("strict", "tolerance", "exit_status", "regressions"),
    [
        (True, 0.0, 2, 1),
        (True, 0.0235, 0, 0),
        (False, 0.0, 0, 1),
    ],
)
def test_cli_gates_historical_wer_separately_from_paired_wer(
    tmp_path, monkeypatch, capsys, strict, tolerance, exit_status, regressions
):
    model, previous = _historical_reference(tmp_path, monkeypatch)

    class Engine:
        _repo = model

        def transcribe(self, _audio):
            pass

    monkeypatch.setitem(
        sys.modules, "tuparles.engine", SimpleNamespace(MlxEngine=Engine)
    )
    monkeypatch.setitem(
        sys.modules, "tuparles.incremental", SimpleNamespace(IncrementalTake=object)
    )
    clip = bench.Clip(previous["id"], "long", np.zeros(2, dtype=np.int16), {})
    monkeypatch.setattr(bench, "enforce_offline", lambda: None)
    monkeypatch.setattr(bench, "build_cases", lambda _cache: [clip])

    def run_case(*_args):
        return {
            **previous,
            "group": "long",
            "audio_s": 138,
            "fallback": False,
            "slot_regression": False,
            "lost_anchor_count": 0,
            "recovered_anchor_count": 0,
            "wer_regression": False,
            "baseline_finalize_s": 4.0,
            "incremental_finalize_s": 0.5,
            "baseline_slot_pass": True,
            "incremental_slot_pass": True,
            "baseline_wer": 0.06,
            "incremental_wer": 0.0382,
        }

    monkeypatch.setattr(bench, "run_case", run_case)
    args = ["--wer-tolerance", str(tolerance)]
    if strict:
        args.append("--strict-quality")

    assert bench.main(args) == exit_status
    report = json.loads(capsys.readouterr().out)
    assert report["summary"]["wer_regression_count"] == 0
    assert report["summary"]["historical_wer_match_count"] == 1
    assert report["summary"]["historical_wer_regression_count"] == regressions
    assert report["quality_gate"]["regression"] is bool(regressions)
    assert report["rows"][0]["historical_incremental_wer"] == 0.0147
    assert report["rows"][0]["historical_wer_regression"] is bool(regressions)


def test_pcm_conversion_uses_raw_int16_range():
    values = np.array([-1.0, 0.0, 1.0], dtype=np.float32)
    assert bench.to_pcm(values).tolist() == [-32768, 0, 32767]


def test_stress_edge_trim_keeps_eighty_millisecond_margins():
    audio = np.concatenate(
        [
            np.zeros(bench.RATE, dtype=np.int16),
            np.full(bench.RATE, 1000, dtype=np.int16),
            np.zeros(bench.RATE, dtype=np.int16),
        ]
    )
    trimmed = bench._trim_edges(audio)
    assert len(trimmed) == bench.RATE + 2 * int(0.08 * bench.RATE)


def test_cli_enforces_offline_even_if_environment_disagrees(monkeypatch):
    monkeypatch.setenv("HF_HUB_OFFLINE", "0")
    monkeypatch.setenv("TRANSFORMERS_OFFLINE", "0")
    bench.enforce_offline()
    import os

    assert os.environ["HF_HUB_OFFLINE"] == "1"
    assert os.environ["TRANSFORMERS_OFFLINE"] == "1"


def test_baseline_preview_replay_matches_capture_schedule_and_resets():
    from tuparles.transcription import Transcription

    class FakeEngine:
        _repo = "/Users/private/model"

        def __init__(self):
            self.probes = []
            self.reset_count = 0

        def reset_partial_language(self):
            self.reset_count += 1
            self.probes = []

        def _language(self, pcm, *, final=False):
            assert not final
            self.probes.append(len(pcm))
            return ("fr", 0.9)

        def transcribe(self, audio):
            assert len(self.probes) == 22
            return Transcription("bonjour hello")

    class FakeState:
        used_incremental = True
        committed_samples = bench.RATE

        def __init__(self, _engine):
            self.ticks = 0

        def update(self, _audio, *, offset=0):
            self.ticks += 1
            return ""

        def finish(self, _audio):
            assert self.ticks == 22
            return Transcription("bonjour hello")

    audio = np.zeros(23 * bench.RATE, dtype=np.int16)
    clip = bench.Clip("fake", "mono", audio, {"id": "fake", "text": "bonjour hello"})
    engine = FakeEngine()
    row = bench.run_case(clip, engine, FakeState, 0)
    assert row["baseline_preview_probes"] == row["updates"] == 22
    assert max(engine.probes or [0]) == 0  # second arm reset the baseline tracker
    assert engine.reset_count == 3
    assert row["pcm_sha256"] == hashlib.sha256(audio.tobytes()).hexdigest()
    assert bench.public_model_id(engine) == "local-or-custom-model"
    engine._repo = "mlx-community/whisper-large-v3-turbo"
    assert bench.public_model_id(engine) == engine._repo


def test_new_leak_regresses_even_when_baseline_already_leaked():
    from tuparles.transcription import Transcription

    class Engine:
        def reset_partial_language(self):
            pass

        def transcribe(self, _audio):
            return Transcription("foo")

    class State:
        committed_samples = 0
        used_incremental = True

        def __init__(self, _engine):
            pass

        def update(self, _audio, *, offset=0):
            return ""

        def finish(self, _audio):
            return Transcription("foo bar")

    clip = bench.Clip(
        "leaks",
        "test",
        np.zeros(3 * bench.RATE, dtype=np.int16),
        {"id": "leaks", "text": "safe", "must_not_contain": ["foo", "bar"]},
    )
    row = bench.run_case(clip, Engine(), State, 0)
    assert row["slot_regression"]
    assert row["newly_leaked_count"] == 1
    assert bench._summary([row], 0.12, 0.30)["newly_leaked_count"] == 1


def test_stress_appends_tight_switches_directly_after_monologues():
    def clip(name, value):
        return bench.Clip(
            name,
            "test",
            np.full(4, value, dtype=np.int16),
            {"id": name, "text": name, "must_contain": [name]},
        )

    base = [
        clip("corpus-a", 0),
        clip("corpus-b", 0),
        clip("mono-en", 1),
        clip("mono-fr", 2),
    ]
    stress = [clip("tight-en-fr", 3), clip("tight-fr-en", 4)]
    combined = bench.append_switch_at_end(base, stress)
    assert [c.id for c in combined] == [
        "mono-en-then-tight-en-fr",
        "mono-fr-then-tight-fr-en",
    ]
    assert all(c.group == "switch_at_end" for c in combined)
    assert combined[0].audio.tolist() == [1] * 4 + [3] * 4
    assert combined[1].case == {
        "id": combined[1].id,
        "text": "mono-fr tight-fr-en",
        "must_contain": ["mono-fr", "tight-fr-en"],
    }
