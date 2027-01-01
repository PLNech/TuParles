"""MlxEngine and the Apple Silicon chooser, with the library faked.

The real Metal decode is a bench, not a unit test: it needs the weights and
the GPU. Here the contract is what the daemon sees — a Transcription, a
partial string, and load_engine picking MLX on a Mac that has the package.
The language surface (detection, sticky partials, per-segment flip validation)
is exercised through a fake `mlx_whisper.transcribe` MODULE — the real package
re-exports the transcribe *function* over the submodule's name, which is
exactly the trap that killed language detection (2026-11-13 forensics).
"""

import sys
import types

import numpy as np
import pytest

from tuparles import engine
from tuparles.engine import MlxEngine, _detect_window_starts, _words_from_mlx
from tuparles.transcription import Transcription


class _FakeMlx:
    """Stands in for mlx_whisper. Records the kwargs of the last transcribe."""

    def __init__(
        self,
        text="bonjour fan out",
        language="fr",
        segments=None,
        reencode=None,
        reencode_language=None,
    ):
        self.calls = []
        self._text = text
        self._language = language
        self._segments = segments
        # When a decode arrives with `reencode_language` forced (the flip
        # guard's re-encode pass), return `reencode` instead of the canned take.
        self._reencode = reencode
        self._reencode_language = reencode_language
        self.transcribe = self._transcribe
        self.audio = types.SimpleNamespace(
            N_SAMPLES=480000,
            N_FRAMES=3000,
            log_mel_spectrogram=lambda *a, **k: None,
            pad_or_trim=lambda *a, **k: None,
        )

    def _transcribe(self, audio, **kwargs):
        self.calls.append(kwargs)
        # The flip guard's re-encode pass is the one decode without
        # word_timestamps, forced to reencode_language.
        if self._reencode is not None and (
            "word_timestamps" not in kwargs
            and kwargs.get("language") == self._reencode_language
        ):
            return {
                "text": self._reencode,
                "language": self._reencode_language,
                "segments": [{"text": self._reencode, "words": []}],
            }
        segments = self._segments
        if segments is None:
            segments = [
                {
                    "text": self._text,
                    "start": 0.0,
                    "end": 1.0,
                    "words": [
                        {"word": "bonjour", "start": 0.0, "end": 0.4},
                        {
                            "word": "fan out",
                            "start": 0.5,
                            "end": 0.9,
                            "probability": 0.4,
                        },
                    ],
                }
            ]
        return {
            "text": self._text,
            # Real mlx-whisper echoes the language it was CONDITIONED on (the
            # `language` kwarg), falling back to its own detection when None.
            "language": kwargs.get("language") or self._language,
            "segments": segments,
        }


def _install_detector(monkeypatch, readings):
    """Register a fake mlx_whisper.transcribe MODULE whose model hands out the
    given per-call detection readings (the last one repeats). Returns it."""
    queue = list(readings) or [{}]

    def detect_language(_window):
        probs = queue.pop(0) if len(queue) > 1 else queue[0]
        return None, dict(probs)

    model = types.SimpleNamespace(
        dims=types.SimpleNamespace(n_mels=80),
        detect_language=detect_language,
        is_multilingual=True,
        num_languages=100,
    )
    module = types.SimpleNamespace(ModelHolder=types.SimpleNamespace(model=model))
    monkeypatch.setitem(sys.modules, "mlx_whisper.transcribe", module)
    return module


def _engine(monkeypatch, fake, readings=None):
    monkeypatch.setitem(sys.modules, "mlx_whisper", fake)
    monkeypatch.setattr(engine.settings, "get", lambda key: None)
    # Installed BEFORE construction: the engine binds the transcribe module at
    # __init__ (the same resolution the real mlx_whisper needs).
    _install_detector(monkeypatch, readings or [{}])  # no signal by default
    return MlxEngine(model="mlx-community/whisper-large-v3-turbo")


def test_final_returns_transcription(monkeypatch):
    fake = _FakeMlx()
    eng = _engine(monkeypatch, fake)
    # The constructor warms the model with one silent call.
    out = eng.transcribe(np.zeros(16_000, dtype=np.int16), context="prise précédente")
    assert isinstance(out, Transcription)
    assert out.text == "bonjour fan out"
    assert out.language == "fr"
    assert out.words[0].probability == 1.0  # no score → no dimming
    assert out.words[1].probability == pytest.approx(0.4)
    last = fake.calls[-1]
    assert eng.last_segments  # the file path reads these back
    assert last["word_timestamps"] is True
    assert last["temperature"] == 0.0
    assert "prise précédente" in last["initial_prompt"]


def test_known_language_decode_uses_supplied_language_without_voting(monkeypatch):
    fake = _FakeMlx(text="  bonjour fan out  ")
    eng = _engine(monkeypatch, fake)
    raw = np.zeros(16_000, dtype=np.int16)
    prepared = []

    def prepare(audio):
        assert audio is raw
        prepared.append(audio)
        return audio.astype(np.float32)

    monkeypatch.setattr(engine, "prepare_pcm", prepare)
    monkeypatch.setattr(engine, "_vocab_prompt", lambda: "vocabulaire")
    monkeypatch.setattr(eng, "_language", lambda *a, **k: pytest.fail("language vote"))
    monkeypatch.setattr(
        eng,
        "_validate_and_correct_segments",
        lambda *a: pytest.fail("segment validation"),
    )

    out = eng.decode_known_language(raw, "en")
    assert len(prepared) == 1
    assert len(fake.calls) == 2  # warmup and the one full-quality decode
    assert fake.calls[-1]["language"] == "en"
    assert fake.calls[-1]["word_timestamps"] is True
    assert fake.calls[-1]["initial_prompt"] == "vocabulaire"
    assert out.text == "bonjour fan out"
    assert out.language == "en"
    assert out.language_prob is None
    assert out.words[1].start == pytest.approx(0.5)
    assert out.words[1].probability == pytest.approx(0.4)


def test_partial_skips_word_timestamps(monkeypatch):
    fake = _FakeMlx(text="en cours")
    eng = _engine(monkeypatch, fake)
    monkeypatch.setattr(engine, "_vocab_prompt", lambda: None)
    assert eng.transcribe_partial(np.zeros(16_000, dtype=np.int16)) == "en cours"
    assert fake.calls[-1]["word_timestamps"] is False
    # Partials carry no previous-take context; only the standing lexicon
    # glossary (default-on since the lexicon sprint) may ride along.
    prompt = fake.calls[-1]["initial_prompt"]
    assert prompt is None or prompt.startswith("Glossaire")


def test_empty_audio_skips_the_model(monkeypatch):
    fake = _FakeMlx()
    eng = _engine(monkeypatch, fake)
    before = len(fake.calls)
    assert eng.transcribe(np.zeros(0, dtype=np.int16)) == Transcription("")
    assert eng.decode_known_language(
        np.zeros(0, dtype=np.int16), "fr"
    ) == Transcription("")
    assert eng.transcribe_partial(np.zeros(0, dtype=np.int16)) == ""
    assert len(fake.calls) == before


def test_words_without_text_are_dropped():
    words = _words_from_mlx([{"words": [{"word": ""}, {"word": "ok", "start": 1.0}]}])
    assert [w.text for w in words] == ["ok"]


# ── language: detection, sticky partials, the final's own vote ──────────────


def test_final_confident_detection_wins_over_sticky(monkeypatch):
    """The final decode owns its language: a confident whole-buffer detection
    beats the state noisy partials locked in (2026-11-13 forensics)."""
    fake = _FakeMlx(language="fr")
    eng = _engine(monkeypatch, fake, readings=[{"en": 0.9, "fr": 0.1}])
    eng._partial_lang.update("fr", 0.95)  # the partials locked the take French
    out = eng.transcribe(np.zeros(16_000, dtype=np.int16))
    assert fake.calls[-1]["language"] == "en"
    assert out.language == "en"
    assert out.language_prob == pytest.approx(0.9)


def test_final_borderline_contrary_vote_defers_to_sticky(monkeypatch):
    """A quiet take's whole-buffer vote must clear the switch bar to override
    the sticky lock: fr 0.66 over an English tail whose previews locked en at
    0.96 turned the last sentence into a French translation (2027-01-01)."""
    fake = _FakeMlx(language="en")
    eng = _engine(monkeypatch, fake, readings=[{"fr": 0.66, "en": 0.34}])
    eng._partial_lang.update("en", 0.96)
    out = eng.transcribe(np.zeros(16_000, dtype=np.int16))
    assert fake.calls[-1]["language"] == "en"
    assert out.language == "en"
    assert out.language_prob is None  # the tracker had no confident prob to report


def test_final_unconfident_detection_defers_to_sticky(monkeypatch):
    """Below the shared confidence floor one doubtful read is not a vote:
    the tracker's stickier pick conditions the final."""
    fake = _FakeMlx(language="fr")
    eng = _engine(monkeypatch, fake, readings=[{"en": 0.5, "fr": 0.3}])
    eng._partial_lang.update("fr", 0.95)
    out = eng.transcribe(np.zeros(16_000, dtype=np.int16))
    assert fake.calls[-1]["language"] == "fr"
    assert out.language == "fr"
    assert out.language_prob is None  # honest: no confident prob to report


def test_detection_window_sampling_covers_the_take():
    """One window for a short buffer; evenly spaced windows to the take's end
    for a long one, capped so a monologue can't cost unbounded encoder passes."""
    assert _detect_window_starts(16_000) == [0]
    starts = _detect_window_starts(160 * 16_000)
    assert len(starts) == 5
    assert starts[0] == 0
    assert starts[-1] + 30 * 16_000 == 160 * 16_000
    assert len(_detect_window_starts(600 * 16_000)) == 6  # the cap


def test_long_take_vote_outvotes_a_wrong_first_window(monkeypatch):
    """The whole take votes: a confident wrong first 30 s can no longer
    translate the rest of a long French take (2026-12-07 forensics — 160 s,
    first window en at 0.98, decoded end to end as English)."""
    fake = _FakeMlx(language="fr")
    eng = _engine(
        monkeypatch,
        fake,
        readings=[
            {"en": 0.95, "fr": 0.05},  # the wrong first window
            {"fr": 0.97, "en": 0.02},
            {"fr": 0.96, "en": 0.03},
        ],
    )
    eng._partial_lang.update("fr", 0.95)
    out = eng.transcribe(np.zeros(90 * 16_000, dtype=np.int16))
    assert fake.calls[-1]["language"] == "fr"
    assert out.language == "fr"
    assert out.language_prob > 0.6


def test_long_take_split_vote_defers_to_sticky(monkeypatch):
    """No clear plurality → not a confident vote; the tracker still decides."""
    fake = _FakeMlx(language="fr")
    eng = _engine(
        monkeypatch,
        fake,
        readings=[
            {"en": 0.55, "fr": 0.4},
            {"fr": 0.5, "en": 0.45},
            {"en": 0.5, "fr": 0.45},
        ],
    )
    eng._partial_lang.update("fr", 0.95)
    out = eng.transcribe(np.zeros(90 * 16_000, dtype=np.int16))
    assert fake.calls[-1]["language"] == "fr"
    assert out.language_prob is None


def test_partial_still_feeds_the_sticky_tracker(monkeypatch):
    fake = _FakeMlx(text="en cours", language="fr")
    eng = _engine(monkeypatch, fake, readings=[{"fr": 0.9}])
    assert eng.transcribe_partial(np.zeros(16_000, dtype=np.int16)) == "en cours"
    assert fake.calls[-1]["language"] == "fr"
    assert eng.partial_language == "fr"  # the daemon's carryover gate reads this


def test_preview_vote_is_raw_and_independent_of_finals_and_other_takes(monkeypatch):
    eng = _engine(
        monkeypatch, _FakeMlx(), readings=[{"en": 0.9, "fr": 0.1}, {"fr": 0.95}]
    )
    audio = np.zeros(16_000, dtype=np.int16)
    eng._partial_lang.update("fr", 0.95)
    assert eng.preview_vote == (None, None)

    eng.transcribe_partial(audio)
    assert eng.preview_vote == ("en", pytest.approx(0.9))
    assert eng.partial_language == "fr"  # the raw vote does not smooth the preview

    eng.transcribe(audio)
    assert eng.preview_vote == ("en", pytest.approx(0.9))
    assert eng.for_take().preview_vote == (None, None)
    assert eng.preview_vote == ("en", pytest.approx(0.9))
    eng.reset_partial_language()
    assert eng.preview_vote == (None, None)

    eng.transcribe_partial(audio)
    assert eng.preview_vote == ("fr", pytest.approx(0.95))
    monkeypatch.setattr(eng, "_forced_language", lambda: "en")
    eng.transcribe(audio)
    assert eng.preview_vote == ("fr", pytest.approx(0.95))
    eng.transcribe_partial(audio)
    assert eng.preview_vote == (None, None)


def test_take_level_language_prob_flows(monkeypatch):
    """lang_prob on the history row comes from THIS detection — it used to be
    NULL on every MLX take (the detection surface never resolved)."""
    fake = _FakeMlx(language="en")
    eng = _engine(monkeypatch, fake, readings=[{"en": 0.83, "fr": 0.05}])
    out = eng.transcribe(np.zeros(16_000, dtype=np.int16))
    assert out.language == "en"
    assert out.language_prob == pytest.approx(0.83)


# ── per-segment flip validation ──────────────────────────────────────────────


def test_flipped_segment_is_re_encoded(monkeypatch):
    """A segment confidently decoded in a language outside the selection and
    ≠ the take's dominant is translator-mode output: re-encode it forced."""
    fake = _FakeMlx(
        text="hello world",
        language="en",
        segments=[
            {"text": "hello world", "start": 0.0, "end": 1.0, "words": []},
            {"text": "你好世界", "start": 1.0, "end": 2.0, "words": []},
        ],
        reencode="hello again",
        reencode_language="en",
    )
    # Readings: the take (en), segment 0 (en, correct), segment 1 (zh, flipped).
    eng = _engine(monkeypatch, fake, readings=[{"en": 0.9}, {"en": 0.9}, {"zh": 0.9}])
    monkeypatch.setattr(
        engine.settings, "get", lambda key: ["en", "fr"] if key == "languages" else None
    )
    out = eng.transcribe(np.zeros(32_000, dtype=np.int16))
    assert out.text == "hello world hello again"
    assert fake.calls[-1]["language"] == "en"
    # The words were rebuilt from the corrected segments too.
    assert [w.text for w in out.words] == []


def _full_detector(eng):
    # Real MLX returns a fixed vocabulary, including the low-scoring languages.
    eng._mlxt.get_tokenizer = lambda multilingual, num_languages: types.SimpleNamespace(
        all_language_codes=("en", "fr", "zh")
    )


@pytest.mark.parametrize(
    ("selected", "expected_calls"),
    [(["en", "fr"], 12), ([], 14), (["en", "xx"], 14)],
)
def test_mlx_segment_checks_only_when_repair_is_possible(
    monkeypatch, selected, expected_calls
):
    fake = _FakeMlx(
        language="en",
        segments=[{"start": 0.0, "end": 1.0}, {"start": 1.0, "end": 2.0}],
    )
    eng = _engine(monkeypatch, fake, readings=[{"en": 0.9, "fr": 0.1, "zh": 0.0}])
    _full_detector(eng)
    monkeypatch.setattr(
        engine.settings, "get", lambda key: selected if key == "languages" else None
    )
    calls = []
    detect = eng._detect_probs

    def counted(pcm):
        calls.append(pcm.size)
        return detect(pcm)

    monkeypatch.setattr(eng, "_detect_probs", counted)
    eng.transcribe(np.zeros(90 * 16_000, dtype=np.int16))
    # Three whole-take windows vote across three scales (12 passes). An
    # unrestricted or unsupported selection still needs the two segment checks.
    assert len(calls) == expected_calls


def test_mlx_prepares_once_per_preview_and_final(monkeypatch):
    eng = _engine(monkeypatch, _FakeMlx(), readings=[{"en": 0.95, "fr": 0.05}])
    _full_detector(eng)
    monkeypatch.setattr(
        engine.settings, "get", lambda key: ["en", "fr"] if key == "languages" else None
    )
    calls = []

    def prepare(audio):
        calls.append(audio.size)
        return audio.astype(np.float32)

    monkeypatch.setattr(engine, "prepare_pcm", prepare)
    eng.transcribe_partial(np.zeros(16_000, dtype=np.int16))
    eng.transcribe(np.zeros(32_000, dtype=np.int16))
    assert calls == [16_000, 32_000]


def test_selected_language_segment_is_re_encoded_in_its_own_language(monkeypatch):
    """On a MIXED take, a French segment inside an English-conditioned take is a
    code-switch (or the flip that translated it): re-encode it in FRENCH, not
    the dominant — forcing the dominant reproduces the translation."""
    fake = _FakeMlx(
        text="hello world bonjour le monde",
        language="en",
        segments=[
            {"text": "hello world", "start": 0.0, "end": 1.0, "words": []},
            {"text": "bonjour le monde", "start": 1.0, "end": 2.0, "words": []},
        ],
        reencode="bonjour à tous",
        reencode_language="fr",
    )
    # Three vote windows (en, fr, en → mixed, en wins), then the two segments.
    eng = _engine(
        monkeypatch,
        fake,
        readings=[
            {"en": 0.95, "fr": 0.02},
            {"fr": 0.95, "en": 0.02},
            {"en": 0.95, "fr": 0.02},
            {"en": 0.9, "fr": 0.02},
            {"fr": 0.9, "en": 0.02},
        ],
    )
    monkeypatch.setattr(
        engine.settings, "get", lambda key: ["en", "fr"] if key == "languages" else None
    )
    _full_detector(eng)
    out = eng.transcribe(np.zeros(90 * 16_000, dtype=np.int16), split_languages=False)
    assert out.text == "hello world bonjour à tous"
    assert fake.calls[-1]["language"] == "fr"


def test_monolingual_take_leaves_within_selection_segment_alone(monkeypatch):
    """A monolingual take must not be repaired on a flaky within-selection
    reading: the same French segment is left as decoded."""
    fake = _FakeMlx(
        text="hello world bonjour le monde",
        language="en",
        segments=[
            {"text": "hello world", "start": 0.0, "end": 1.0, "words": []},
            {"text": "bonjour le monde", "start": 1.0, "end": 2.0, "words": []},
        ],
        reencode="should not be used",
        reencode_language="fr",
    )
    # All three vote windows say en (not mixed), then seg0 en, seg1 a flaky fr.
    eng = _engine(
        monkeypatch,
        fake,
        readings=[
            {"en": 0.95, "fr": 0.02},
            {"en": 0.95, "fr": 0.02},
            {"en": 0.95, "fr": 0.02},
            {"en": 0.9, "fr": 0.02},
            {"fr": 0.9, "en": 0.02},
        ],
    )
    monkeypatch.setattr(
        engine.settings, "get", lambda key: ["en", "fr"] if key == "languages" else None
    )
    out = eng.transcribe(np.zeros(90 * 16_000, dtype=np.int16), split_languages=False)
    assert out.text == "hello world bonjour le monde"
    assert all(call.get("language") != "fr" for call in fake.calls)


def test_unselected_dominant_never_re_encodes(monkeypatch):
    """Auto mode picked a language outside the user's selection: re-encoding
    toward it would force exactly the language the user didn't ask for."""
    fake = _FakeMlx(
        text="texto",
        language="es",
        segments=[
            {
                "text": "texto",
                "start": 0.0,
                "end": 1.0,
                "words": [{"word": "texto", "probability": 1.0}],
            }
        ],
        reencode="should not happen",
        reencode_language="es",
    )
    monkeypatch.setattr(
        engine.settings, "get", lambda key: ["fr", "en"] if key == "languages" else None
    )
    eng = _engine(monkeypatch, fake, readings=[{"zh": 0.9}])
    out = eng.transcribe(np.zeros(16_000, dtype=np.int16))
    assert out.text == "texto"  # untouched
    assert len(fake.calls) == 2  # warmup + take; no re-encode pass


def test_reencode_failure_keeps_original(monkeypatch):
    """A failed correction must never cost the take: keep the original."""
    fake = _FakeMlx(
        text="hello world 你好世界",
        language="en",
        segments=[
            {"text": "hello world 你好世界", "start": 0.0, "end": 1.0, "words": []}
        ],
    )
    # Readings: the take (en, conditions the decode), the segment (zh → flip).
    eng = _engine(monkeypatch, fake, readings=[{"en": 0.85}, {"zh": 0.9}])
    # The re-encode pass is the one decode without word_timestamps — model the
    # Metal wedge there and prove the original survives.
    original = fake._transcribe

    def boom(audio, **kwargs):
        if "word_timestamps" not in kwargs:
            raise RuntimeError("metal wedged")
        return original(audio, **kwargs)

    fake.transcribe = boom
    out = eng.transcribe(np.zeros(16_000, dtype=np.int16))
    assert out.text == "hello world 你好世界"


def test_forced_language_skips_detection_and_validation(monkeypatch):
    """The lock pins the decode with NO detection and NO validation pass —
    a structural interlock, not a confidence score."""
    fake = _FakeMlx(language="en")
    eng = _engine(monkeypatch, fake)  # binds the default (empty) detector

    def detect_boom(_window):
        raise AssertionError("detection must be bypassed under a lock")

    # Booby-trap the bound module: any detection call fails the test.
    eng._mlxt.ModelHolder.model.detect_language = detect_boom
    monkeypatch.setattr(
        engine.settings,
        "get",
        lambda key: {"language_lock": "en", "languages": ["fr", "en"]}.get(key),
    )
    out = eng.transcribe(np.zeros(16_000, dtype=np.int16))
    assert out.language == "en"
    assert out.language_prob is None  # forced: no detection, no prob


def test_quiet_monolingual_timeline_keeps_english(monkeypatch):
    """The 2027-01-01 replay at the decision layer: borderline French preview
    readings never flip the en lock, and the 0.658 final tail vote defers."""
    fake = _FakeMlx(language="en")
    eng = _engine(
        monkeypatch,
        fake,
        readings=[
            {"en": 0.679},
            {"fr": 0.727},
            {"fr": 0.775},
            {"en": 0.63},
            {"fr": 0.789},
            {"en": 0.865},
            {"fr": 0.658, "en": 0.34},
        ],
    )
    audio = np.zeros(4 * 16_000, dtype=np.int16)
    for _ in range(6):
        eng.transcribe_partial(audio)
        assert eng.partial_language == "en"
    out = eng.transcribe(audio)
    assert fake.calls[-1]["language"] == "en"
    assert out.language == "en"


def _paused_audio() -> np.ndarray:
    """1.2 s speech, a 0.4 s pause, then 3.0 s speech → two pause chunks."""
    return np.concatenate(
        [
            np.full(19_200, 6000, dtype=np.int16),
            np.zeros(6_400, dtype=np.int16),
            np.full(48_000, 6000, dtype=np.int16),
        ]
    )


def test_mixed_pause_chunks_decode_each_run_in_its_language(monkeypatch):
    """A short mixed take has one vote window (mixed=False), so a single
    conditioning token translated or dropped the other language. The full
    decode routes each confident pause chunk to its own language instead."""
    fake = _FakeMlx(text="bonjour fan out")
    eng = _engine(
        monkeypatch,
        fake,
        readings=[{"en": 0.99, "fr": 0.01}, {"fr": 0.99, "en": 0.01}],
    )
    monkeypatch.setattr(
        engine.settings, "get", lambda key: ["en", "fr"] if key == "languages" else None
    )
    audio = _paused_audio()
    out = eng.transcribe(audio)
    calls = fake.calls[1:]  # skip the constructor warmup
    assert [call["language"] for call in calls] == ["en", "fr"]
    assert out.text == "bonjour fan out bonjour fan out"
    assert out.language == "fr"  # 3.2 s French run beats the 1.4 s English one
    assert out.language_prob is None
    assert out.words[0].start == pytest.approx(0.0)
    assert out.words[2].start == pytest.approx(1.4)  # shifted by the run offset
    assert eng.last_segments[1]["start"] == pytest.approx(1.4)


def test_unconfident_chunks_do_not_open_a_language_split(monkeypatch):
    """A sub-0.85 chunk reading cannot establish a second language."""
    fake = _FakeMlx(
        language="en",
        segments=[
            {
                "text": "bonjour fan out",
                "start": 0.0,
                "end": 1.0,
                "words": [
                    {"word": "bonjour", "probability": 1.0},
                    {"word": "fan out", "probability": 1.0},
                ],
            }
        ],
    )
    eng = _engine(
        monkeypatch,
        fake,
        readings=[
            {"en": 0.99, "fr": 0.01},  # first chunk: confident en
            {"fr": 0.80, "en": 0.05},  # second chunk: below the switch bar
            {"en": 0.70, "fr": 0.20},  # the whole-buffer vote
        ],
    )
    monkeypatch.setattr(
        engine.settings, "get", lambda key: ["en", "fr"] if key == "languages" else None
    )
    out = eng.transcribe(_paused_audio())
    calls = fake.calls[1:]
    assert len(calls) == 1
    assert calls[0]["language"] == "en"
    assert out.language == "en"


def test_forced_language_skips_the_pause_chunk_sweep(monkeypatch):
    fake = _FakeMlx(language="en")
    eng = _engine(monkeypatch, fake)
    eng._mlxt.ModelHolder.model.detect_language = lambda _w: (_ for _ in ()).throw(
        AssertionError("detection must be bypassed under a lock")
    )
    monkeypatch.setattr(
        engine.settings,
        "get",
        lambda key: {"language_lock": "en", "languages": ["fr", "en"]}.get(key),
    )
    out = eng.transcribe(_paused_audio())
    assert out.language == "en"
    assert len(fake.calls[1:]) == 1


def test_group_decode_does_not_sweep_chunks(monkeypatch):
    """Incremental groups skip the chunk sweep so commits stay in budget."""
    fake = _FakeMlx(language="en")
    eng = _engine(monkeypatch, fake, readings=[{"en": 0.7, "fr": 0.2}])
    _full_detector(eng)
    monkeypatch.setattr(
        engine.settings, "get", lambda key: ["en", "fr"] if key == "languages" else None
    )
    calls = []
    detect = eng._detect_probs

    def counted(pcm):
        calls.append(pcm.size)
        return detect(pcm)

    monkeypatch.setattr(eng, "_detect_probs", counted)
    out = eng.transcribe_group(_paused_audio())
    assert len(calls) == 1  # the vote only, no per-chunk passes
    assert out.language == "en"


def test_multiscale_vote_samples_three_scales(monkeypatch):
    fake = _FakeMlx()
    eng = _engine(monkeypatch, fake, readings=[{"en": 0.9, "fr": 0.1}])
    monkeypatch.setattr(
        engine.settings, "get", lambda key: ["en", "fr"] if key == "languages" else None
    )
    sizes = []
    detect = eng._detect_probs

    def counted(pcm):
        sizes.append(pcm.size)
        return detect(pcm)

    monkeypatch.setattr(eng, "_detect_probs", counted)
    lang, prob, mixed = eng._detect_vote(
        np.zeros(46 * 16_000, dtype=np.int16), multiscale=True
    )
    assert len(sizes) == 11  # 2 long + 4 medium + 5 short windows
    assert lang == "en"
    assert prob == pytest.approx(0.9)
    assert mixed is False


def test_multiscale_vote_drops_confidence_when_scales_disagree(monkeypatch):
    readings = (
        [{"fr": 0.9, "en": 0.05}] * 2
        + [{"en": 0.9, "fr": 0.05}] * 4
        + [{"en": 0.9, "fr": 0.05}] * 5
    )
    eng = _engine(monkeypatch, _FakeMlx(), readings=readings)
    monkeypatch.setattr(
        engine.settings, "get", lambda key: ["en", "fr"] if key == "languages" else None
    )
    lang, prob, mixed = eng._detect_vote(
        np.zeros(46 * 16_000, dtype=np.int16), multiscale=True
    )
    assert lang == "en"  # overall plurality
    assert mixed is True  # confident windows disagreed
    assert prob is not None and prob < 0.6  # halved below the conditioning floor


def test_arbiter_picks_more_confident_decode_and_adopts(monkeypatch):
    """A wrong-language decode that translates is less confident; the arbiter
    decodes the other selected language, keeps the better one, and adopts it."""

    class Fake(_FakeMlx):
        def _transcribe(self, audio, **kwargs):
            self.calls.append(kwargs)
            lang = kwargs.get("language") or self._language
            prob = {"fr": 0.55, "en": 0.9}.get(lang, 0.8)
            text = "traduction" if lang == "fr" else "the real words"
            return {
                "text": text,
                "language": lang,
                "segments": [
                    {
                        "text": text,
                        "start": 0.0,
                        "end": 1.0,
                        "words": [
                            {
                                "word": text.split()[0],
                                "start": 0.0,
                                "end": 0.5,
                                "probability": prob,
                            }
                        ],
                    }
                ],
            }

    fake = Fake()
    eng = _engine(monkeypatch, fake, readings=[{"fr": 0.7, "en": 0.2}])
    monkeypatch.setattr(
        engine.settings, "get", lambda key: ["en", "fr"] if key == "languages" else None
    )
    audio = np.zeros(4 * 16_000, dtype=np.int16)
    out = eng.transcribe(audio)
    calls = fake.calls[1:]  # skip the constructor warmup
    assert [call["language"] for call in calls] == ["fr", "en"]
    assert out.text == "the real words"
    assert out.language == "en"
    assert out.confidence == pytest.approx(0.9)
    assert eng.partial_language == "en"  # tracker adopted the correction


def test_arbiter_stands_down_when_decode_is_confident(monkeypatch):
    class Fake(_FakeMlx):
        def _transcribe(self, audio, **kwargs):
            self.calls.append(kwargs)
            lang = kwargs.get("language") or self._language
            return {
                "text": "une phrase claire",
                "language": lang,
                "segments": [
                    {
                        "text": "une phrase claire",
                        "start": 0.0,
                        "end": 1.0,
                        "words": [
                            {
                                "word": "une",
                                "start": 0.0,
                                "end": 0.4,
                                "probability": 0.95,
                            }
                        ],
                    }
                ],
            }

    fake = Fake()
    eng = _engine(monkeypatch, fake, readings=[{"fr": 0.7, "en": 0.2}])
    monkeypatch.setattr(
        engine.settings, "get", lambda key: ["en", "fr"] if key == "languages" else None
    )
    out = eng.transcribe(np.zeros(4 * 16_000, dtype=np.int16))
    assert [call["language"] for call in fake.calls[1:]] == ["fr"]
    assert out.language == "fr"
    assert out.confidence == pytest.approx(0.95)


# ── the chooser ──────────────────────────────────────────────────────────────


def test_load_engine_picks_mlx_on_mac(monkeypatch):
    fake = _FakeMlx()
    monkeypatch.setitem(sys.modules, "mlx_whisper", fake)
    monkeypatch.setattr(engine, "IS_MACOS", True)
    monkeypatch.setattr(engine.settings, "get", lambda key: False)
    built = []
    monkeypatch.setattr(engine, "MlxEngine", lambda: built.append("mlx") or fake)
    assert engine.load_engine() is fake
    assert built == ["mlx"]


def test_load_engine_skips_mlx_off_mac(monkeypatch):
    monkeypatch.setattr(engine, "IS_MACOS", False)
    monkeypatch.setattr(engine, "apple_gpu_available", lambda: False)
    monkeypatch.setattr(engine, "ResilientEngine", lambda: "cuda")
    assert engine.load_engine() == "cuda"


def test_mlx_load_failure_falls_back_to_cpu(monkeypatch):
    monkeypatch.setattr(engine, "apple_gpu_available", lambda: True)
    monkeypatch.setattr(engine.settings, "get", lambda key: False)

    def boom():
        raise RuntimeError("metal wedged")

    monkeypatch.setattr(engine, "MlxEngine", boom)
    monkeypatch.setattr(engine, "_cpu_fallback_factory", lambda: "cpu")
    assert engine.load_engine() == "cpu"
