"""CLI smoke tests — just enough to pin that a command wires up and prints
something sane. `diag` (#29) is the cross-env diagnostic users paste into bugs."""

import sys

from tuparles import cli, locale_env


def test_diag_prints_capability_and_environment(capsys):
    cli._diag()
    out = capsys.readouterr().out
    assert "capabilities:" in out  # the one-line report (verbose header)
    assert "### Environnement" in out  # the bug-report block follows
    assert "Capacités :" in out  # capability line rides inside the env block


def test_main_installs_the_utf8_child_locale(monkeypatch):
    """The startup hook: a GUI/launchd launch has no locale, and every text
    child (pbcopy first) would speak Mac Roman. main() must fix the process
    env before dispatching anything."""
    called = []
    monkeypatch.setattr(
        locale_env, "ensure_process_locale", lambda: called.append(True) or True
    )
    monkeypatch.setattr(sys, "argv", ["tuparles", "diag"])
    monkeypatch.setattr(cli, "_diag", lambda: None)
    cli.main()
    assert called
