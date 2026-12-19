"""`tuparles doctor`: the boot-script path extraction that catches the
moved-repo / rebuilt-venv breakage, and a smoke run of the full report.

Fake-free where possible — the report is read-only, so a real run is the
honest test. macOS-only checks degrade to warnings off-Mac, so the smoke
run passes on every platform the repo builds."""

import subprocess
from pathlib import Path

from tuparles.bootlog import LOG_FILE
from tuparles.doctor import boot_script_paths, run_doctor


def test_login_item_check_never_prompts(monkeypatch) -> None:
    """sfltool dumpbtm needs admin and raises a GUI authorisation dialog when
    run unprivileged — a read-only diagnostic must never do that (it hung a
    test suite behind a password prompt once). Only `sudo -n` is allowed:
    it fails immediately instead of asking."""
    from tuparles.doctor import _check_login_item

    calls = []
    monkeypatch.setattr(
        "tuparles.doctor.subprocess.run",
        lambda argv, *a, **kw: calls.append((argv, kw))
        or subprocess.CompletedProcess(argv, 1, stdout=""),
    )
    rows: list[tuple[str, str, str]] = []
    _check_login_item(rows)
    argv, kw = calls[0]
    assert argv[:2] == ["sudo", "-n"]
    assert "sfltool" in argv
    assert kw["stdin"] is subprocess.DEVNULL
    assert rows[0][0] == "?"  # no ticket → warning, not a failed install


def test_version_row_reports_the_running_code(monkeypatch) -> None:
    import importlib.metadata

    from tuparles.bugreport import app_version
    from tuparles.doctor import _check_version

    monkeypatch.setattr(importlib.metadata, "version", lambda _name: app_version())
    rows: list[tuple[str, str, str]] = []
    _check_version(rows)
    assert rows[0][2] == app_version()


def test_version_row_flags_stale_metadata(monkeypatch) -> None:
    # The 0.5.1 bug: dist-info lags behind the code. doctor must say so.
    import importlib.metadata

    from tuparles.doctor import _check_version

    monkeypatch.setattr(importlib.metadata, "version", lambda _name: "0.0.0")
    rows: list[tuple[str, str, str]] = []
    _check_version(rows)
    assert rows[0][0] == "?"
    assert "poetry install" in rows[0][2]


def test_locale_row_flags_a_non_utf8_environment(monkeypatch) -> None:
    # A bare/C locale is the mojibake setup: pbcopy decodes UTF-8 as Mac Roman.
    from tuparles.doctor import _check_locale

    for var in ("LC_ALL", "LC_CTYPE", "LANG"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("LC_ALL", "C")
    rows: list[tuple[str, str, str]] = []
    _check_locale(rows)
    assert rows[0][0] == "✗"


def test_locale_row_accepts_utf8(monkeypatch) -> None:
    from tuparles.doctor import _check_locale

    for var in ("LC_ALL", "LC_CTYPE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("LANG", "fr_FR.UTF-8")
    rows: list[tuple[str, str, str]] = []
    _check_locale(rows)
    assert rows[0][0] == "✓"
    assert rows[0][2] == "fr_FR.UTF-8"


_SAMPLE_BOOT = """import os
import sys
sys.path.insert(0, '/Users/me/Work/Perso/TuParles/packages/tuparles-core/src')
sys.path.insert(0, '/Users/me/Work/Perso/TuParles/packages/tuparles-desktop/src')
sys.path.insert(0, '/Users/me/Library/Caches/pypoetry/virtualenvs/venv-x-py3.13/lib/python3.13/site-packages')
sys.path.insert(0, '/opt/homebrew/Cellar/python@3.13/3.13.18/Frameworks/Python.framework/Versions/3.13/lib/python3.13/lib-dynload')
os.chdir(os.path.expanduser('~'))
from tuparles.cli import main
main()
"""


def test_boot_script_paths_extracts_insert_order() -> None:
    paths = boot_script_paths(_SAMPLE_BOOT)
    assert len(paths) == 4
    assert paths[0] == Path("/Users/me/Work/Perso/TuParles/packages/tuparles-core/src")
    assert paths[-1].name == "lib-dynload"


def test_boot_script_paths_on_real_bundle_boot_script() -> None:
    """The installed bundle, if present, must parse — the parser and the
    install script's heredoc must never drift apart."""
    bundle = Path("/Applications/TuParles.app/Contents/Resources/tuparles-boot.py")
    if not bundle.exists():
        return  # no bundle on this machine; nothing to drift against
    assert boot_script_paths(bundle), "install script stopped emitting sys.path lines"


def test_doctor_report_runs_and_exits_clean() -> None:
    import contextlib
    import io

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = run_doctor()
    out = buf.getvalue()
    assert "Diagnostic terminé" in out
    assert code in (0, 1)
    # The lock check always reports, on every platform.
    assert "daemon" in out or "instance" in out


def test_bootlog_path_is_the_macos_user_log() -> None:
    assert Path.home() / "Library" / "Logs" / "TuParles" / "daemon.log" == LOG_FILE
