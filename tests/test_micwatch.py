"""Dead-mic detection: the signal verdict, the server-state hints, and the
doctor row. Fixtures mirror the real `pactl -f json` shapes captured on the
XPS24 soundwire card (profile stuck on pro-audio → all-zero PCM)."""

import numpy as np

from tuparles import micwatch

SRC = "alsa_input.pci-0000_00_1f.3-platform-sof_sdw.pro-input-4"
CARD = "alsa_card.pci-0000_00_1f.3-platform-sof_sdw"


def _source(**over) -> dict:
    src = {
        "name": SRC,
        "mute": False,
        "volume": {"front-left": {"value_percent": "100%"}},
        "active_port": "[In] Mic",
        "ports": [{"name": "[In] Mic", "availability": "availability unknown"}],
        "properties": {"device.name": CARD},
    }
    src.update(over)
    return src


def _card(profile="HiFi", **profiles) -> dict:
    avail = {"off": {"available": True}, "pro-audio": {"available": True}}
    avail.update({"HiFi": {"available": True}, **profiles})
    return {"name": CARD, "active_profile": profile, "profiles": avail}


def codes(hints) -> list[str]:
    return [h.code for h in hints]


def test_digital_zero_is_dead_not_quiet() -> None:
    sig = micwatch.assess(np.zeros(16000, dtype=np.int16))
    assert sig.verdict == "dead"
    assert micwatch.bubble_message(sig).startswith("Micro muet")


def test_a_noisy_but_live_mic_is_not_dead() -> None:
    rng = np.random.default_rng(0)
    noise = rng.integers(-60, 60, 16000).astype(np.int16)  # field: peak 66-70
    assert micwatch.assess(noise).verdict == "faint"  # alive, just no speech


def test_speech_level_is_ok_and_says_nothing() -> None:
    audio = (np.sin(np.linspace(0, 400, 16000)) * 6000).astype(np.int16)
    sig = micwatch.assess(audio)
    assert sig.verdict == "ok"
    assert micwatch.bubble_message(sig) is None  # decoder's miss: stay generic


def test_no_samples_at_all() -> None:
    sig = micwatch.assess(np.zeros(0, dtype=np.int16))
    assert sig.verdict == "empty"
    assert "Aucun son" in micwatch.bubble_message(sig)


def test_pro_audio_profile_names_the_fix() -> None:
    hints = micwatch.diagnose_sources([_source()], [_card("pro-audio")], SRC)
    assert codes(hints) == ["card-profile"]
    assert hints[0].fix == f"pactl set-card-profile {CARD} HiFi"


def test_healthy_state_has_no_hints() -> None:
    assert micwatch.diagnose_sources([_source()], [_card("HiFi")], SRC) == []


def test_mute_volume_and_unplugged_port_each_get_a_hint() -> None:
    src = _source(
        mute=True,
        volume={"front-left": {"value_percent": "0%"}},
        ports=[{"name": "[In] Mic", "availability": "not available"}],
    )
    hints = micwatch.diagnose_sources([src], [_card("HiFi")], SRC)
    assert codes(hints) == ["muted", "volume-zero", "port-unplugged"]
    assert hints[0].fix == f"pactl set-source-mute {SRC} 0"


def test_profile_hint_needs_a_better_profile_to_offer() -> None:
    card = {
        "name": CARD,
        "active_profile": "pro-audio",
        "profiles": {"off": {"available": True}, "pro-audio": {"available": True}},
    }
    assert micwatch.diagnose_sources([_source()], [card], SRC) == []


def test_missing_default_source() -> None:
    assert codes(micwatch.diagnose_sources([], [], None)) == ["no-default"]
    assert codes(micwatch.diagnose_sources([], [], "gone")) == ["no-source"]


def test_diagnose_degrades_without_pactl(monkeypatch) -> None:
    monkeypatch.setattr("tuparles.micwatch.pulse.available", lambda: False)
    assert micwatch.diagnose() == []


def test_doctor_mic_row_reports_hints_and_never_listens_by_default(monkeypatch) -> None:
    from tuparles.doctor import _check_mic

    monkeypatch.setattr("tuparles.pulse.available", lambda: True)
    monkeypatch.setattr(
        micwatch,
        "diagnose",
        lambda: micwatch.diagnose_sources([_source()], [_card("pro-audio")], SRC),
    )
    monkeypatch.setattr(micwatch, "probe", lambda *a, **k: 1 / 0)  # must not run
    rows: list[tuple[str, str, str]] = []
    _check_mic(rows)
    assert rows[0][0] == "✗" and "pro-audio" in rows[0][2]
    assert "pactl set-card-profile" in rows[0][2]


def test_doctor_listen_reports_dead_signal(monkeypatch) -> None:
    from tuparles.doctor import _check_mic

    monkeypatch.setattr("tuparles.pulse.available", lambda: False)
    monkeypatch.setattr(
        micwatch, "probe", lambda *a, **k: micwatch.Signal(0, 0.0, "dead")
    )
    rows: list[tuple[str, str, str]] = []
    _check_mic(rows, listen=True)
    assert rows[-1][0] == "✗" and "silence numérique" in rows[-1][2]
