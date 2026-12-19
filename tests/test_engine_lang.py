from types import SimpleNamespace

import numpy as np

from tuparles import engine
from tuparles.engine import decode_language_opts, locked_language


def test_batched_decode_can_consume_vad_options_on_every_take(monkeypatch):
    seen = []

    def decode(pcm, *, vad_parameters, **kwargs):
        seen.append(vad_parameters.pop("max_speech_duration_s"))
        return [], SimpleNamespace()

    gpu = engine.GpuEngine.__new__(engine.GpuEngine)
    gpu._batched = SimpleNamespace(transcribe=decode)
    monkeypatch.setattr(engine, "_vocab_prompt", lambda: None)
    for _ in range(2):
        gpu.transcribe(np.zeros(16_000, dtype=np.int16))
    assert seen == [30, 30]


class TestDecodeLanguageOpts:
    def test_none_selected_auto_detect_once(self):
        assert decode_language_opts([]) == (None, False)

    def test_one_selected_is_forced(self):
        assert decode_language_opts(["fr"]) == ("fr", False)

    def test_two_selected_enables_code_switching(self):
        # The whole point: detect per segment, don't force one language.
        assert decode_language_opts(["en", "fr"]) == (None, True)

    def test_many_selected_still_multilingual(self):
        assert decode_language_opts(["en", "fr", "es", "it"]) == (None, True)


class TestLockedLanguage:
    """The language_lock setting: a structural interlock (2026-11-13 flip
    forensics), honoured only inside the user's selected languages."""

    def _settings(self, monkeypatch, values):
        monkeypatch.setattr(engine.settings, "get", lambda key: values.get(key))

    def test_default_empty_is_auto(self, monkeypatch):
        self._settings(monkeypatch, {"language_lock": "", "languages": ["fr", "en"]})
        assert locked_language() is None

    def test_lock_inside_selection_is_returned(self, monkeypatch):
        self._settings(monkeypatch, {"language_lock": "en", "languages": ["fr", "en"]})
        assert locked_language() == "en"

    def test_lock_outside_selection_is_ignored_not_obeyed(self, monkeypatch):
        self._settings(monkeypatch, {"language_lock": "de", "languages": ["fr", "en"]})
        assert locked_language() is None

    def test_lock_is_normalised(self, monkeypatch):
        self._settings(
            monkeypatch, {"language_lock": " EN ", "languages": ["fr", "en"]}
        )
        assert locked_language() == "en"

    def test_lock_without_selection_is_ignored(self, monkeypatch):
        # Empty selection → nothing authorises the lock: strict reading, ignored.
        self._settings(monkeypatch, {"language_lock": "fr", "languages": []})
        assert locked_language() is None
