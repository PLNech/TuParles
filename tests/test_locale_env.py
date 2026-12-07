"""The child-process locale: the accented-paste mojibake guard.

macOS launches a GUI app (Spotlight/Finder/login item) and a launchd daemon
with no LANG/LC_CTYPE. `pbcopy` then decodes its stdin with the C locale's
fallback charset — Mac Roman — so UTF-8 French pasted as `√†`/`√™`/`√¥`. A
terminal smoke test never saw it because the shell supplies a UTF-8 locale.

These tests pin the helper that prevents it, plus one real `pbcopy` round-trip
under a bare environment (macOS-only, runs on the macOS CI cell).
"""

import os
import subprocess
import sys

import pytest

from tuparles import locale_env


class TestUtf8Detection:
    @pytest.mark.parametrize(
        "value",
        ["en_US.UTF-8", "fr_FR.UTF-8", "C.UTF-8", "C.utf8", "UTF-8", "utf8"],
    )
    def test_utf8_names(self, value):
        assert locale_env.is_utf8_locale(value)

    @pytest.mark.parametrize(
        "value",
        ["C", "POSIX", "", None, "en_US.ISO8859-1", "fr_FR.ISO-8859-15", "C.ASCII"],
    )
    def test_non_utf8_names(self, value):
        assert not locale_env.is_utf8_locale(value)


class TestEffectiveLocale:
    def test_first_non_empty_wins(self):
        # setlocale precedence: LC_ALL, then the category, then LANG.
        assert (
            locale_env.effective_locale({"LC_ALL": "a", "LC_CTYPE": "b", "LANG": "c"})
            == "a"
        )
        assert locale_env.effective_locale({"LC_CTYPE": "b", "LANG": "c"}) == "b"
        assert locale_env.effective_locale({"LANG": "c"}) == "c"
        assert locale_env.effective_locale({}) == ""

    def test_empty_value_is_unset(self):
        assert (
            locale_env.effective_locale({"LC_ALL": "", "LANG": "en_US.UTF-8"})
            == "en_US.UTF-8"
        )


class TestUtf8Env:
    def test_bare_environment_gets_a_utf8_ctype(self):
        # The launchd/GUI case: nothing set at all.
        env = locale_env.utf8_env({})
        assert locale_env.is_utf8_locale(env["LC_CTYPE"])
        assert "LANG" not in env  # narrowest fix: charset only, nothing else
        assert "LC_ALL" not in env

    def test_existing_utf8_is_untouched(self):
        base = {"LANG": "fr_FR.UTF-8", "PATH": "/bin"}
        assert locale_env.utf8_env(base) == base

    def test_c_locale_lang_is_replaced(self):
        env = locale_env.utf8_env({"LANG": "C", "PATH": "/bin"})
        assert locale_env.is_utf8_locale(env["LANG"])
        assert env["PATH"] == "/bin"  # everything else carried through

    def test_lc_all_c_is_the_hammer_and_must_be_replaced(self):
        # LC_ALL beats LC_CTYPE: fixing LC_CTYPE under LC_ALL=C fixes nothing
        # (verified against the real pbcopy). So the effective var is the one.
        env = locale_env.utf8_env({"LC_ALL": "C", "LC_CTYPE": "en_US.UTF-8"})
        assert locale_env.is_utf8_locale(env["LC_ALL"])

    def test_effective_lc_ctype_is_replaced_not_lang(self):
        # LC_CTYPE=C overrides LANG=fr_FR.UTF-8 in C code; fixing LANG would
        # leave the child on the C charset — the subtle precedence bug.
        env = locale_env.utf8_env({"LC_CTYPE": "C", "LANG": "fr_FR.UTF-8"})
        assert locale_env.is_utf8_locale(env["LC_CTYPE"])
        assert env["LANG"] == "fr_FR.UTF-8"

    def test_does_not_mutate_its_input(self):
        base = {"LANG": "C"}
        locale_env.utf8_env(base)
        assert base == {"LANG": "C"}


class TestEnsureProcessLocale:
    def test_installs_and_is_idempotent(self, monkeypatch):
        for var in ("LC_ALL", "LC_CTYPE", "LANG"):
            monkeypatch.delenv(var, raising=False)
        assert locale_env.ensure_process_locale() is True
        assert locale_env.is_utf8_locale(locale_env.effective_locale())
        assert locale_env.ensure_process_locale() is False

    def test_leaves_a_utf8_process_locale_alone(self, monkeypatch):
        for var in ("LC_ALL", "LC_CTYPE"):
            monkeypatch.delenv(var, raising=False)
        monkeypatch.setenv("LANG", "en_US.UTF-8")
        before = dict(os.environ)
        assert locale_env.ensure_process_locale() is False
        assert dict(os.environ) == before


@pytest.mark.skipif(sys.platform != "darwin", reason="pbcopy/pbpaste are macOS-only")
class TestPbcopyRoundTrip:
    """The regression itself, against the real tool.

    Builds the env exactly as the daemon does from an EMPTY base — the
    launchd/GUI environment — pushes accented UTF-8 through `pbcopy` and reads
    it back. Without the env override the pasteboard holds Mac Roman (`√†` for
    `à`); with it, the text survives byte-for-byte. This is the test a terminal
    smoke test could not be: it strips the shell's locale first.

    The `find` pasteboard is used so the test never clobbers the user's
    clipboard.
    """

    SAMPLE = "à même, plutôt — c'était l'été : garçon, naïve, œuvre"

    def test_round_trip_under_a_bare_launchd_environment(self):
        env = locale_env.utf8_env({})
        subprocess.run(
            ["/usr/bin/pbcopy", "-pboard", "find"],
            input=self.SAMPLE.encode("utf-8"),
            env=env,
            check=True,
            timeout=10,
        )
        out = subprocess.run(
            ["/usr/bin/pbpaste", "-pboard", "find"],
            capture_output=True,
            env=env,
            check=True,
            timeout=10,
        ).stdout
        assert out.decode("utf-8") == self.SAMPLE
