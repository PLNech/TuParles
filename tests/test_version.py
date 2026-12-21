"""Structural versioning: `VERSION` is the one truth, every surface agrees.

The 0.5.1 bug (tray said v0.3.0 while running 0.5.0) was a version living in
as many places as the tooling reads it, with the last one to update being the
one the UI shows. These tests make drift a red suite on every CI cell, and the
release workflow runs the same check against the pushed tag.
"""

import importlib.util
import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load_version_script():
    spec = importlib.util.spec_from_file_location(
        "tuparles_version", ROOT / "scripts" / "version.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


version_script = _load_version_script()


def test_every_surface_agrees():
    assert version_script.check_all() == []


def test_checkout_tag_gate_matches_changelog_state():
    current = version_script.read_version()
    header = version_script._top_changelog_header()
    errors = version_script.check_all(tag=f"v{current}")
    if header.startswith("## Unreleased"):
        assert any("top CHANGELOG section" in error for error in errors)
    else:
        assert header.startswith(f"## {current}")
        assert errors == []


def test_cut_unreleased_header_makes_tag_valid(tmp_path, monkeypatch):
    current = version_script.read_version()
    source = version_script.CHANGELOG.read_text(encoding="utf-8")
    top = version_script._top_changelog_header()
    if not top.startswith("## Unreleased"):
        source = source.replace(top, "## Unreleased — dictation latency", 1)
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(source, encoding="utf-8")
    monkeypatch.setattr(version_script, "CHANGELOG", changelog)

    uncut = version_script.check_all(tag=f"v{current}")
    assert any("top CHANGELOG section" in error for error in uncut)
    version_script._cut_changelog(current)
    assert version_script._top_changelog_header().startswith(f"## {current} — ")
    assert version_script.check_all(tag=f"v{current}") == []


def test_a_wrong_tag_is_refused():
    errors = version_script.check_all(tag="v0.0.0")
    assert any("tag v0.0.0" in error for error in errors)


def test_semver_validation():
    for good in ("0.6.0", "1.0.0", "10.20.30", "1.2.3-rc.1", "1.2.3+build.5"):
        assert version_script.validate_semver(good) == good
    for bad in ("0.6", "v0.6.0", "0.6.0.1", "banana", "01.2.3"):
        with pytest.raises(version_script.VersionError):
            version_script.validate_semver(bad)


@pytest.mark.parametrize(
    "current,part,expected",
    [
        ("0.6.0", "major", "1.0.0"),
        ("0.6.0", "minor", "0.7.0"),
        ("0.6.0", "patch", "0.6.1"),
        ("1.2.3", "patch", "1.2.4"),
    ],
)
def test_next_version(current, part, expected):
    assert version_script.next_version(current, part) == expected


def test_tray_reads_the_running_code_not_stale_metadata():
    # app_version() prefers the packaged VERSION next to the module, so a
    # stale dist-info (the 0.5.1 bug) cannot make the tray lie.
    from tuparles import bugreport

    assert bugreport.app_version() == version_script.read_version()


def test_install_script_substitutes_version_and_carries_no_copy():
    text = (ROOT / "scripts" / "install_macos_app.sh").read_text(encoding="utf-8")
    assert "<string>$VERSION</string>" in text
    assert not re.search(r"<string>\d+\.\d+\.\d+</string>", text)


def test_install_script_signs_the_finished_bundle_with_a_stable_requirement():
    """TCC keys adhoc grants to cdhash unless a designated requirement names
    the bundle identifier. Signing before Resources/Info.plist also broke the
    seal (`codesign --verify` failed), and the stale cdhash entry made paste
    fail with Accessibility already toggled on."""
    text = (ROOT / "scripts" / "install_macos_app.sh").read_text(encoding="utf-8")
    sign = text.index("codesign --force --sign -")
    assert sign > text.index('cat > "$APP/Contents/Info.plist"')
    assert sign > text.index('"$RES/tuparles.icns"')
    assert '--requirements \'=designated => identifier "pl.nech.tuparles"\'' in text
    assert "codesign --verify --deep --strict" in text


def test_the_packaged_version_ships_in_the_wheel():
    data = tomllib.loads(
        (ROOT / "packages" / "tuparles-desktop" / "pyproject.toml").read_text(
            encoding="utf-8"
        )
    )
    includes = data["tool"]["poetry"].get("include", [])
    assert any(entry.get("path") == "src/tuparles/VERSION" for entry in includes), (
        "the packaged VERSION must ship, or a wheel falls back to metadata"
    )
