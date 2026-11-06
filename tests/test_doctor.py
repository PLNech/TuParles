"""`tuparles doctor`: the boot-script path extraction that catches the
moved-repo / rebuilt-venv breakage, and a smoke run of the full report.

Fake-free where possible — the report is read-only, so a real run is the
honest test. macOS-only checks degrade to warnings off-Mac, so the smoke
run passes on every platform the repo builds."""

from pathlib import Path

from tuparles.bootlog import LOG_FILE
from tuparles.doctor import boot_script_paths, run_doctor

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
    assert paths[0] == Path(
        "/Users/me/Work/Perso/TuParles/packages/tuparles-core/src"
    )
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
