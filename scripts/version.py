#!/usr/bin/env python3
"""One version, every surface, checked — never remembered.

A version lives in as many places as your tooling reads it from. Ours has
been read from two `pyproject.toml`s, `poetry.lock`'s path-dependency
entries, the macOS bundle's `Info.plist`, the packaged data the app displays,
and the CHANGELOG header the release notes are cut from. The 0.5.1 bug — the
tray said v0.3.0 while running 0.5.0 — was one of those surfaces lagging,
silently, for two releases.

So: `VERSION` at the repo root is the single source of truth. `set`/`bump`
writes every surface from it; `check` proves they all agree. A pytest pin runs
`check` in CI, and the release workflow runs `check --tag` before publishing,
so a tag that does not match the code cannot ship.

Usage (run under the project interpreter — it needs 3.11+ for tomllib):
    poetry run python scripts/version.py get
    poetry run python scripts/version.py check [--tag vX.Y.Z]
    poetry run python scripts/version.py set X.Y.Z [--no-lock]
    poetry run python scripts/version.py bump {major,minor,patch} [--no-lock]

`bump` also cuts the top `## Unreleased — <title>` CHANGELOG section to
`## X.Y.Z — YYYY-MM-DD · <title>`, which is what the release notes read.

Run `poetry install` after a bump: it re-stamps the installed dist-info from
the refreshed lock. The app itself reads the packaged VERSION file, so the
tray tells the truth even before that.
"""

from __future__ import annotations

import datetime as dt
import re
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION_FILE = ROOT / "VERSION"
CHANGELOG = ROOT / "CHANGELOG.md"
LOCK = ROOT / "poetry.lock"
PACKAGED_VERSION = (
    ROOT / "packages" / "tuparles-desktop" / "src" / "tuparles" / "VERSION"
)
PYPROJECTS = (
    ROOT / "packages" / "tuparles-core" / "pyproject.toml",
    ROOT / "packages" / "tuparles-desktop" / "pyproject.toml",
)
INSTALL_MACOS = ROOT / "scripts" / "install_macos_app.sh"

# Semantic Versioning 2.0.0 (a prerelease/build suffix is valid, just not
# something we ship today).
_SEMVER = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$"
)
_VERSION_LINE = re.compile(r'(?m)^version\s*=\s*"[^"]*"')


class VersionError(Exception):
    """A drift or an invalid input — always actionable, never a traceback."""


def read_version() -> str:
    try:
        return VERSION_FILE.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise VersionError(f"cannot read {VERSION_FILE}: {exc}") from exc


def validate_semver(value: str) -> str:
    if not _SEMVER.match(value):
        raise VersionError(f"{value!r} is not a SemVer (expected X.Y.Z)")
    return value


def next_version(current: str, part: str) -> str:
    """SemVer bump: breaking/minor/patch → the next X.Y.Z."""
    validate_semver(current)
    major, minor, patch = (int(n) for n in current.split("-", 1)[0].split(".")[:3])
    if part == "major":
        return f"{major + 1}.0.0"
    if part == "minor":
        return f"{major}.{minor + 1}.0"
    if part == "patch":
        return f"{major}.{minor}.{patch + 1}"
    raise VersionError(f"unknown bump {part!r} (major, minor or patch)")


def _pyproject_version(path: Path) -> str:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    return data["tool"]["poetry"]["version"]


def _lock_versions() -> dict[str, str]:
    if not LOCK.exists():
        raise VersionError(f"missing {LOCK} — run `poetry lock`")
    data = tomllib.loads(LOCK.read_text(encoding="utf-8"))
    found: dict[str, str] = {}
    for pkg in data.get("package", []):
        if pkg.get("name", "").startswith("tuparles"):
            found[pkg["name"]] = pkg["version"]
    return found


def _top_changelog_header() -> str:
    for line in CHANGELOG.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            return line
    return ""


def check_all(tag: str | None = None) -> list[str]:
    """Every surface must agree. Returns human-readable errors (empty = clean)."""
    errors: list[str] = []
    try:
        version = validate_semver(read_version())
    except VersionError as exc:
        return [str(exc)]

    for pyproject in PYPROJECTS:
        try:
            declared = _pyproject_version(pyproject)
        except (OSError, KeyError, tomllib.TOMLDecodeError) as exc:
            errors.append(f"{pyproject.relative_to(ROOT)}: {exc}")
            continue
        if declared != version:
            errors.append(
                f"{pyproject.relative_to(ROOT)}: {declared} ≠ VERSION {version}"
            )

    try:
        packaged = PACKAGED_VERSION.read_text(encoding="utf-8").strip()
    except OSError as exc:
        errors.append(f"{PACKAGED_VERSION.relative_to(ROOT)}: {exc}")
    else:
        if packaged != version:
            errors.append(
                f"{PACKAGED_VERSION.relative_to(ROOT)}: {packaged} ≠ VERSION {version}"
            )

    try:
        locked = _lock_versions()
    except (VersionError, tomllib.TOMLDecodeError) as exc:
        errors.append(str(exc))
    else:
        for name, locked_version in locked.items():
            if locked_version != version:
                errors.append(
                    f"poetry.lock: {name} {locked_version} ≠ VERSION {version} "
                    f"(run `poetry lock`)"
                )

    install = INSTALL_MACOS.read_text(encoding="utf-8")
    # The bundle must ask the repo for its version, never carry its own copy.
    if "<string>$VERSION</string>" not in install:
        errors.append(
            "scripts/install_macos_app.sh: Info.plist does not substitute $VERSION"
        )
    if re.search(r"<string>\d+\.\d+\.\d+</string>", install):
        errors.append("scripts/install_macos_app.sh: hardcoded semver in Info.plist")

    if tag is not None:
        expected = f"v{version}"
        if tag != expected:
            errors.append(f"tag {tag} ≠ vVERSION ({expected})")
        header = _top_changelog_header()
        if not header.startswith(f"## {version}"):
            errors.append(
                f"top CHANGELOG section is {header!r}, expected '## {version} …' "
                f"(rename '## Unreleased' before tagging)"
            )
    return errors


def _write_version_everywhere(version: str) -> None:
    VERSION_FILE.write_text(f"{version}\n", encoding="utf-8")
    PACKAGED_VERSION.write_text(f"{version}\n", encoding="utf-8")
    for pyproject in PYPROJECTS:
        text = pyproject.read_text(encoding="utf-8")
        updated, count = _VERSION_LINE.subn(f'version = "{version}"', text, count=1)
        if count != 1:
            raise VersionError(f"{pyproject}: no top-level version line found")
        pyproject.write_text(updated, encoding="utf-8")


def _cut_changelog(version: str) -> None:
    """Rename the top `## Unreleased — <title>` to the release header."""
    lines = CHANGELOG.read_text(encoding="utf-8").splitlines(keepends=True)
    for index, line in enumerate(lines):
        if not line.startswith("## "):
            continue
        header = line.rstrip("\n")
        if not header.startswith("## Unreleased"):
            raise VersionError(
                f"top CHANGELOG section is {header!r}; expected '## Unreleased …'"
            )
        title = header[len("## Unreleased") :].strip(" \t—–-·")
        lines[index] = (
            f"## {version} — {dt.date.today().isoformat()}"
            f"{' · ' + title if title else ''}\n"
        )
        CHANGELOG.write_text("".join(lines), encoding="utf-8")
        return
    raise VersionError("CHANGELOG has no '## ' section")


def _lock(no_lock: bool) -> None:
    if no_lock:
        return
    subprocess.run(["poetry", "lock"], cwd=ROOT, check=True)


def set_version(version: str, no_lock: bool = False) -> None:
    validate_semver(version)
    _write_version_everywhere(version)
    _lock(no_lock)


def bump(part: str, no_lock: bool = False) -> str:
    version = next_version(read_version(), part)
    _cut_changelog(version)
    _write_version_everywhere(version)
    _lock(no_lock)
    return version


def main(argv: list[str]) -> int:
    args = list(argv)
    if not args or args[0] in {"-h", "--help"}:
        print(__doc__.strip())
        return 0

    command, rest = args[0], args[1:]
    try:
        if command == "get":
            print(read_version())
            return 0

        if command == "check":
            tag = None
            if "--tag" in rest:
                position = rest.index("--tag")
                try:
                    tag = rest[position + 1]
                except IndexError:
                    raise VersionError("--tag needs a value") from None
            errors = check_all(tag=tag)
            if errors:
                print("version drift:", file=sys.stderr)
                for error in errors:
                    print(f"  ✗ {error}", file=sys.stderr)
                return 1
            print(f"✓ version {read_version()} is consistent everywhere")
            return 0

        no_lock = "--no-lock" in rest
        rest = [arg for arg in rest if arg != "--no-lock"]

        if command == "set":
            if len(rest) != 1:
                raise VersionError("set needs exactly one version, e.g. `set 0.6.1`")
            set_version(rest[0], no_lock=no_lock)
            print(f"version set to {rest[0]} — run `poetry install`")
            return 0

        if command == "bump":
            if len(rest) != 1:
                raise VersionError("bump needs major, minor or patch")
            version = bump(rest[0], no_lock=no_lock)
            print(f"released {version} — run `poetry install`, commit, tag v{version}")
            return 0

        raise VersionError(f"unknown command {command!r}")
    except VersionError as exc:
        print(f"version: {exc}", file=sys.stderr)
        return 2
    except subprocess.CalledProcessError as exc:
        print(f"version: `{' '.join(exc.cmd)}` failed", file=sys.stderr)
        return exc.returncode or 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
