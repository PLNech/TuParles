"""Reseed script (config-as-code) — the only writer of the runtime artifact.

These tests pin the contract in both directions: the script validates the seed
strictly (schema, categories, duplicates, sloppy terms) and renders
deterministically (same seed → byte-identical artifact); and the CHECKED-IN
artifact is actually fresh, so a seed edit without a reseed fails CI rather
than silently drifting.
"""

import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import reseed_lexicon

SEED = {
    "ai-lab": ["Hugging Face", "Grok"],
    "company": ["Algolia"],
    "product": ["Kubernetes", "Docker"],
    "dev-jargon": ["CI/CD"],
    "fr-tech": ["TuParles"],
}


def write_seed(tmp_path: Path, categories: dict) -> Path:
    path = tmp_path / "seed.json"
    import json

    path.write_text(
        json.dumps({"schema_version": 1, "categories": categories}), encoding="utf-8"
    )
    return path


def test_render_orders_by_category_then_priority(tmp_path):
    categories = dict(reversed(list(SEED.items())))  # scrambled dict order
    text = reseed_lexicon.render(categories)
    lines = [ln for ln in text.splitlines() if ln and not ln.startswith("#")]
    assert lines == [
        "Hugging Face",
        "Grok",
        "Algolia",
        "Kubernetes",
        "Docker",
        "CI/CD",
        "TuParles",
    ]


def test_render_is_deterministic_and_newline_terminated():
    assert reseed_lexicon.render(SEED) == reseed_lexicon.render(dict(SEED))
    assert reseed_lexicon.render(SEED).endswith("\n")


def test_reseed_is_idempotent(tmp_path):
    seed = write_seed(tmp_path, SEED)
    artifact = tmp_path / "out" / "tech_lexicon.txt"
    first = reseed_lexicon.reseed(seed, artifact)
    second = reseed_lexicon.reseed(seed, artifact)
    assert first == second
    assert artifact.read_text(encoding="utf-8") == first


def test_duplicate_terms_rejected_case_insensitively(tmp_path):
    with pytest.raises(reseed_lexicon.SeedError, match="duplicate"):
        reseed_lexicon.load_seed(write_seed(tmp_path, {**SEED, "product": ["grok"]}))


def test_duplicate_across_categories_rejected(tmp_path):
    with pytest.raises(reseed_lexicon.SeedError, match="already in company"):
        reseed_lexicon.load_seed(write_seed(tmp_path, {**SEED, "fr-tech": ["Algolia"]}))


def test_unknown_and_missing_categories_rejected(tmp_path):
    with pytest.raises(reseed_lexicon.SeedError, match="unknown category"):
        reseed_lexicon.load_seed(write_seed(tmp_path, {**SEED, "brands": ["x"]}))
    partial = {k: v for k, v in SEED.items() if k != "fr-tech"}
    with pytest.raises(reseed_lexicon.SeedError, match="missing category"):
        reseed_lexicon.load_seed(write_seed(tmp_path, partial))


def test_sloppy_terms_rejected(tmp_path):
    for bad in [" padded", "double  space", "tab\there", ""]:
        with pytest.raises(reseed_lexicon.SeedError):
            reseed_lexicon.load_seed(write_seed(tmp_path, {**SEED, "fr-tech": [bad]}))


def test_wrong_schema_version_rejected(tmp_path):
    path = tmp_path / "seed.json"
    import json

    path.write_text(
        json.dumps({"schema_version": 99, "categories": SEED}), encoding="utf-8"
    )
    with pytest.raises(reseed_lexicon.SeedError, match="schema_version"):
        reseed_lexicon.load_seed(path)


def test_real_seed_is_valid_and_canonical():
    """The checked-in seed passes its own validator — and the artifact on disk
    is exactly what it renders (config-as-code freshness, CI-enforced)."""
    categories = reseed_lexicon.load_seed()
    n = sum(len(t) for t in categories.values())
    assert 300 <= n <= 500  # the curation brief, still true after edits
    rendered = reseed_lexicon.render(categories)
    artifact = reseed_lexicon.ARTIFACT_PATH.read_text(encoding="utf-8")
    assert artifact == rendered


def test_real_seed_covers_the_flagship_mishears():
    categories = reseed_lexicon.load_seed()
    terms = {t.casefold() for terms in categories.values() for t in terms}
    for canonical in [
        "algolia",
        "grok",
        "hugging face",
        "xai",
        "kubernetes",
        "ci/cd",
        "evals",
    ]:
        assert canonical in terms


def test_check_mode_detects_staleness(tmp_path, capsys):
    # Point the module at a stale artifact: --check must say so and exit 1.
    artifact = tmp_path / "tech_lexicon.txt"
    artifact.write_text("# stale\n", encoding="utf-8")
    original = reseed_lexicon.ARTIFACT_PATH
    reseed_lexicon.ARTIFACT_PATH = artifact
    try:
        assert reseed_lexicon.main(["--check"]) == 1
        assert "STALE" in capsys.readouterr().err
        artifact.write_text(
            reseed_lexicon.render(reseed_lexicon.load_seed()), encoding="utf-8"
        )
        assert reseed_lexicon.main(["--check"]) == 0
    finally:
        reseed_lexicon.ARTIFACT_PATH = original


def test_main_writes_artifact(tmp_path, capsys):
    seed = write_seed(tmp_path, SEED)
    artifact = tmp_path / "tech_lexicon.txt"
    original = (reseed_lexicon.SEED_PATH, reseed_lexicon.ARTIFACT_PATH)
    reseed_lexicon.SEED_PATH, reseed_lexicon.ARTIFACT_PATH = seed, artifact
    try:
        assert reseed_lexicon.main([]) == 0
        assert "Hugging Face" in artifact.read_text(encoding="utf-8")
        assert "wrote 7 terms" in capsys.readouterr().out
    finally:
        reseed_lexicon.SEED_PATH, reseed_lexicon.ARTIFACT_PATH = original
