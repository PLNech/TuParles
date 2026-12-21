"""Readiness: what this machine actually lets TuParles do, and how to fix it.

The 2026-12-21 macOS paste hunt showed that a capability being *present* is
not the same as being *usable*: System Settings showed Accessibility on while
TCC matched a stale cdhash, Quartz refused event posting, and the osascript
fallback failed with "not allowed to send keystrokes" — three layers all
reporting success until a take failed. A user running the app from the bundle
never saw the tray (Ice hid it) and had no terminal to read the log.

So probe the live state once, turn each real gap into a sentence that names
the consequence and the exact fix, and surface it where a human will see it:
a native notification, the bubble, the Dev page, and `tuparles doctor`.
"""

from __future__ import annotations

from dataclasses import dataclass

from tuparles import capability, permissions


@dataclass(frozen=True)
class Issue:
    key: str
    summary: str
    fix: str


def _macos_issues(
    caps: capability.Capabilities, grants: dict[str, bool]
) -> list[Issue]:
    issues: list[Issue] = []
    specs = (
        (
            permissions.ACCESSIBILITY_LABEL,
            "accessibility",
            "Collage automatique indisponible : autorisation Accessibilité manquante",
            "Réglages Système › Confidentialité › Accessibilité : active TuParles, "
            "puis relance.",
        ),
        (
            permissions.LISTEN_LABEL,
            "listen",
            "Raccourci clavier : Moniteur d'entrée manquant",
            "Réglages Système › Confidentialité › Moniteur d'entrée : active TuParles.",
        ),
        (
            permissions.MIC_LABEL,
            "mic",
            "Micro indisponible : autorisation manquante",
            "Réglages Système › Confidentialité › Microphone : active TuParles.",
        ),
    )
    for label, key, summary, fix in specs:
        if grants.get(label) is False:
            issues.append(Issue(key, summary, fix))

    # Capability probe can disagree with AXIsProcessTrusted (event posting is
    # a separate Quartz preflight). Report it even when AX looks granted.
    quartz = caps.tools.get("Quartz")
    if (
        grants.get(permissions.ACCESSIBILITY_LABEL) is not False
        and quartz is not None
        and quartz.present
        and "not authorized" in quartz.note
    ):
        issues.append(
            Issue(
                "event-posting",
                "macOS refuse l'envoi du collage (Quartz non autorisé)",
                "Active TuParles dans Confidentialité › Accessibilité, puis relance.",
            )
        )
    return issues


def _paste_fix(caps: capability.Capabilities) -> str:
    if caps.display_server == "wayland":
        return "Installe wl-clipboard et ydotool (paquet de ton compositeur)."
    return "Installe xsel et xdotool (paquet de ta distribution)."


def check(
    caps: capability.Capabilities | None = None,
    grants: dict[str, bool] | None = None,
) -> list[Issue]:
    """Every setup gap that breaks or degrades dictation right now.

    `caps` / `grants` are injectable so the logic is unit-tested without a
    desktop; production calls run the live probes.
    """
    if caps is None:
        caps = capability.probe()
    issues: list[Issue] = []
    if caps.display_server == "macos":
        if grants is None:
            grants = permissions.macos_grant_status()
        issues.extend(_macos_issues(caps, grants))

    paste = caps.chain("paste")
    if paste is not None and paste.resolved == paste.fallback:
        issues.append(
            Issue(
                "paste",
                "Collage automatique indisponible : le texte restera dans le presse-papiers",
                _paste_fix(caps),
            )
        )
    return issues


def describe(issues: list[Issue]) -> str:
    """One-line report for the boot log and Dev page."""
    if not issues:
        return "tout est prêt"
    return " ; ".join(f"{i.summary} → {i.fix}" for i in issues)


def notification_text(issues: list[Issue]) -> str:
    """Concise native-notification body: first issue + count of the rest."""
    first = issues[0]
    rest = f" (+{len(issues) - 1} autre)" if len(issues) > 1 else ""
    return f"{first.summary}{rest}. {first.fix}"


def bubble_text(issues: list[Issue]) -> str:
    """Short form for the bubble (one glance, no wall of text)."""
    first = issues[0]
    rest = f" (+{len(issues) - 1})" if len(issues) > 1 else ""
    return f"⚠ {first.summary}{rest}"
