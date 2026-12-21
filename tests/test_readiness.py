"""Readiness: the live setup probe that turns a TCC/capability gap into a
named consequence and an exact fix — the missing piece from the 2026-12-21
macOS paste hunt, where Accessibility looked on while every layer failed."""

from tuparles import permissions, readiness
from tuparles.capability import Capabilities, Chain, Layer, Tool


def _caps(server, *, chains=(), tools=None):
    return Capabilities(server, tools or {}, tuple(chains))


def _paste_chain(*layers, fallback="clipboard, manual paste"):
    return Chain("paste", tuple(layers), fallback=fallback)


_ALL_MAC_GRANTS = {
    permissions.LISTEN_LABEL: True,
    permissions.MIC_LABEL: True,
    permissions.ACCESSIBILITY_LABEL: True,
}


def test_missing_accessibility_names_the_consequence_and_fix():
    caps = _caps(
        "macos",
        chains=(_paste_chain(Layer("NSPasteboard+osascript", True)),),
        tools={"Quartz": Tool("Quartz", True, note="event posting not authorized")},
    )
    grants = dict(_ALL_MAC_GRANTS)
    grants[permissions.ACCESSIBILITY_LABEL] = False
    grants[permissions.LISTEN_LABEL] = False
    issues = readiness.check(caps=caps, grants=grants)
    keys = [i.key for i in issues]
    assert keys == ["accessibility", "listen"]  # Quartz note deduped once AX named
    assert "Collage automatique indisponible" in issues[0].summary
    assert "Accessibilité" in issues[0].fix
    body = readiness.notification_text(issues)
    assert "Collage automatique indisponible" in body
    assert "(+1 autre)" in body
    assert readiness.bubble_text(issues).startswith("⚠ ")


def test_quartz_refusal_is_reported_even_when_accessibility_reads_on():
    caps = _caps(
        "macos",
        chains=(_paste_chain(Layer("NSPasteboard+osascript", True)),),
        tools={"Quartz": Tool("Quartz", True, note="event posting not authorized")},
    )
    issues = readiness.check(caps=caps, grants=dict(_ALL_MAC_GRANTS))
    assert [i.key for i in issues] == ["event-posting"]
    assert "Quartz" in issues[0].summary


def test_linux_dead_paste_chain_names_the_missing_tool_stack():
    caps = _caps(
        "x11",
        chains=(
            _paste_chain(
                Layer("xsel+xdotool", False),
                fallback="clipboard, manual paste (type only if TUPARLES_ALLOW_TYPE_FALLBACK=1)",
            ),
        ),
    )
    issues = readiness.check(caps=caps)
    assert any(i.key == "paste" for i in issues)
    fix = next(i.fix for i in issues if i.key == "paste")
    assert "xsel" in fix and "xdotool" in fix


def test_wayland_dead_paste_chain_names_wayland_tools():
    caps = _caps(
        "wayland",
        chains=(_paste_chain(Layer("wl-copy+ydotool", False)),),
    )
    issues = readiness.check(caps=caps)
    fix = next(i.fix for i in issues if i.key == "paste")
    assert "wl-clipboard" in fix and "ydotool" in fix


def test_all_ready_has_no_issues_and_a_positive_describe():
    caps = _caps(
        "macos",
        chains=(_paste_chain(Layer("NSPasteboard+Quartz", True)),),
        tools={"Quartz": Tool("Quartz", True, note="event posting authorized")},
    )
    issues = readiness.check(caps=caps, grants=dict(_ALL_MAC_GRANTS))
    assert issues == []
    assert readiness.describe(issues) == "tout est prêt"
