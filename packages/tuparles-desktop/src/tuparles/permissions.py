"""First-launch macOS permission gate (TCC).

Rebuilding TuParles.app swaps the executable, and macOS TCC keys its grants
to that binary: every reinstall can silently reset "Moniteur d'entrée"
(Input Monitoring, what pynput needs to hear the chord) and Microphone.
So the daemon probes at every boot, not just the first. The probes are
cheap preflights; the system dialogs appear only when a grant is missing,
and a request blocks until the dialog is answered — run before the
hotkey listener starts, so a grant given on the spot is used immediately.

The chord is checked through CoreGraphics (listen access), the mic through
AVFoundation: the old CG mic symbols are gone from recent macOS, and
pyobjc's Quartz never bound them — hence the darwin-only
pyobjc-framework-AVFoundation dependency.
"""

import sys
import threading

# Labels the user sees, in the order Réglages Système lists the panes.
LISTEN_LABEL = "Moniteur d'entrée (le raccourci)"
MIC_LABEL = "Micro"
ACCESSIBILITY_LABEL = "Accessibilité (le collage auto)"
_LISTEN = LISTEN_LABEL
_MIC = MIC_LABEL
_AX = ACCESSIBILITY_LABEL

# Deep links to each grant's exact System Settings pane.
GRANT_PANES = {
    LISTEN_LABEL: (
        "x-apple.systempreferences:com.apple.preference.security?Privacy_ListenEvent"
    ),
    MIC_LABEL: (
        "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone"
    ),
    ACCESSIBILITY_LABEL: (
        "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
    ),
}


def running_in_app_bundle() -> bool:
    """Whether this process is the TuParles.app bundle, not a terminal CLI.

    TCC keys grants to the requesting process: `poetry run tuparles doctor`
    probes Terminal/Python's grants, not the bundle's, so diagnostics must
    label that distinction instead of reporting a false grant state.
    """
    if sys.platform != "darwin":
        return False
    try:
        from Foundation import NSBundle

        return NSBundle.mainBundle().bundleIdentifier() == "pl.nech.tuparles"
    except Exception:
        return False


# AVCaptureDevice.authorizationStatusForMediaType_: 3 = authorized,
# 2 = denied, 1 = restricted, 0 = not determined.
_AUTHORIZED, _NOT_DETERMINED = 3, 0


def missing_macos_permissions(prompt: bool = True) -> list[str]:
    """Labels of the grants TuParles is missing on this Mac.

    With `prompt`, missing grants trigger the system dialog. Empty list =
    all good (or not macOS, or bindings absent — the gate then assumes
    granted and never nags on a hunch; takes still self-report a dead mic
    with "Micro indisponible").
    """
    if sys.platform != "darwin":
        return []
    missing: list[str] = []
    if not _listen_granted(prompt):
        missing.append(_LISTEN)
    if not _mic_granted(prompt):
        missing.append(_MIC)
    if not _accessibility_granted():
        missing.append(_AX)
    return missing


def macos_grant_status() -> dict[str, bool]:
    """Silent state of each grant, keyed by the label Réglages Système uses.

    For the tray's Autorisations menu: never prompts, so the menu can be
    checked any time. Missing bindings read as granted (the gate's no-hunch
    rule). Empty dict off macOS — the caller hides the menu.
    """
    if sys.platform != "darwin":
        return {}
    return {
        _LISTEN: _listen_granted(prompt=False),
        _MIC: _mic_granted(prompt=False),
        _AX: _accessibility_granted(),
    }


def request_macos_permissions() -> list[str]:
    """User-triggered re-request: show every macOS prompt that can still
    appear, then report what remains missing.

    A grant the user previously denied does not re-prompt (macOS records the
    Deny). The caller lands them on the matching System Settings pane when
    something stays missing, so a reflex Deny stays recoverable from the tray.
    """
    if sys.platform != "darwin":
        return []
    missing: list[str] = []
    if not _listen_granted(prompt=True):
        missing.append(_LISTEN)
    if not _mic_granted(prompt=True):
        missing.append(_MIC)
    if not _accessibility_granted(prompt=True):
        missing.append(_AX)
    return missing


def _accessibility_granted(prompt: bool = False) -> bool:
    """AX preflight. Silent by default (a boot prompt would nag every launch);
    `prompt=True` is the explicit tray action: show the system dialog and
    return the live state."""
    try:
        from ApplicationServices import (
            AXIsProcessTrustedWithOptions,
            kAXTrustedCheckOptionPrompt,
        )
        from Foundation import NSDictionary
    except ImportError:
        return True
    # A bare Python dict is not bridged to CFDictionaryRef: under a
    # terminal the trusted short-circuit never reads the options, but
    # launched by launchd the call dereferences the raw PyObject and
    # segfaults. A toll-free-bridged NSDictionary is a real CFDictionary.
    options = NSDictionary.dictionaryWithObject_forKey_(
        bool(prompt), kAXTrustedCheckOptionPrompt
    )
    return bool(AXIsProcessTrustedWithOptions(options))


def _listen_granted(prompt: bool) -> bool:
    try:
        from Quartz import CGPreflightListenEventAccess, CGRequestListenEventAccess
    except ImportError:
        return True  # no bindings: assume good rather than nag on a hunch
    if CGPreflightListenEventAccess():
        return True
    if prompt:
        CGRequestListenEventAccess()  # the system dialog; blocks until answered
    return CGPreflightListenEventAccess()


def _mic_granted(prompt: bool) -> bool:
    try:
        from AVFoundation import AVCaptureDevice, AVMediaTypeAudio
    except ImportError:
        return True
    status = AVCaptureDevice.authorizationStatusForMediaType_(AVMediaTypeAudio)
    if status == _AUTHORIZED:
        return True
    if status != _NOT_DETERMINED:
        return False  # denied or restricted: the user said no, don't re-ask
    if not prompt:
        return False
    done = threading.Event()
    granted: list[bool] = []

    def _answered(ok: bool) -> None:
        granted.append(ok)
        done.set()

    # requestAccess is asynchronous (private queue); block the boot until
    # the dialog is answered so the gate stays an honest gate.
    AVCaptureDevice.requestAccessForMediaType_completionHandler_(
        AVMediaTypeAudio, _answered
    )
    done.wait(timeout=120)
    return bool(granted and granted[0])
