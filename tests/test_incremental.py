"""Deterministic acoustic-boundary and fallback checks, without MLX or Metal."""

import numpy as np

from tuparles.incremental import IncrementalTake, _pauses
from tuparles.transcription import Transcription, Word

SR = 16_000


def speech(seconds: float, sign: int = 1) -> np.ndarray:
    return np.full(int(seconds * SR), sign * 6000, dtype=np.int16)


def pause(seconds: float = 0.4) -> np.ndarray:
    return np.zeros(int(seconds * SR), dtype=np.int16)


class Decoder:
    partial_language = None

    def __init__(self):
        self.decoded = []
        self.partial_calls = 0
        self.bad_tail = False

    def probe_language(self, audio):
        active = audio[audio != 0]
        return "en" if active.size and np.mean(active) > 0 else "fr"

    def transcribe(self, audio, context=None):
        self.decoded.append((audio.copy(), context))
        if self.bad_tail and len(self.decoded) > 1:
            return Transcription("repeat " * 100)
        lang = self.probe_language(audio)
        return Transcription(
            "north terminal" if lang == "en" else "marché central",
            language=lang,
            words=[Word("north", 1.0, start=0.1, end=0.3)],
        )

    def transcribe_partial(self, _audio):
        self.partial_calls += 1
        return "preview"


class Engine:
    def __init__(self):
        self.decoder = Decoder()

    def for_take(self):
        return self.decoder


def long_audio():
    return np.concatenate([speech(18), pause(), speech(4)])


def test_adaptive_pauses_find_noisy_valley_with_speech_on_both_sides():
    room = np.full(2 * SR, 300, dtype=np.int16)
    audio = np.concatenate(
        [room, speech(18), np.full(int(0.3 * SR), 300, dtype=np.int16), speech(4)]
    )
    assert _pauses(audio) == [round(20.15 * SR)]


def test_clean_pause_and_silence_keep_conservative_behavior():
    assert _pauses(long_audio()) == [round(18.2 * SR)]
    assert _pauses(np.zeros(25 * SR, dtype=np.int16)) == []
    assert _pauses(speech(25)) == []


def test_short_valley_and_missing_post_speech_do_not_split():
    room = np.full(2 * SR, 300, dtype=np.int16)
    short = np.concatenate(
        [room, speech(10), np.full(int(0.17 * SR), 300, dtype=np.int16), speech(10)]
    )
    no_return = np.concatenate(
        [room, speech(4), np.full(int(4 * SR), 300, dtype=np.int16)]
    )
    assert _pauses(short) == []
    assert _pauses(no_return) == []


def test_clean_190ms_valley_stays_unsplit_and_200ms_uses_original_weak_support():
    lead = np.zeros(2 * SR, dtype=np.int16)
    weak = np.full(SR // 4, 500, dtype=np.int16)

    def clip(gap_s):
        return np.concatenate(
            [
                lead,
                speech(4),
                weak,
                np.zeros(round(gap_s * SR), dtype=np.int16),
                weak,
                speech(4),
            ]
        )

    assert _pauses(clip(0.19)) == []
    assert _pauses(clip(0.20)) == [round(6.35 * SR)]


def test_noisy_190ms_valley_adapts_only_with_strong_speech_support():
    room = np.full(2 * SR, 300, dtype=np.int16)
    valley = np.full(round(0.19 * SR), 300, dtype=np.int16)
    weak = np.full(SR // 4, 500, dtype=np.int16)
    strong = np.concatenate([room, speech(4), valley, speech(4)])
    quieter_room = np.full(2 * SR, 100, dtype=np.int16)
    quieter_valley = np.full(round(0.19 * SR), 100, dtype=np.int16)
    weak_sides = np.concatenate(
        [quieter_room, speech(4), weak, quieter_valley, weak, speech(4)]
    )
    assert _pauses(strong) == [round(6.095 * SR)]
    assert _pauses(weak_sides) == []


def test_exact_coverage_and_word_time_shift():
    engine = Engine()
    take = IncrementalTake(engine)
    audio = long_audio()
    take.update(audio[:-SR])
    assert take.committed_samples > 16 * SR
    result = take.finish(audio)
    assert take.used_incremental
    decoded = [part for part, _ in engine.decoder.decoded]
    assert np.array_equal(np.concatenate(decoded), audio)
    assert result.words[1].start == (take.committed_samples / SR) + 0.1


def test_trimmed_prefix_can_reuse_commit():
    engine = Engine()
    take = IncrementalTake(engine)
    audio = long_audio()
    take.update(audio[:-SR])
    result = take.finish(audio[SR // 2 :], offset=SR // 2)
    assert take.used_incremental
    assert result.words[0].start == 0.0  # committed word began before trim


def test_no_pause_keeps_full_decode():
    engine = Engine()
    take = IncrementalTake(engine)
    audio = speech(22)
    take.update(audio[:-SR])
    take.finish(audio)
    assert not take.used_incremental
    assert len(engine.decoder.decoded) == 1


def test_missing_snapshot_and_invalid_prefix_fall_back():
    for changed in ("gap", "shorter"):
        engine = Engine()
        take = IncrementalTake(engine)
        audio = long_audio()
        take.update(audio[:SR])
        if changed == "gap":
            take.update(audio[2 * SR : 3 * SR], offset=2 * SR)
        else:
            take.update(audio[: SR // 2])
        take.finish(audio)
        assert not take.used_incremental


def test_changed_recording_prefix_falls_back():
    engine = Engine()
    take = IncrementalTake(engine)
    audio = long_audio()
    take.update(audio[:-SR])
    changed = audio.copy()
    changed[SR // 2] = 123
    take.finish(changed)
    assert not take.used_incremental
    assert np.array_equal(engine.decoder.decoded[-1][0], changed)


def test_context_and_policy_changes_fall_back(monkeypatch):
    from tuparles import incremental

    for context, policy_change in (("earlier text", False), (None, True)):
        with monkeypatch.context() as patch:
            engine = Engine()
            take = IncrementalTake(engine)
            audio = long_audio()
            take.update(audio[:-SR])
            if policy_change:
                patch.setattr(incremental, "_policy", lambda: ("changed",))
            take.finish(audio, context=context)
            assert not take.used_incremental
            assert np.array_equal(engine.decoder.decoded[-1][0], audio)


def test_language_change_closes_early_group():
    engine = Engine()
    take = IncrementalTake(engine)
    audio = np.concatenate([speech(4), pause(), speech(5, -1)])
    take.update(audio[:-SR])
    assert 4 * SR <= take.committed_samples < 5 * SR
    result = take.finish(audio)
    assert take.used_incremental
    assert "north terminal" in result.text
    assert "marché central" in result.text


def test_degenerate_tail_uses_full_decode():
    engine = Engine()
    take = IncrementalTake(engine)
    audio = long_audio()
    take.update(audio[:-SR])
    engine.decoder.bad_tail = True
    take.finish(audio)
    assert not take.used_incremental
    assert len(engine.decoder.decoded) == 3
    assert np.array_equal(engine.decoder.decoded[-1][0], audio)
