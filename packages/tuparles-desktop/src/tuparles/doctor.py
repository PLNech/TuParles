"""`tuparles doctor` — the post-install test, runnable any time.

An install has more moving parts than "the app exists": the bundle's boot
script borrows paths from the repo and the venv (a moved checkout or a
rebuilt venv breaks a working-looking app), TCC keys its grants to the
exact binary (a rebuild silently resets them), and a headless boot failure
leaves only the boot log as a witness. Each of those cost a debugging
session that this command would have shortened to one run.

Read-only by construction: nothing here mutates state, so it is safe to
run while the daemon is up (the lock check just reports the holder) and
safe to run repeatedly.
"""

import plistlib
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

_OK, _BAD, _WARN = "✓", "✗", "?"

# sys.path.insert(0, '<path>') lines the install script bakes into the
# bundle's boot script. A stale path here is the classic "app won't start
# and nothing explains why": the repo moved, the venv was rebuilt.
_BOOT_PATH_RE = re.compile(r"""sys\.path\.insert\(\s*0,\s*['"]([^'"]+)['"]\s*\)""")

_MAC_BUNDLE = Path("/Applications/TuParles.app")


def boot_script_paths(boot_py: str | Path) -> list[Path]:
    """The directories the bundle's boot script prepends to sys.path."""
    text = (
        Path(boot_py).read_text(encoding="utf-8", errors="replace")
        if isinstance(boot_py, Path)
        else boot_py
    )
    return [Path(p) for p in _BOOT_PATH_RE.findall(text)]


def _check_mic(rows: list[tuple[str, str, str]], listen: bool = False) -> None:
    """Is the default mic plausibly alive? Server state (mute, volume, card
    profile — pactl, read-only) always; a live 1.5 s level probe only on
    `--listen`, because it opens the mic."""
    from tuparles import micwatch, pulse

    if pulse.available():
        hints = micwatch.diagnose()
        for hint in hints:
            rows.append(
                (_BAD, "mic", hint.text + (f"  → {hint.fix}" if hint.fix else ""))
            )
        if not hints:
            rows.append(
                (_OK, "mic", "source par défaut saine (pas de mute, profil ok)")
            )
    if not listen:
        return
    print("Écoute 1,5 s du micro — parle un peu…")
    try:
        sig = micwatch.probe()
    except Exception as exc:  # no device, no PortAudio: a finding, not a crash
        rows.append((_WARN, "mic (écoute)", f"ouverture impossible : {exc}"[:160]))
        return
    detail = f"pic {sig.peak}, rms {sig.rms:.0f}"
    mark = {"ok": _OK, "faint": _WARN}.get(sig.verdict, _BAD)
    label = {
        "ok": "signal présent",
        "faint": "signal très faible — monte le gain",
        "dead": "silence numérique : le chemin audio ne livre rien",
        "empty": "aucun échantillon reçu",
    }[sig.verdict]
    rows.append((mark, "mic (écoute)", f"{label} ({detail})"))


def run_doctor(listen: bool = False) -> int:
    """Print the integrity report. Exit 0 = nothing structurally broken;
    1 = at least one ✗ (fix before trusting this install)."""
    rows: list[tuple[str, str, str]] = []  # (mark, subject, detail)

    if sys.platform == "darwin":
        _check_bundle(rows)
        _check_grants(rows)
        _check_login_item(rows)
        _check_crash_reports(rows)
        _check_boot_log(rows)
    _check_locale(rows)
    _check_version(rows)
    _check_instance_lock(rows)
    _check_mic(rows, listen=listen)

    for mark, subject, detail in rows:
        print(f" {mark}  {subject}{': ' + detail if detail else ''}")
    failed = any(mark == _BAD for mark, _, _ in rows)
    print("\nDiagnostic terminé — " + ("à réparer ↑" if failed else "install saine."))
    return 1 if failed else 0


def _check_bundle(rows: list[tuple[str, str, str]]) -> None:
    from tuparles.bugreport import app_version

    bundle = _MAC_BUNDLE
    if not bundle.exists():
        rows.append((_WARN, "bundle", f"{bundle} absent — running from a checkout?"))
        return
    rows.append((_OK, "bundle", str(bundle)))
    boot_py = bundle / "Contents" / "Resources" / "tuparles-boot.py"
    if not boot_py.exists():
        rows.append((_BAD, "boot script", f"missing {boot_py}"))
        return
    stale = [p for p in boot_script_paths(boot_py) if not p.exists()]
    if stale:
        for p in stale:
            # A missing sys.path entry is skipped by Python, so severity
            # depends on whose entry it is: a repo/venv path is load-bearing
            # (the moved-checkout breakage), an interpreter-internal one is
            # cosmetic (Homebrew ships no pythonXY.zip).
            load_bearing = "site-packages" in p.parts or "/src" in str(p)
            rows.append(
                (
                    _BAD if load_bearing else _WARN,
                    "boot path (moved or deleted)",
                    str(p),
                )
            )
    else:
        n = len(boot_script_paths(boot_py))
        rows.append((_OK, "boot paths", f"{n}/{n} exist"))
    try:
        plist = plistlib.loads((bundle / "Contents" / "Info.plist").read_bytes())
        bundle_ver = plist.get("CFBundleShortVersionString", "?")
        if bundle_ver == app_version():
            rows.append((_OK, "version", bundle_ver))
        else:
            rows.append(
                (
                    _WARN,
                    "version",
                    f"bundle {bundle_ver} ≠ code {app_version()} — reinstall to stamp",
                )
            )
    except OSError as exc:
        rows.append((_WARN, "version", f"Info.plist unreadable: {exc}"))
    _check_bundle_signature(rows, bundle)


def _check_bundle_signature(rows: list[tuple[str, str, str]], bundle: Path) -> None:
    """A bundle signed before its Resources/Info.plist exist fails
    `codesign --verify`; TCC then cannot match grants against it. Also check
    the designated requirement names the bundle id rather than a cdhash,
    which changes on every rebuild and silently orphans grants."""
    if shutil.which("codesign") is None:
        rows.append((_WARN, "signature", "codesign absent — cannot verify bundle"))
        return
    verify = subprocess.run(
        ["codesign", "--verify", "--deep", "--strict", str(bundle)],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    if verify.returncode == 0:
        rows.append((_OK, "signature", "valid on disk"))
    else:
        detail = " ".join((verify.stderr or verify.stdout).split())[:160]
        rows.append((_BAD, "signature", f"invalid — reinstall the bundle ({detail})"))
    req = subprocess.run(
        ["codesign", "-d", "-r", "-", str(bundle)],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    text = (req.stdout or "") + (req.stderr or "")
    if 'identifier "pl.nech.tuparles"' in text:
        rows.append((_OK, "TCC identity", "designated => identifier pl.nech.tuparles"))
    elif "cdhash" in text:
        rows.append(
            (
                _WARN,
                "TCC identity",
                "cdhash-only requirement — grants break on every rebuild; "
                "reinstall with scripts/install_macos_app.sh",
            )
        )


def _check_grants(rows: list[tuple[str, str, str]]) -> None:
    from tuparles import permissions

    if not permissions.running_in_app_bundle():
        rows.append(
            (
                _WARN,
                "grants",
                "probed for this CLI process, not TuParles.app (TCC keys grants "
                "to the requesting process) — use the app's Réglages › Dev "
                "diagnostic or Système › Confidentialité",
            )
        )
        return
    status = permissions.macos_grant_status()
    if not status:
        rows.append(
            (_WARN, "grants", "no macOS bindings — gate blind, assuming granted")
        )
        return
    for label, granted in status.items():
        rows.append(
            (
                _OK if granted else _BAD,
                "grants",
                f"{'granted' if granted else 'MISSING'} — {label}",
            )
        )


_LOGIN_ITEM_HINT = (
    "not probed — sfltool needs admin; cache a sudo ticket and rerun, or "
    "check Réglages → Général → Ouverture"
)


def _check_login_item(rows: list[tuple[str, str, str]]) -> None:
    """Best-effort: BTM registration is what makes the app launch at login.

    `sfltool dumpbtm` needs admin on recent macOS and raises an authorisation
    dialog when run unprivileged — a read-only diagnostic must not ask for a
    password (worse: it hangs a test suite or a script behind a GUI prompt).
    `sudo -n` never prompts: with a live sudo ticket it answers, otherwise it
    fails immediately and the row points at System Settings, where the truth
    is one click away."""
    try:
        out = subprocess.run(
            ["sudo", "-n", "sfltool", "dumpbtm"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            check=False,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        rows.append((_WARN, "login item", _LOGIN_ITEM_HINT))
        return
    if out.returncode != 0:
        rows.append((_WARN, "login item", _LOGIN_ITEM_HINT))
        return
    hit = (
        "TuParles" in out.stdout
        and "enabled" in out.stdout.split("TuParles", 1)[1][:400]
    )
    rows.append(
        (
            _OK if hit else _BAD,
            "login item",
            "registered & enabled" if hit else "not found in BackgroundTaskManagement",
        )
    )


def _check_crash_reports(rows: list[tuple[str, str, str]]) -> None:
    """TuParles .ips files younger than a week — old ones are history."""
    reports = Path.home() / "Library" / "Logs" / "DiagnosticReports"
    try:
        recent = [
            p
            for p in reports.glob("TuParles-*.ips")
            if time.time() - p.stat().st_mtime < 7 * 86400
        ]
    except OSError:
        recent = []
    if recent:
        for p in sorted(recent)[-3:]:
            # Evidence, not a live fault — the crash may predate the fix
            # already running. The daemon.log tail (above) tells whether the
            # current boots still die.
            rows.append((_WARN, "recent crash report", p.name))
    else:
        rows.append((_OK, "crash reports", "none in the last 7 days"))


def _check_boot_log(rows: list[tuple[str, str, str]]) -> None:
    from tuparles import bootlog

    if not bootlog.LOG_FILE.exists():
        rows.append((_OK, "boot log", "none yet — every launch so far had a terminal"))
        return
    tail = (
        bootlog.LOG_FILE.read_text(encoding="utf-8", errors="replace")
        .strip()
        .splitlines()
    )
    rows.append((_OK, "boot log", f"{bootlog.LOG_FILE} ({len(tail)} lines)"))
    boots = sum(1 for line in tail if line.startswith("===== boot"))
    rows.append((_OK, "headless boots on record", str(boots)))


def _check_locale(rows: list[tuple[str, str, str]]) -> None:
    """The locale the text-carrying children inherit.

    A GUI/launchd launch carries no LANG/LC_CTYPE, and macOS's C locale makes
    `pbcopy` decode UTF-8 as Mac Roman: every accented take pasted as
    `√†`/`√™`/`√¥`. The daemon forces UTF-8 at boot (locale_env), so this row
    reports the effective value — a bare C/POSIX here means the startup hook
    did not run, which is worth seeing before a demo rather than after a
    garbled paste. Read-only: it reports, it does not fix."""
    from tuparles import locale_env

    value = locale_env.effective_locale()
    if locale_env.is_utf8_locale(value):
        rows.append((_OK, "locale", value))
        return
    rows.append(
        (
            _BAD,
            "locale",
            f"{value or '(unset)'} — text children may mangle accents "
            f"(macOS pbcopy → Mac Roman); the daemon forces UTF-8 at boot",
        )
    )


def _check_version(rows: list[tuple[str, str, str]]) -> None:
    """The running code's version, and whether the installed metadata agrees.

    `app_version()` reads the packaged VERSION (the code that is executing);
    Poetry only re-stamps dist-info on `poetry lock` + `poetry install`, so a
    stale metadata number must be visible, not silently shown by the tray
    (the v0.3.0-while-running-0.5.0 bug). Read-only."""
    from tuparles.bugreport import app_version

    running = app_version()
    try:
        from importlib.metadata import version as dist_version

        installed = dist_version("tuparles")
    except Exception:
        installed = "?"
    if installed == "?" or installed == running:
        rows.append((_OK, "version", running))
        return
    rows.append(
        (
            _WARN,
            "version",
            f"{running} (installed metadata says {installed} — run poetry install)",
        )
    )


def _check_instance_lock(rows: list[tuple[str, str, str]]) -> None:
    """flock held = a daemon is running; report the holder, never block."""
    import os

    try:
        import fcntl
    except ImportError:  # Windows has no flock; the daemon doesn't run there
        rows.append((_WARN, "daemon", "instance lock not checkable on this platform"))
        return

    lock_path = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "tuparles.lock"
    try:
        # "a", not "w": the running daemon holds its flock on this inode —
        # probe without truncating out from under it.
        f = open(lock_path, "a")  # noqa: SIM115 — probe only, closed below
    except OSError as exc:
        rows.append((_WARN, "instance lock", f"unopenable: {exc}"))
        return
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(f, fcntl.LOCK_UN)
        rows.append((_OK, "daemon", "not running (lock free)"))
    except OSError:
        try:
            out = subprocess.run(
                ["lsof", "-Fp", str(lock_path)],
                capture_output=True,
                text=True,
                timeout=5,
            )
            pids = [
                line[1:] for line in out.stdout.splitlines() if line.startswith("p")
            ]
            detail = (
                f"held by pid {', '.join(pids)}" if pids else "held (holder unknown)"
            )
        except (OSError, subprocess.TimeoutExpired):
            detail = "held (holder unknown)"
        rows.append((_OK, "daemon", f"running — lock held ({detail})"))
    finally:
        f.close()
