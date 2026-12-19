"""Dead-mic detection: say WHAT is wrong instead of "je n'ai pas bien saisi".

A mic that delivers digital silence looks, to the app, exactly like a user who
mumbled: the take decodes to '' and lands in the generic miss path. The bubble
even stays blue and animated, because the stream opens fine — it is the *signal*
that is dead. The field case (2026-12-18, XPS24): the soundwire card sat on the
`pro-audio` profile, whose raw nodes read all-zero PCM; the HiFi profile was one
`pactl set-card-profile` away, and nothing told the user.

Two independent layers, both degrade quietly:

- **Signal** (`assess`): peak/RMS of the take we already hold. Pure numpy; works
  on every platform. Digital zero (peak ≤ 2 LSB) is a dead path, never a quiet
  room — a live mic's own noise floor sits tens of LSB above that.
- **Server state** (`diagnose`): the PipeWire/Pulse default source — muted,
  volume at 0, unplugged port, card on `pro-audio`/`off` — each with the exact
  command that fixes it. Linux + pactl only; elsewhere it returns no hints and
  the signal verdict still speaks.

We only *name* the fix; we never run it. Moving a user's audio profile behind
their back is the kind of helpfulness that deserves its own toggle.
"""

from dataclasses import dataclass

import numpy as np

from tuparles import pulse

# int16 LSBs. A powered mic in a silent room still reads tens of LSB of
# self-noise (field: peak 66-70); ≤2 means the path delivers zeros.
DEAD_PEAK = 2
# Below ~-42 dBFS peak a whole take is not speech at any distance a user would
# dictate from; the usual cause is input gain at the floor or a far-field array.
FAINT_PEAK = 400

_PROFILE_SKIP = {"off", "pro-audio"}


@dataclass(frozen=True)
class Signal:
    peak: int
    rms: float
    verdict: str  # "empty" | "dead" | "faint" | "ok"


@dataclass(frozen=True)
class Hint:
    code: str
    text: str
    fix: str | None = None  # a shell command the user can paste, never auto-run


def assess(audio: np.ndarray) -> Signal:
    """Classify one take by its signal alone."""
    if audio.size == 0:
        return Signal(0, 0.0, "empty")
    a = audio.astype(np.float32)
    peak = int(np.abs(a).max())
    rms = float(np.sqrt(np.mean(a**2)))
    if peak <= DEAD_PEAK:
        return Signal(peak, rms, "dead")
    if peak < FAINT_PEAK:
        return Signal(peak, rms, "faint")
    return Signal(peak, rms, "ok")


def bubble_message(signal: Signal) -> str | None:
    """Short, blame-free copy for the bubble; None = the signal looks fine, so
    the miss was the decoder's and the generic message stays."""
    if signal.verdict == "empty":
        return "Aucun son capté — micro (tuparles doctor)"
    if signal.verdict == "dead":
        return "Micro muet : aucun signal (tuparles doctor)"
    if signal.verdict == "faint":
        return "Micro presque muet — monte le gain (tuparles doctor)"
    return None


def _max_percent(volume: dict) -> int | None:
    pcts = []
    for chan in (volume or {}).values():
        try:
            pcts.append(int(str(chan.get("value_percent", "")).rstrip("%")))
        except (ValueError, AttributeError):
            continue
    return max(pcts) if pcts else None


def diagnose_sources(
    sources: list[dict], cards: list[dict], default: str | None
) -> list[Hint]:
    """Why might the desktop's default mic be silent? Pure: pactl JSON in."""
    if not default:
        return [Hint("no-default", "Aucun micro par défaut côté système.")]
    src = next((s for s in sources if s.get("name") == default), None)
    if src is None:
        return [Hint("no-source", f"Le micro par défaut « {default} » n'existe plus.")]
    hints: list[Hint] = []
    if src.get("mute"):
        hints.append(
            Hint(
                "muted",
                "Le micro est coupé (mute).",
                f"pactl set-source-mute {default} 0",
            )
        )
    pct = _max_percent(src.get("volume") or {})
    if pct == 0:
        hints.append(
            Hint(
                "volume-zero",
                "Le volume d'entrée est à 0 %.",
                f"pactl set-source-volume {default} 100%",
            )
        )
    port = src.get("active_port")
    for p in src.get("ports") or []:
        if p.get("name") == port and p.get("availability") == "not available":
            hints.append(
                Hint(
                    "port-unplugged",
                    f"Le port actif « {p.get('description') or port} » est débranché.",
                )
            )
    card_name = (src.get("properties") or {}).get("device.name")
    card = next((c for c in cards if c.get("name") == card_name), None)
    if card is not None and card.get("active_profile") in _PROFILE_SKIP:
        profiles = card.get("profiles") or {}
        better = [
            n
            for n, v in profiles.items()
            if n not in _PROFILE_SKIP and isinstance(v, dict) and v.get("available")
        ]
        if better:
            best = "HiFi" if "HiFi" in better else sorted(better)[0]
            hints.append(
                Hint(
                    "card-profile",
                    f"La carte son est en profil « {card['active_profile']} » : "
                    "ses entrées brutes lisent souvent du silence.",
                    f"pactl set-card-profile {card_name} {best}",
                )
            )
    return hints


def diagnose() -> list[Hint]:
    """Live version of `diagnose_sources`; [] when pactl isn't there to ask."""
    if not pulse.available():
        return []
    return diagnose_sources(
        pulse.query_json("sources"),
        pulse.query_json("cards"),
        pulse.default_source_name(),
    )


def probe(seconds: float = 1.5) -> Signal:
    """Open the mic for a moment and classify what arrives (doctor --listen)."""
    import time

    from tuparles.audio import Recorder

    rec = Recorder()
    rec.start()
    try:
        time.sleep(seconds)
    finally:
        audio = rec.stop()
    return assess(audio)
