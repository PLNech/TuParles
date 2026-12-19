"""Conservative spelling and preview-language reuse at the last speech boundary."""

from copy import deepcopy
from dataclasses import replace

import numpy as np
import pytest

from tuparles.config import SAMPLE_RATE as SR
from tuparles.incremental import IncrementalTake, _contextual_spelling
from tuparles.transcription import Transcription, Word

SHIFT = 3.0
PHRASE = "Please ask captain Duport about the ferry."
SPELLING = "Please ask captain du port about the ferry."
TIMINGS = [
    (0.3, 0.58),
    (0.62, 0.78),
    (0.8, 1.1),
    (1.12, 1.5),
    (1.55, 1.75),
    (1.76, 1.87),
    (1.88, 2.2),
]
SPELLING_TIMINGS = [*TIMINGS[:3], (1.12, 1.29), (1.3, 1.5), *TIMINGS[4:]]


def _words(text, timings, shift=0.0):
    return [
        Word(word, 0.91, start + shift, end + shift)
        for word, (start, end) in zip(text.split(), timings, strict=True)
    ]


def _contextual(text=SPELLING, timings=SPELLING_TIMINGS, *, shift=SHIFT):
    earlier = "The window was open."
    prior = _words(earlier, [(0.6, 0.8), (0.8, 1.2), (1.2, 1.4), (1.4, 1.8)])
    words = [*prior, *_words(text, timings, shift)]
    return Transcription(
        f"{earlier} {text}",
        language="en",
        words=[words[0], *(replace(word, text=" " + word.text) for word in words[1:])],
    )


def _without_end_time():
    contextual = _contextual()
    assert contextual.words is not None
    contextual.words[-2].end = None
    return contextual


def test_contextual_spelling_uses_only_new_words_and_local_times():
    original = Transcription(PHRASE, language="en", words=_words(PHRASE, TIMINGS))
    snapshot = deepcopy(original)
    result = _contextual_spelling(original, _contextual(), SHIFT)

    assert result.text == SPELLING
    assert result.language == "en"
    assert result.words is not None
    assert [word.text.strip() for word in result.words] == SPELLING.split()
    assert [word.start for word in result.words] == pytest.approx(
        [start for start, _ in SPELLING_TIMINGS]
    )
    assert [word.end for word in result.words] == pytest.approx(
        [end for _, end in SPELLING_TIMINGS]
    )
    assert original == snapshot


@pytest.mark.parametrize(
    "contextual",
    [
        pytest.param(
            _contextual("Please ask about the ferry.", [*TIMINGS[:2], *TIMINGS[4:]]),
            id="dropped-phrase",
        ),
        pytest.param(replace(_contextual(), language="fr"), id="changed-language"),
        pytest.param(
            _contextual(PHRASE.replace("Please", "Pleas"), TIMINGS), id="changed-first"
        ),
        pytest.param(
            _contextual(PHRASE.replace("ask", "asked"), TIMINGS), id="changed-second"
        ),
        pytest.param(
            _contextual(PHRASE.replace(" the ", " thee "), TIMINGS),
            id="changed-penultimate",
        ),
        pytest.param(
            _contextual(PHRASE.replace("ferry.", "fery."), TIMINGS), id="changed-last"
        ),
        pytest.param(_contextual(shift=SHIFT + 2.0), id="far-timestamps"),
        pytest.param(replace(_contextual(), words=None), id="missing-timestamps"),
        pytest.param(_without_end_time(), id="missing-word-end"),
    ],
)
def test_contextual_spelling_keeps_original_text_and_timings_on_rejection(contextual):
    original = Transcription(PHRASE, language="en", words=_words(PHRASE, TIMINGS))
    snapshot = deepcopy(original)

    assert _contextual_spelling(original, contextual, SHIFT) == snapshot
    assert original == snapshot


def test_contextual_spelling_rejects_changed_number_inside_phrase():
    text = "Please ask about ferry 19 this morning."
    original = Transcription(text, language="en", words=_words(text, TIMINGS))
    snapshot = deepcopy(original)
    changed = _contextual(text.replace("19", "18"), TIMINGS)

    assert _contextual_spelling(original, changed, SHIFT) == snapshot
    assert original == snapshot


class PreviewDecoder:
    partial_language = None

    def __init__(self, confidence, preview_language="en"):
        self.confidence = confidence
        self.preview_language = preview_language
        self.preview_vote = (None, None)
        self.previews = []
        self.final_calls = []

    def for_take(self):
        return self

    def probe_language(self, _audio):
        return "en"

    def transcribe_partial(self, audio):
        self.previews.append(audio.copy())
        self.preview_vote = (self.preview_language, self.confidence)
        return "the ferry leaves tomorrow"

    def transcribe(self, audio, context=None):
        self.final_calls.append(("full", audio.copy(), None))
        return Transcription("The ferry leaves tomorrow.", language="en")

    def decode_known_language(self, audio, language):
        self.final_calls.append(("known", audio.copy(), language))
        return Transcription("The ferry leaves tomorrow.", language=language)


@pytest.mark.parametrize(
    ("confidence", "unseen_seconds", "change", "expected"),
    [
        pytest.param(0.99, 1.2, None, "known", id="confident-five-second-preview"),
        pytest.param(0.6, 1.2, None, "full", id="weak-confidence"),
        pytest.param(0.99, 2.5, None, "full", id="too-much-unseen-speech"),
        pytest.param(0.99, 1.2, "replaced", "full", id="changed-previewed-samples"),
        pytest.param(0.99, 1.2, "pause", "full", id="new-pause-in-unseen-audio"),
    ],
)
def test_incremental_tail_requires_a_fresh_matching_confident_preview(
    confidence, unseen_seconds, change, expected
):
    audio = np.full(int(24.4 * SR), 6000, dtype=np.int16)
    audio[18 * SR : int(18.4 * SR)] = 0
    decoder = PreviewDecoder(confidence)
    take = IncrementalTake(decoder)

    preview_end = audio.size - round(unseen_seconds * SR)
    take.update(audio[:preview_end])
    cut = take.committed_samples
    assert cut == round(18.2 * SR)
    assert len(decoder.previews) == 1
    assert np.array_equal(decoder.previews[0], audio[cut:preview_end])

    if change == "replaced":
        audio[cut + SR] = -6000
    if change == "pause":
        audio[-round(0.8 * SR) : -round(0.4 * SR)] = 0
    take.finish(audio)

    assert take.used_incremental
    prefix, tail = decoder.final_calls
    assert prefix[0] == "full"
    assert np.array_equal(prefix[1], audio[:cut])
    assert tail[0] == expected
    assert np.array_equal(tail[1], audio[cut:])
    assert tail[2] == ("en" if expected == "known" else None)


@pytest.mark.parametrize(
    ("confidence", "cut"),
    [
        pytest.param(0.8, round(6.2 * SR), id="discordant-preview-repairs"),
        pytest.param(0.3, 0, id="weak-preview-does-not-repair"),
    ],
)
def test_language_change_preview_can_repair_a_pending_group_during_update(
    confidence, cut
):
    audio = np.full(round(12.4 * SR), 6000, dtype=np.int16)
    for start in (3, 6, 9):
        audio[start * SR : round((start + 0.4) * SR)] = 0
    decoder = PreviewDecoder(confidence, preview_language="fr")
    take = IncrementalTake(decoder)

    take.update(audio)

    assert take.committed_samples == cut
    assert decoder.previews
    if cut:
        (prefix,) = decoder.final_calls
        assert prefix[0] == "full"
        assert np.array_equal(prefix[1], audio[:cut])
        result = take.finish(audio)
        assert take.used_incremental
        assert result.text == "The ferry leaves tomorrow. The ferry leaves tomorrow."
    else:
        assert decoder.final_calls == []


def test_completed_tail_that_disagrees_with_known_group_redecodes_full_take(
    monkeypatch,
):
    audio = np.full(round(24.4 * SR), 6000, dtype=np.int16)
    audio[18 * SR : round(18.4 * SR)] = 0
    decoder = PreviewDecoder(0.3)
    take = IncrementalTake(decoder)
    take.update(audio[:-SR])
    cut = take.committed_samples
    assert cut == round(18.2 * SR)
    take._group_language = "en"
    complete = Transcription(
        "The ferry leaves tomorrow. Le train part aussi.", language="en"
    )
    normal_transcribe = decoder.transcribe

    def mismatch_at_tail(samples, context=None):
        normal_transcribe(samples, context)
        if samples.size == audio.size:
            return complete
        return Transcription("Le train part aussi.", language="fr", language_prob=0.99)

    monkeypatch.setattr(decoder, "transcribe", mismatch_at_tail)

    assert take.finish(audio) == complete
    assert not take.used_incremental
    prefix, tail, full = decoder.final_calls
    assert prefix[0] == tail[0] == full[0] == "full"
    assert np.array_equal(prefix[1], audio[:cut])
    assert np.array_equal(tail[1], audio[cut:])
    assert np.array_equal(full[1], audio)
