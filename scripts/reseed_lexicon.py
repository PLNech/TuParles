#!/usr/bin/env python3
"""Reseed the curated tech lexicon — config as code.

The seed source is data/lexicon/tech_lexicon.json (reviewable, versioned,
diff-friendly). This script validates it and renders the ONLY runtime artifact
the engine reads: packages/tuparles-core/src/tuparles/data/tech_lexicon.txt.
A hand edit to the artifact is a lie that the next reseed overwrites — the
script is the only way the artifact changes.

Deterministic and idempotent: same seed → byte-identical artifact (no
timestamps, stable ordering), so a no-op reseed is an empty diff and CI can
enforce freshness with --check.

Usage:
    python scripts/reseed_lexicon.py           # validate + (re)write artifact
    python scripts/reseed_lexicon.py --check   # exit 1 if the artifact is stale
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SEED_PATH = REPO_ROOT / "data" / "lexicon" / "tech_lexicon.json"
ARTIFACT_PATH = (
    REPO_ROOT
    / "packages"
    / "tuparles-core"
    / "src"
    / "tuparles"
    / "data"
    / "tech_lexicon.txt"
)

SCHEMA_VERSION = 1

# Canonical category render order — also the prompt-budget priority order:
# ai-lab brands are the worst, most-demanded mishears (Algolier, GORUCK,
# Huggie Place), fr-tech the most context-guessable, so it trims first.
CATEGORY_ORDER = ["ai-lab", "company", "product", "dev-jargon", "fr-tech"]

_HEADER = """\
# Curated tech lexicon — RENDERED ARTIFACT, do not edit by hand.
# Source of truth: data/lexicon/tech_lexicon.json (config as code).
# Regenerate: python scripts/reseed_lexicon.py   (--check enforces freshness)
# One canonical term per line, priority order: the initial_prompt builder
# consumes the head first; the tail is what a tight prompt budget trims.
"""


class SeedError(ValueError):
    """The seed source violates the schema — never render a doubtful lexicon."""


def load_seed(path: Path = SEED_PATH) -> dict[str, list[str]]:
    """Validate the seed file and return {category: [terms]} in render order.

    Strict on purpose: a wrong term here biases every future take, so anything
    doubtful (unknown category, blank/sloppy term, cross-category duplicate)
    is a hard error, not a warning.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as e:
        raise SeedError(f"{path}: unreadable ({e})") from e
    except ValueError as e:
        raise SeedError(f"{path}: invalid JSON ({e})") from e
    if not isinstance(data, dict):
        raise SeedError(f"{path}: top level must be a JSON object")
    if data.get("schema_version") != SCHEMA_VERSION:
        raise SeedError(f"{path}: schema_version must be {SCHEMA_VERSION}")
    categories = data.get("categories")
    if not isinstance(categories, dict) or not categories:
        raise SeedError(f"{path}: 'categories' must be a non-empty object")

    unknown = [c for c in categories if c not in CATEGORY_ORDER]
    if unknown:
        raise SeedError(f"{path}: unknown category {unknown} (known: {CATEGORY_ORDER})")
    missing = [c for c in CATEGORY_ORDER if c not in categories]
    if missing:
        raise SeedError(f"{path}: missing category {missing}")

    seen: dict[str, str] = {}  # casefolded term → "category" of first sighting
    ordered: dict[str, list[str]] = {}
    for category in CATEGORY_ORDER:
        terms = categories[category]
        if not isinstance(terms, list) or not all(isinstance(t, str) for t in terms):
            raise SeedError(f"{path}:{category} must be an array of strings")
        clean: list[str] = []
        for term in terms:
            if term != term.strip() or not term.strip():
                raise SeedError(f"{path}:{category}: sloppy term {term!r}")
            if any(ch.isspace() and ch != " " for ch in term) or "  " in term:
                raise SeedError(f"{path}:{category}: term {term!r} has odd spacing")
            folded = term.casefold()
            if folded in seen:
                raise SeedError(
                    f"{path}: duplicate {term!r} in {category}"
                    f" (already in {seen[folded]})"
                )
            seen[folded] = category
            clean.append(term)
        ordered[category] = clean
    return ordered


def render(categories: dict[str, list[str]]) -> str:
    """The artifact text: header comment, then terms ordered by category then
    priority. Deterministic — the same seed always renders the same bytes."""
    lines = list(_HEADER.splitlines())
    for category in CATEGORY_ORDER:
        terms = categories.get(category, [])
        if not terms:
            continue
        lines.append(f"# {category}")
        lines.extend(terms)
    return "\n".join(lines) + "\n"


def reseed(seed_path: Path | None = None, artifact_path: Path | None = None) -> str:
    """Validate the seed and (re)write the artifact. Returns the rendered text.

    Path args default to the module globals resolved at CALL time (not def
    time), so tests can repoint them."""
    text = render(load_seed(seed_path or SEED_PATH))
    artifact_path = artifact_path or ARTIFACT_PATH
    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    artifact_path.write_text(text, encoding="utf-8")
    return text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--check",
        action="store_true",
        help="validate the seed and verify the artifact is fresh; exit 1 if stale",
    )
    args = parser.parse_args(argv)
    try:
        categories = load_seed(SEED_PATH)  # globals resolved at call time, so
        text = render(categories)  # tests can repoint the paths
    except SeedError as e:
        print(f"reseed_lexicon: seed invalid — {e}", file=sys.stderr)
        return 2

    current = (
        ARTIFACT_PATH.read_text(encoding="utf-8") if ARTIFACT_PATH.exists() else None
    )
    if args.check:
        if current == text:
            print(f"reseed_lexicon: OK — {ARTIFACT_PATH} is fresh")
            return 0
        print(
            f"reseed_lexicon: STALE — {ARTIFACT_PATH} differs from the seed.\n"
            "Run: python scripts/reseed_lexicon.py",
            file=sys.stderr,
        )
        return 1

    n = sum(len(terms) for terms in categories.values())
    reseed(SEED_PATH, ARTIFACT_PATH)
    print(f"reseed_lexicon: wrote {n} terms → {ARTIFACT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
