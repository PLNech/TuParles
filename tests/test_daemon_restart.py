"""Restarting the daemon in place — including from the macOS .app bundle,
whose embedded-Python stub leaves sys.argv[0] empty."""

import pytest

# daemon.py imports Qt at module load; skip where PySide6 is absent.
pytest.importorskip("PySide6")

from tuparles import daemon as daemon_mod

BUNDLE_EXE = "/Applications/TuParles.app/Contents/MacOS/TuParles"


class _Recorder:
    def __init__(self, recording=False):
        self.recording = recording


def _patch_execv(monkeypatch):
    calls = []

    def fake_execv(path, argv):
        calls.append((path, list(argv)))

    monkeypatch.setattr(daemon_mod.os, "execv", fake_execv)
    return calls


def test_restart_keeps_cli_argv0(monkeypatch):
    calls = _patch_execv(monkeypatch)
    monkeypatch.setattr(daemon_mod.sys, "argv", ["/usr/local/bin/tuparles", "--debug"])
    daemon_mod._restart_daemon(_Recorder())
    assert calls == [
        ("/usr/local/bin/tuparles", ["/usr/local/bin/tuparles", "--debug"])
    ]


def test_restart_bundle_empty_argv0_resolves_the_bundle_executable(monkeypatch):
    calls = _patch_execv(monkeypatch)
    monkeypatch.setattr(daemon_mod.sys, "argv", [""])
    monkeypatch.setattr(daemon_mod, "_macos_executable_path", lambda: BUNDLE_EXE)
    daemon_mod._restart_daemon(_Recorder())
    assert calls == [(BUNDLE_EXE, [BUNDLE_EXE])]
    path, argv = calls[0]
    assert path and argv[0]  # execv requires a non-empty argv[0]


def test_restart_bundle_keeps_extra_args(monkeypatch):
    calls = _patch_execv(monkeypatch)
    monkeypatch.setattr(daemon_mod.sys, "argv", ["", "--debug"])
    monkeypatch.setattr(daemon_mod, "_macos_executable_path", lambda: BUNDLE_EXE)
    daemon_mod._restart_daemon(_Recorder())
    assert calls == [(BUNDLE_EXE, [BUNDLE_EXE, "--debug"])]


def test_restart_empty_argv_list_also_resolves(monkeypatch):
    calls = _patch_execv(monkeypatch)
    monkeypatch.setattr(daemon_mod.sys, "argv", [])
    monkeypatch.setattr(daemon_mod, "_macos_executable_path", lambda: BUNDLE_EXE)
    daemon_mod._restart_daemon(_Recorder())
    assert calls == [(BUNDLE_EXE, [BUNDLE_EXE])]


def test_restart_falls_back_to_sys_executable(monkeypatch):
    calls = _patch_execv(monkeypatch)
    monkeypatch.setattr(daemon_mod.sys, "argv", [""])
    monkeypatch.setattr(daemon_mod, "_macos_executable_path", lambda: "")
    monkeypatch.setattr(daemon_mod.sys, "executable", "/opt/tuparles/python")
    daemon_mod._restart_daemon(_Recorder())
    assert calls == [("/opt/tuparles/python", ["/opt/tuparles/python"])]


def test_restart_without_executable_logs_and_does_not_raise(monkeypatch, capsys):
    calls = _patch_execv(monkeypatch)
    monkeypatch.setattr(daemon_mod.sys, "argv", [""])
    monkeypatch.setattr(daemon_mod, "_macos_executable_path", lambda: "")
    monkeypatch.setattr(daemon_mod.sys, "executable", "")
    daemon_mod._restart_daemon(_Recorder())
    assert calls == []
    out = capsys.readouterr().out
    assert "Redémarrage impossible" in out
    assert "chemin de l'exécutable introuvable" in out


def test_restart_is_skipped_while_recording(monkeypatch):
    calls = _patch_execv(monkeypatch)
    monkeypatch.setattr(daemon_mod.sys, "argv", ["tuparles"])
    daemon_mod._restart_daemon(_Recorder(recording=True))
    assert calls == []
