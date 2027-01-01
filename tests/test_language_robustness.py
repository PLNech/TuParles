"""Portable checks for the synthetic language-robustness eval and its policy."""

import importlib.util
import json
import random
import subprocess
import sys
from pathlib import Path

from tuparles.partials import StickyLanguage

ROOT = Path(__file__).resolve().parents[1]
_PATH = ROOT / "scripts" / "eval_language_robustness.py"
_SPEC = importlib.util.spec_from_file_location("eval_language_robustness", _PATH)
_MODULE = importlib.util.module_from_spec(_SPEC)
sys.modules.setdefault("eval_language_robustness", _MODULE)
_SPEC.loader.exec_module(_MODULE)


def test_headless_cli_self_test():
    result = subprocess.run(
        [sys.executable, str(_PATH), "--self-test"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(result.stdout) == {"self_test": "ok"}


def test_anchor_scoring_normalizes_accents_and_flags_lost_segments():
    rows = _MODULE.score_segments(
        "The north terminal opens before sunrise. Le marche central ouvre.",
        [("en", ["north terminal", "violet folder"]), ("fr", ["marché central"])],
    )
    assert rows == [
        {"lang": "en", "anchors": 2, "hit": 1},
        {"lang": "fr", "anchors": 1, "hit": 1},
    ]
    summary = _MODULE.summarize(rows)
    assert summary["partial_segments"] == 1
    assert summary["intact_segments"] == 1
    assert summary["missing_segments"] == 0


def test_translated_or_dropped_segment_is_missing():
    rows = _MODULE.score_segments(
        "Le marché central ouvre demain matin.",
        [("en", ["north terminal"]), ("fr", ["marché central"])],
    )
    summary = _MODULE.summarize(rows)
    assert summary["missing_segments"] == 1
    assert summary["anchors_hit"] == 1


def test_diagnostic_cases_never_gate_the_run():
    rows = [
        {"diagnostic": False, "summary": {"missing_segments": 0}},
        {"diagnostic": True, "summary": {"missing_segments": 2}},
    ]
    assert _MODULE.failed_gated(rows) == []


def test_borderline_contrary_readings_never_flip_a_locked_language():
    """Property sweep: any number of below-bar contrary readings keeps en."""
    rng = random.Random(20270101)
    for _ in range(50):
        tracker = StickyLanguage()
        tracker.update("en", 0.9)
        for _ in range(40):
            prob = rng.uniform(0.0, 0.849999)
            assert tracker.update("fr", prob) == "en"
            assert tracker.language == "en"


def test_genuine_switch_after_two_clear_readings_lands_immediately():
    tracker = StickyLanguage()
    tracker.update("en", 0.9)
    assert tracker.update("fr", 0.9) == "en"
    assert tracker.update("fr", 0.9) == "fr"


def test_known_tradeoff_quiet_genuine_switch_needs_the_switch_bar():
    """A quiet contrary language under 0.85 stays on the old lock: the fix's
    deliberate bias against translator-mode flips, pinned so it is visible."""
    tracker = StickyLanguage()
    tracker.update("en", 0.9)
    assert tracker.update("fr", 0.8) == "en"
    assert tracker.update("fr", 0.8) == "en"
    assert tracker.language == "en"
