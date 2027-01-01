"""Private, pause-aligned final decodes for a single live MLX recording.

A preview is never pasted. Only a separate, full-quality decode of an
acoustically closed interval can become part of the final. Everything after
the last such boundary remains revisable. Calls run under the engine lock.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from typing import TYPE_CHECKING

import numpy as np

from tuparles import settings
from tuparles.config import PARTIAL_WINDOW_S
from tuparles.config import SAMPLE_RATE as SR
from tuparles.partials import sanitize_partial
from tuparles.transcription import Transcription, Word

if TYPE_CHECKING:
    from tuparles.engine import MlxEngine

_FRAME = SR // 100
_TARGET = 16 * SR
_MIN_PHRASE = 2 * SR
_MIN_TAIL = int(1.6 * SR)


def _pauses(audio: np.ndarray) -> list[int]:
    """Sample offsets at the centres of sustained valleys between speech.

    Measure relative to speech rather than the single loudest sample (a
    keyboard click). No hard time cut: a missed pause costs compute, a bad
    cut can lose a syllable. Require speech on both sides of the gap.
    """
    n = audio.size // _FRAME
    if n < 100:
        return []
    frames = audio[: n * _FRAME].astype(np.float32).reshape(n, _FRAME)
    power = np.mean(frames * frames, axis=1)
    noise, speech = (float(value) for value in np.percentile(power, [5, 90]))
    if speech <= 0:
        return []
    # Keep the original clean-audio rule exactly. Only a measurable noise
    # floor activates the shorter adaptive gap and stronger speech support.
    clean_limit = speech * 0.001
    limit = max(clean_limit, min(noise * 10 ** (8 / 10), speech * 10 ** (-14 / 10)))
    quiet = power <= limit
    adaptive = limit > clean_limit
    support = power > max(limit, speech * 0.025) if adaptive else ~quiet
    min_gap = 18 if adaptive else 20
    edges = np.diff(np.r_[0, quiet, 0])
    starts, ends = np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)
    return [
        int((a + b) * _FRAME // 2)
        for a, b in zip(starts, ends, strict=True)
        if b - a >= min_gap
        and a >= 25
        and b + 25 <= n
        and np.count_nonzero(support[a - 25 : a]) >= 5
        and np.count_nonzero(support[b : b + 25]) >= 5
    ]


def _policy() -> tuple:
    return (
        tuple(settings.get("languages") or ()),
        settings.get("language_lock"),
        settings.get("speech_leveler"),
        settings.get("far_field_gain"),
        settings.get("dictseed_bias"),
        settings.get("tech_lexicon"),
    )


@dataclass
class _Piece:
    start: int
    end: int
    result: Transcription


def _usable(result: Transcription, samples: int) -> bool:
    # Never freeze a caption ghost or runaway repetition. Very dense results
    # are particularly common when a short, weak phrase follows a pause.
    return (
        bool(sanitize_partial([result]))
        and len(result.text.split()) <= 8 * samples / SR + 4
    )


def _assemble(pieces: list[_Piece], offset: int) -> Transcription:
    """One raw transcript. Formatting and command interpretation stay downstream."""
    words: list[Word] = []
    durations: dict[str, int] = {}
    quality: list[tuple[float, int]] = []
    for part in pieces:
        result = part.result
        if result.language:
            durations[result.language] = (
                durations.get(result.language, 0) + part.end - part.start
            )
        if result.confidence is not None:
            quality.append((result.confidence, max(1, len(result.words or ()))))
        shift = (part.start - offset) / SR
        for word in result.words or ():
            words.append(
                replace(
                    word,
                    start=None if word.start is None else max(0.0, word.start + shift),
                    end=None if word.end is None else max(0.0, word.end + shift),
                )
            )
    # A single posterior would imply we detected the whole buffer together.
    return Transcription(
        " ".join(p.result.text.strip() for p in pieces),
        language=max(durations, key=durations.__getitem__) if durations else None,
        words=words or None,
        confidence=(
            sum(value * weight for value, weight in quality)
            / sum(weight for _, weight in quality)
            if quality
            else None
        ),
    )


def _contextual_spelling(
    original: Transcription, contextual: Transcription, shift: float
) -> Transcription:
    """Keep only a local spelling correction corroborated by the audio.

    A short phrase heard in isolation can make a homophone sound like a
    proper noun. Never splice in a free-running continuation of prior audio.
    Require a timed suffix, matching anchors on both sides, and one small
    change. Keep the first pass on any alignment uncertainty.
    """
    if not original.words or not contextual.words or not original.language:
        return original
    if original.language != contextual.language:
        return original
    words = []
    for w in contextual.words:
        if w.start is None or w.end is None or w.end < w.start:
            return original
        if w.end <= shift:
            continue
        if w.start < shift - 0.5:
            return original
        words.append(replace(w, start=max(0.0, w.start - shift), end=w.end - shift))
    if not words:
        return original
    for a, b in (
        (original.words[0].start, words[0].start),
        (original.words[-1].end, words[-1].end),
    ):
        if a is None or b is None or abs(a - b) > 0.5:
            return original
    text = "".join(w.text for w in words).strip()
    before, after = (re.findall(r"\w+", s.casefold()) for s in (original.text, text))
    changes = [
        op
        for op in SequenceMatcher(None, before, after, autojunk=False).get_opcodes()
        if op[0] != "equal"
    ]
    if len(changes) != 1:
        return original
    op, i, j, k, end = changes[0]
    if op != "replace" or i < 2 or len(before) - j < 2 or max(j - i, end - k) > 2:
        return original
    old, new = "".join(before[i:j]), "".join(after[k:end])
    if (
        not old.isalpha()
        or not new.isalpha()
        or old[0] != new[0]
        or SequenceMatcher(None, old, new).ratio() < 0.6
    ):
        return original
    return replace(original, text=text, words=words)


class IncrementalTake:
    """Own only this take's text, acoustic cursor and per-take language state."""

    def __init__(self, engine: MlxEngine):
        self._decoder = engine.for_take()
        self._pieces: list[_Piece] = []
        self._policy: tuple | None = None
        self._last_end = 0
        self._inspected = 0
        self._group_language: str | None = None
        self._failed = False
        self._digest = hashlib.sha256()
        self._lead = b""
        self._preview: tuple[int, bytes, str] | None = None
        self.stop_requested: Callable[[], bool] = lambda: False
        self.committed_samples = 0
        self.used_incremental = False

    @property
    def partial_language(self) -> str | None:
        return self._decoder.partial_language

    def transcribe_full(
        self, audio: np.ndarray, context: str | None = None
    ) -> Transcription:
        """Command confirmation and quiet retries use this take's tracker."""
        return self._decoder.transcribe(audio, context)

    def _transcribe_group(
        self, audio: np.ndarray, context: str | None = None
    ) -> Transcription:
        """A committed prefix or tail is one language group by construction;
        engines that can split a mixed buffer offer a group-level decode."""
        group = getattr(self._decoder, "transcribe_group", None)
        if callable(group):
            return group(audio, context)
        return self._decoder.transcribe(audio, context)

    def transcribe_partial(self, audio: np.ndarray) -> str:
        return self._decoder.transcribe_partial(audio[-PARTIAL_WINDOW_S * SR :])

    def _boundary(self, audio: np.ndarray) -> int | None:
        """Prefer longer context, but close a group early at a language change.

        Probe a new phrase once there is enough speech to distinguish it.
        Adjacent uncertain readings stay together. A conflicting preview can
        trigger a second look at the pauses in a longer group.
        """
        if audio.size < _MIN_PHRASE + _MIN_TAIL:
            return None
        pauses = _pauses(audio)
        start = self.committed_samples
        for index, cut in enumerate(pauses):
            if self.stop_requested():
                return None
            if cut < _MIN_PHRASE or audio.size - cut < _MIN_TAIL:
                continue
            if cut >= _TARGET:
                self._group_language = None
                return cut
            if start + cut <= self._inspected:
                continue
            end = pauses[index + 1] if index + 1 < len(pauses) else audio.size
            if end - cut < _MIN_TAIL:
                continue
            self._inspected = start + cut
            if self._group_language is None:
                self._group_language = self._decoder.probe_language(audio[:cut])
            if self.stop_requested():
                return None
            following = self._decoder.probe_language(
                audio[cut : min(end, cut + 5 * SR)]
            )
            if following and self._group_language and following != self._group_language:
                self._group_language = following
                return cut
            self._group_language = self._group_language or following
        return None

    def _conflicting_pause(self, pending: np.ndarray) -> int | None:
        """A late switch can otherwise translate the start of the entire group.

        A change in the raw vote is evidence to reconsider the grouping, never
        permission to change the language of previously recognized words.
        Leave enough context for both independent final decodes.
        """
        lang, prob = getattr(self._decoder, "preview_vote", (None, None))
        if (
            not self._group_language
            or not lang
            or lang == self._group_language
            or prob is None
            or prob < 0.7
        ):
            return None
        cuts = [p for p in _pauses(pending) if 4 * SR <= p <= pending.size - 4 * SR]
        return min(cuts, key=lambda p: abs(2 * p - pending.size), default=None)

    def _refine_short(
        self, audio: np.ndarray, offset: int, prefix: np.ndarray, result: Transcription
    ) -> Transcription:
        """Recover acoustic context after rapid switches, during capture only."""
        if (
            prefix.size > 6 * SR
            or not result.words
            or not result.language
            or (result.language_prob or 0) < 0.95
        ):
            return result
        parts = []
        size = prefix.size
        for p in reversed(self._pieces):
            if p.start < offset:
                break
            if (
                p.result.language != result.language
                or (p.result.language_prob or 0) < 0.95
            ):
                continue
            size += p.end - p.start
            if size > 22 * SR:
                break
            parts.append(audio[p.start - offset : p.end - offset])
            if len(parts) == 4:
                break
        if not parts or self.stop_requested():
            return result
        joined = np.concatenate([*reversed(parts), prefix])
        contextual = self._decoder.decode_known_language(joined, result.language)
        return _contextual_spelling(
            result, contextual, (joined.size - prefix.size) / SR
        )

    def _decode_tail(self, audio: np.ndarray) -> Transcription:
        """Skip a redundant vote only for a recent, strong read of this tail.

        A new phrase, a different prefix or a stale vote requires fresh
        language detection. Always run the full word-timed text decoder.
        """
        if self._preview is not None:
            n, digest, language = self._preview
            if (
                0 <= audio.size - n <= 2 * SR
                and n * 2 >= audio.size
                and hashlib.sha256(audio[:n]).digest() == digest
                and not any(p >= n - SR // 2 for p in _pauses(audio))
            ):
                return self._decoder.decode_known_language(audio, language)
        return self._transcribe_group(audio)

    def update(self, audio: np.ndarray, *, offset: int = 0) -> str:
        """Consume a bounded snapshot with its absolute first sample index."""
        end = offset + audio.size
        start = self.committed_samples
        if offset < 0 or offset > start or end < self._last_end:
            self._failed = True  # missed part of the recording or recording reset
        self._last_end = end
        self._preview = None
        if self.stop_requested():
            return ""
        if self._failed:
            return self.transcribe_partial(audio)
        pending = audio[start - offset :]
        cut = self._boundary(pending)
        if self.stop_requested():
            return ""
        preview = None
        if cut is None and self._group_language and pending.size >= 8 * SR:
            preview = self.transcribe_partial(pending)
            if self.stop_requested():
                return ""
            cut = self._conflicting_pause(pending)
            if cut is not None:
                # The suffix now has a different onset. Its previous language
                # estimates and pause inspections are no longer applicable.
                self._group_language = None
                self._inspected = start + cut
                preview = None
        if cut is not None:
            prefix = pending[:cut]
            policy = _policy()
            result = self._transcribe_group(prefix)
            if not _usable(result, cut) or (
                self._policy is not None and policy != self._policy
            ):
                self._failed = True
                return "" if self.stop_requested() else self.transcribe_partial(audio)
            self._policy = policy
            result = self._refine_short(audio, offset, prefix, result)
            if not self._pieces:
                # The daemon may trim the start after capture. Keep at most
                # one second so we can verify the exact original prefix.
                self._lead = prefix[:SR].tobytes()
            self._digest.update(prefix)
            self.committed_samples = start + cut
            self._pieces.append(_Piece(start, start + cut, result))
            pending = pending[cut:]
        if self.stop_requested():
            return ""
        if preview is None:
            preview = self.transcribe_partial(pending)
        lang, prob = getattr(self._decoder, "preview_vote", (None, None))
        if (
            lang
            and prob is not None
            and prob >= 0.95
            and _MIN_TAIL <= pending.size <= PARTIAL_WINDOW_S * SR
        ):
            self._preview = pending.size, hashlib.sha256(pending).digest(), lang
        # Bound UI work on long takes. The complete prefix stays private.
        return " ".join(
            [p.result.text.strip() for p in self._pieces[-2:]] + [preview]
        ).strip()

    def finish(
        self, audio: np.ndarray, context: str | None = None, *, offset: int = 0
    ) -> Transcription:
        """Decode only the uncommitted tail, or use the intact full-pass path."""
        self.used_incremental = False
        cut = self.committed_samples - offset
        if (
            self._failed
            or not self._pieces
            or context
            or offset < 0
            or offset * audio.itemsize > len(self._lead)
            or cut <= 0
            or audio.size - cut < SR
            or self._policy != _policy()
        ):
            return self._decoder.transcribe(audio, context)
        check = hashlib.sha256(self._lead[: offset * audio.itemsize])
        check.update(audio[:cut])
        if check.digest() != self._digest.digest():
            return self._decoder.transcribe(audio, context)
        tail = self._decode_tail(audio[cut:])
        if not _usable(tail, audio.size - cut) or (
            self._group_language
            and tail.language
            and self._group_language != tail.language
        ):
            return self._decoder.transcribe(audio, context)
        last = _Piece(self.committed_samples, offset + audio.size, tail)
        assembled = _assemble([*self._pieces, last], offset)
        self.used_incremental = True
        return assembled
