"""Transcription engines — the GPU→CPU gradient.

Primary on NVIDIA: faster-whisper large-v3-turbo, float16, persistent on the
RTX 4080 (~0.5-1 s per utterance, 29x realtime measured — see
docs/spike-backend.md). Primary on Apple Silicon: the same weights through
`MlxEngine` (mlx-whisper on Metal). CPU rung (when the GPU is unavailable —
driver issues, VRAM pressure, no card, or MLX missing): the promptable,
portable `WhisperCppEngine` (whisper.cpp via pywhispercpp) when it's
installed, else the vendored qwen-asr C binary. whisper.cpp is preferred
because it takes an initial_prompt — restoring the glossary/vocab bias on CPU
that qwen structurally can't — and because ggml's runtime SIMD dispatch makes
one source span no-AVX2 x86 and ARM NEON (#4/#9,
docs/research/2026-06-28-stt-host-decision.md). Both CPU finals share one small
faster-whisper for live partials (`_CpuPartialsMixin`). The chooser is
`load_engine` then `_cpu_fallback_factory`; every rung degrades, never
X-or-nothing.
"""

import copy
import ctypes
import gc
import importlib
import os
import subprocess
import sys
import tempfile
import threading
import time
import wave
from itertools import pairwise
from pathlib import Path
from types import ModuleType

import numpy as np

from tuparles import power, settings
from tuparles.config import (
    IS_MACOS,
    MLX_MODEL,
    PARTIAL_WINDOW_S,
    QWEN_BINARY,
    QWEN_MODEL_DIR,
    QWEN_THREADS,
    SAMPLE_RATE,
    WHISPERCPP_MODEL,
    WHISPERCPP_THREADS,
)
from tuparles.config_core import (
    PARTIAL_LANG_CONFIDENCE,
    PARTIAL_LANG_SWITCH_CONFIDENCE,
)
from tuparles.partials import StickyLanguage, pick_language, sanitize_partial
from tuparles.preprocess import prepare_pcm, to_int16
from tuparles.transcription import (  # result types + Protocol now live in core
    Transcription,
    Word,
    words_from_segments,
)

# Tuned faster-whisper VAD (the D-series item, 2026-07-08 CPU review): the library
# default min_silence_duration_ms=2000 lets a 0.5-1.5s dead tail sail through, and
# a 30ms pad shears phonemes. 500ms / 200ms is tighter without clipping speech;
# capping a chunk at 30s matches Whisper's window so a long unbroken stretch still
# batches cleanly. Passed as a plain dict (faster-whisper 1.2.x builds VadOptions
# from it) so we don't couple to the VadOptions constructor. Complementary to
# trim_silence: this is in-decode VAD, trim is the upstream lead/tail cut.
TUNED_VAD_PARAMETERS = {
    "min_silence_duration_ms": 500,
    "speech_pad_ms": 200,
    "max_speech_duration_s": 30,
}

# Whisper's encoder sees one 30 s window, so a buffer longer than this gets a
# language vote from evenly spaced windows rather than the first one alone.
# Forensics 2026-12-07: a 160 s French take whose first window read en at 0.98
# was decoded end to end as English (wholesale translation); the live
# partials, spanning the rest of the take, had been French all along.
LANG_WINDOW_S = 30
LANG_VOTE_MAX_WINDOWS = 6
# Multi-scale vote (2027-01-02): the full path votes across 30 s, 10 s and 4 s
# windows so one scale cannot outvote another silently; scale disagreement
# drops confidence below the conditioning floor and hands the decision to the
# tracker / acoustic arbiter instead of conditioning on a brittle guess.
LANG_MEDIUM_WINDOW_S = 10
LANG_SHORT_WINDOW_S = 4
LANG_MEDIUM_MAX_WINDOWS = 4
LANG_SHORT_MAX_WINDOWS = 5

# Acoustic language arbiter. Whisper conditioned on the wrong language still
# translates instead of failing loudly, but that decode is measurably less
# confident: on the 2027-01-01 take the English-conditioned decode averaged
# 0.90 word probability against 0.765 for the French translation (0.62 in the
# quiet middle). Below the floor, decode the other selected language(s) and
# keep the more confident one when it clears both the absolute and relative
# margin (same-text decodes stay within ~0.03; translations differ by 0.13+).
DECODE_QUALITY_FLOOR = 0.80
DECODE_QUALITY_MARGIN = 0.05
DECODE_QUALITY_RATIO = 1.05


def _detect_window_starts(n_samples: int) -> list[int]:
    """Sample starts for the language vote: one window for a short buffer,
    evenly spaced windows (aligned to the buffer's end) for a long one.

    `round` rather than ceil: a take barely over 30 s keeps its single window
    instead of paying for a second one that mostly overlaps the first.
    """
    window = LANG_WINDOW_S * SAMPLE_RATE
    if n_samples <= window:
        return [0]
    count = max(1, min(LANG_VOTE_MAX_WINDOWS, round(n_samples / window)))
    if count == 1:
        return [0]
    span = n_samples - window
    return [round(i * span / (count - 1)) for i in range(count)]


def _sample_starts(n_samples: int, window_s: int, max_windows: int) -> list[int]:
    """Evenly spaced window starts at one scale, or [] when the buffer is
    shorter than the window (a short take still votes at the 30 s scale)."""
    window = window_s * SAMPLE_RATE
    if n_samples <= window:
        return []
    count = max(1, min(max_windows, round(n_samples / window)))
    if count == 1:
        return [0]
    span = n_samples - window
    return [round(i * span / (count - 1)) for i in range(count)]


def _sticky_window_language(model, tracker, pcm):
    """One window's language for the PARTIAL path: detect once (restricted to
    the user's selected languages via `pick_language`), feed the hysteresis
    tracker, return (language_to_condition_on, detection_prob).

    Why not per-segment detection (`multilingual=True`) like the final: on a
    short/noisy partial window the detector mis-picks, and Whisper conditioned
    on the wrong language token TRANSLATES — same meaning, different words
    (translated-subtitles training data). One flaky window turned the preview
    into a translator (live report 2026-07-15). Cost: one extra encoder pass
    per partial (detect + decode) — small next to the decode itself. A failed
    detection keeps whatever the tracker already holds (never crashes a
    partial). The FINAL decode is untouched: per-segment code-switch there is
    the app's raison d'être."""
    try:
        _, _, all_probs = model.detect_language(pcm)
    except Exception:
        return tracker.language, None
    lang, prob = pick_language(all_probs, settings.get("languages") or [])
    return tracker.update(lang, prob), prob


def _replace_segment_text(seg, new_text: str):
    """Return a copy of *seg* with text replaced, preserving all other attrs.

    Works with faster-whisper's named-tuple–based Segment (immutable fields).
    """
    import dataclasses

    if dataclasses.is_dataclass(seg):
        return dataclasses.replace(seg, text=new_text)  # type: ignore[type-var]
    # Fallback for named-tuple segments: rebuild from _asdict.
    if hasattr(seg, "_asdict"):
        d = seg._asdict()
        d["text"] = new_text
        return seg.__class__(**d)
    # Last resort: attribute copy.
    result = (
        type(seg)(seg.text, seg.start, seg.end) if not hasattr(seg, "text") else seg
    )
    result.text = new_text
    return result


def locked_language() -> str | None:
    """The `language_lock` setting as a decode language, or None for auto.

    Structural interlock (2026-11-13 flip forensics): a non-empty lock forces
    the decode language for final AND partials on every engine that has a
    language surface — detection is bypassed entirely, so a noisy window can
    never flip the take into translator mode. Honoured only when it names one
    of the user's selected languages: a lock outside the selection is ignored
    (auto), not obeyed — the selection stays the source of truth."""
    lock = str(settings.get("language_lock") or "").strip().lower()
    if not lock:
        return None
    selected = {str(lang).lower() for lang in (settings.get("languages") or [])}
    return lock if lock in selected else None


def decode_language_opts(selected: list[str]) -> tuple[str | None, bool]:
    """Map the user's language selection to faster-whisper's
    (language, multilingual) arguments.

    0 selected → (None, False): detect once among all languages.
    1 selected → (code, False): forced — the user wants only this one.
    2+ selected → (None, True): per-segment language detection, so
        mid-sentence code-switching survives. This is the whole reason
        TuParles exists. Forcing one language frenchifies/anglicizes the
        others ("can I switch to English" → "peux-je changer en anglais");
        detect-then-snap had the same flaw — one language for the whole take.
        multilingual=True lets large-v3 follow the switch segment by segment.
        Trade-off: per-segment detection can rarely mis-pick on a short/noisy
        chunk, but for a code-switcher that beats mangling a whole language.
    """
    if len(selected) == 1:
        return selected[0], False
    return None, len(selected) >= 2


def _vocab_prompt() -> str | None:
    """Personal glossary (+ opt-in codebase dict-seeds) → initial_prompt. Whisper
    treats it as preceding context, which measurably biases decoding toward these
    spellings. The merge + dict-seed feed live in `seed_prompt` (#68)."""
    from tuparles import seed_prompt

    return seed_prompt.initial_prompt()


def carryover_context(
    last_text: str,
    age_s: float,
    *,
    enabled: bool,
    window_s: float,
    max_chars: int,
    carried_lang: str | None = None,
    take_lang: str | None = None,
) -> str | None:
    """The decode context to carry from the previous take, or None (#18).

    A recent delivery's tail gives Whisper the left-context a cold-started take
    lacks — the fix for "on vient" → "rien" and for a re-dictation after a
    delete. None when disabled, stale (older than the recency window), or empty.
    Bias-only: the caller appends this to initial_prompt, which only nudges.

    Language gate (2026-11-13 flip forensics): the tail biases the next take's
    decode toward the carried text's language — poison when the new take is in
    the other one (a French mistranslation snowballing into the next English
    take). The context only rides when BOTH languages are known and equal;
    anything unknown drops the hint. When in doubt, drop: a lost context hint
    costs an onset fumble, a poisoned one costs a whole take.
    """
    if not enabled or not last_text or age_s > window_s:
        return None
    if not carried_lang or not take_lang or carried_lang != take_lang:
        return None
    return last_text[-max_chars:].strip() or None


def _compose_prompt(vocab_prompt: str | None, context: str | None) -> str | None:
    """Glossary/dict-seed prompt + carryover context at the TAIL (closest to the
    decode = strongest bias; Whisper keeps the last 224 tokens). Either may be
    None."""
    if not context:
        return vocab_prompt
    return f"{vocab_prompt} {context}" if vocab_prompt else context


def _preload_cuda_libs() -> None:
    """CT2 dlopens cuBLAS/cuDNN at runtime; the pip wheels aren't on the
    loader path, so map them in explicitly before faster_whisper imports."""
    import nvidia.cublas.lib
    import nvidia.cudnn.lib

    for mod in (nvidia.cublas.lib, nvidia.cudnn.lib):
        libdir = Path(next(iter(mod.__path__)))
        for so in sorted(libdir.glob("*.so*")):
            try:
                ctypes.CDLL(str(so), mode=ctypes.RTLD_GLOBAL)
            except OSError:
                pass


class GpuEngine:
    """Persistent large-v3-turbo on CUDA. Load once (~1.6 s), decode forever."""

    supports_partials = True
    active_backend = "gpu"  # ambient engine indicator for the bubble/tray colour
    # large-v3-turbo handles code-switch, so the GPU preview keeps the long
    # context window. (The CPU `base` model needs a shorter one — see below.)
    partial_window_s = PARTIAL_WINDOW_S

    def __init__(self) -> None:
        _preload_cuda_libs()
        from faster_whisper import BatchedInferencePipeline, WhisperModel

        self._model = WhisperModel(
            "large-v3-turbo", device="cuda", compute_type="float16"
        )
        # Final decodes go through the batched pipeline: VAD splits the take
        # into chunks decoded in parallel on the GPU. On long takes this is
        # the difference between ~linear-in-length and ~seconds (the "1 min
        # frozen after a long dictation" bug); on short takes it's a no-op.
        self._batched = BatchedInferencePipeline(model=self._model)
        # Sticky per-take language for the partial path (translation-flip guard).
        self._partial_lang = StickyLanguage()

    def reset_partial_language(self) -> None:
        """Called by the daemon at take start: each take detects fresh."""
        self._partial_lang.reset()

    def transcribe(
        self, audio: np.ndarray, context: str | None = None
    ) -> Transcription:
        """int16 mono 16 kHz → full-quality beam decode, batched. `context` is
        the previous take's tail, carried in for onset left-context (#18)."""
        if audio.size == 0:
            return Transcription("")
        pcm = prepare_pcm(audio)
        language, multilingual = self._decode_language_opts()
        segments, info = self._batched.transcribe(
            pcm,
            batch_size=16,
            beam_size=5,
            vad_filter=True,
            # Some faster-whisper versions pop the chunk limit in place.
            vad_parameters=dict(TUNED_VAD_PARAMETERS),
            # Re-read per decode: `tuparles vocab add` applies to the next
            # take, no restart (like the language setting). Carryover context
            # rides the tail (#18).
            initial_prompt=_compose_prompt(_vocab_prompt(), context),
            language=language,
            multilingual=multilingual,
            # Per-word confidence for the rendered-doubt span model (#23). Modest
            # alignment cost on turbo; gate via a setting if it ever bites.
            word_timestamps=True,
        )
        segs = list(segments)  # consume once: needed for both text and words
        # Post-decode language validation: fix segment-level translation flips.
        selected = settings.get("languages") or []
        segs = self._validate_and_correct_segments(segs, info, selected, audio)
        text = " ".join(s.text.strip() for s in segs).strip()
        return Transcription(
            text,
            language=getattr(info, "language", None),
            language_prob=getattr(info, "language_probability", None),
            words=words_from_segments(segs),
        )

    def _decode_language_opts(self) -> tuple[str | None, bool]:
        """(language, multilingual) from the user's selection, hot-reloaded.
        A language_lock pins it: forced language, no per-segment detection."""
        lock = locked_language()
        if lock:
            return lock, False
        return decode_language_opts(settings.get("languages") or [])

    @property
    def partial_language(self) -> str | None:
        """This take's partials-derived language (the sticky tracker's pick),
        or None while nothing confident has been seen. Read by the daemon
        before the final decode to language-gate the carryover context — the
        only pre-decode signal of what language the take is in."""
        return self._partial_lang.language

    # ── Post-decode language validation (translation-flip guard) ───────────

    def _validate_and_correct_segments(
        self,
        segments: list,
        info,
        selected_languages: list[str],
        audio: np.ndarray,
    ) -> list:
        """Detect and fix segment-level translation flips.

        After a batched multilingual decode, Whisper may mis-detect the
        language on short/noisy segments — producing a coherent sentence in
        an unexpected language (e.g. Chinese output when the user speaks
        French). This checks each segment's detected language against the
        overall dominant detection and re-encodes mismatches, forcing the
        dominant language.

        A segment is considered flipped when its detected language is neither
        in the user's selected set nor the dominant language. `audio` is the
        raw int16 take — the same 16 kHz sample clock the segments' seconds
        map back onto.
        """
        if not segments:
            return segments

        # Determine the dominant language from overall detection.
        dominant = getattr(info, "language", None)
        if not dominant:
            return segments

        sel_set = set(selected_languages) if selected_languages else None

        # Collect indices of flipped segments.
        flipped_indices: list[int] = []
        for i, seg in enumerate(segments):
            seg_lang = getattr(seg, "language", None)
            if seg_lang is None:
                continue
            # Flip = language outside the user's selection AND not dominant.
            if sel_set is not None and seg_lang not in sel_set and seg_lang != dominant:
                flipped_indices.append(i)
            elif sel_set is None and seg_lang != dominant:
                # Auto-detect mode (0 or 100 langs): anything ≠ dominant is suspect.
                flipped_indices.append(i)

        if not flipped_indices:
            return segments

        # Re-encode flipped segments with dominant language forced.
        for i in flipped_indices:
            seg = segments[i]
            start_s = seg.start
            end_s = seg.end
            # Extract audio chunk (samples).
            start_sample = int(start_s * 16000)
            end_sample = int(end_s * 16000)
            chunk = audio[start_sample:end_sample]
            if chunk.size < 160:  # too short to decode meaningfully (~0.01 s)
                continue
            try:
                chunk_segments, _ = self._model.transcribe(
                    prepare_pcm(chunk),
                    beam_size=3,
                    language=dominant,
                    multilingual=False,
                    without_timestamps=True,
                )
                corrected_text = " ".join(
                    s.text.strip() for s in chunk_segments
                ).strip()
                if corrected_text:
                    segments[i] = _replace_segment_text(seg, corrected_text)
            except Exception:
                pass  # keep original on re-encode failure

        return segments

    def transcribe_partial(self, audio: np.ndarray) -> str:
        """Fast greedy decode of the growing buffer for live partials.

        beam_size=1 halves latency; condition_on_previous_text=False keeps
        each partial independent so a mishear can't snowball across calls.
        The final transcribe() re-decodes everything with the full beam.

        No initial_prompt here: greedy decodes on short audio love to echo
        the prompt verbatim ("Glossaire : …" flashing in the bubble). The
        vocabulary bias only needs to land on the final decode.
        """
        if audio.size == 0:
            return ""
        pcm = prepare_pcm(audio)
        language, _multilingual = self._decode_language_opts()
        if language is None:
            # 0 or 2+ selected languages: NEVER per-segment detection here —
            # one mis-picked window flips the preview into translator mode.
            # Sticky + hysteresis instead; None until a confident detection
            # (in-decode detection then, no wrong-token bias).
            language, _ = _sticky_window_language(self._model, self._partial_lang, pcm)
        segments, _ = self._model.transcribe(
            pcm,
            beam_size=1,
            vad_filter=True,
            vad_parameters=TUNED_VAD_PARAMETERS,
            condition_on_previous_text=False,
            without_timestamps=True,
            language=language,
            multilingual=False,
        )
        return sanitize_partial(segments)


class MlxEngine:
    """Persistent large-v3-turbo on Apple Silicon, via mlx-whisper (Metal).

    Same weight family as `GpuEngine`, so a code-switched take hears the same
    model on the Mac that it hears on the 4080. The package is imported lazily:
    a Linux install never resolves `mlx`, and a Mac without the optional group
    falls through to the CPU rung instead of crashing at startup.

    mlx-whisper's `transcribe` detects one language for the whole buffer (the
    upstream Whisper loop, not faster-whisper's per-segment `multilingual`).
    Forcing that language on every window keeps a short partial from flipping
    into translator mode — the same guard the CUDA partial path uses. Word
    timings come back without a probability, so the doubt UI degrades to
    no-dimming, the contract `Transcription.words` already allows.
    """

    supports_partials = True
    supports_incremental = True
    active_backend = "gpu"
    partial_window_s = PARTIAL_WINDOW_S

    def __init__(self, model: str | None = None) -> None:
        import mlx_whisper

        self._mlx = mlx_whisper
        # mlx-whisper's package __init__ re-exports the transcribe FUNCTION
        # over the submodule of the same name (`from .transcribe import
        # transcribe`), so the package attribute is not the module and
        # `mlx_whisper.transcribe.ModelHolder` — the loaded model's home, the
        # only route to a standalone language detection — raised
        # AttributeError. That silently killed every detection here: language
        # came back None, language_prob was None on every take (NULL lang_prob
        # on every history row, 2026-11-13 forensics) and the whole take was
        # left to mlx-whisper's own first-30 s in-decode detection — the
        # wholesale-translation flip. importlib resolves the actual module.
        try:
            self._mlxt: ModuleType | None = importlib.import_module(
                "mlx_whisper.transcribe"
            )
        except Exception:
            self._mlxt = None  # no detection surface; in-decode detection takes over
        name = model or settings.get("mlx_model") or MLX_MODEL
        # Load once. The library's own holder reloads on every call when the
        # caller passes a different dtype; pinning fp16 here matches the CUDA
        # rung and keeps the weights resident.
        mlx_whisper.transcribe(
            np.zeros(SAMPLE_RATE, dtype=np.float32),
            path_or_hf_repo=name,
            verbose=None,
            fp16=True,
            temperature=0.0,
            condition_on_previous_text=False,
        )
        self._repo = name
        self._partial_lang = StickyLanguage()
        self.preview_vote: tuple[str | None, float | None] = (None, None)
        # Set by `_language(final=True)`: the take's confident windows disagreed.
        # Gates the per-segment within-selection repair (see the guard).
        self._take_mixed = False
        self.last_segments: list = []

    def for_take(self) -> "MlxEngine":
        """Share the resident model, never another recording's language state.

        All inference still runs under the controller's single engine lock.
        No import, model load or audio processing happens on the GUI thread.
        """
        decoder = copy.copy(self)
        decoder._partial_lang = StickyLanguage()
        decoder.preview_vote = (None, None)
        decoder._take_mixed = False
        decoder.last_segments = []
        return decoder

    def probe_language(self, audio: np.ndarray) -> str | None:
        """Only strong local evidence can end a phrase group before its budget."""
        if self._forced_language() is not None:
            return None
        language, confidence = self._detect(prepare_pcm(audio))
        return language if confidence is not None and confidence >= 0.85 else None

    def reset_partial_language(self) -> None:
        self._partial_lang.reset()
        self.preview_vote = (None, None)

    @property
    def partial_language(self) -> str | None:
        """This take's partials-derived language (the sticky tracker's pick),
        or None while nothing confident has been seen. Read by the daemon
        before the final decode to language-gate the carryover context — the
        only pre-decode signal of what language the take is in."""
        return self._partial_lang.language

    def _detect(self, pcm: np.ndarray) -> tuple[str | None, float | None]:
        """Raw (language, prob) detection on this buffer — no tracker, no lock.

        One encoder pass per sampled window, and the WHOLE buffer votes: evenly
        spaced 30 s windows each pick their restricted-best language, and the
        plurality (weighted by each window's confidence) wins. One wrong first
        window can no longer decide a long take — that was the 2026-12-07
        failure, a 160 s French take decoded as English because its first
        30 s read en at 0.98. Short buffers keep the single-window path
        exactly. Shared by the final's own detection and the per-segment flip
        validation. Restricted to the user's selected languages via
        `pick_language`; a failed detection reports (None, None) rather than
        crashing a take.
        """
        lang, prob, _mixed = self._detect_vote(pcm)
        return lang, prob

    def _detect_vote(
        self, pcm: np.ndarray, *, multiscale: bool = False
    ) -> tuple[str | None, float | None, bool]:
        """`_detect` plus the flag the repair pass needs: did confident windows
        disagree? A mixed take is the only one where a within-selection segment
        may legitimately be in another language; on a monolingual take the same
        reading is far more likely a flaky window, and re-encoding on it would
        translate good text. "Confident" is the switch bar: borderline readings
        of a quiet take must not mark it mixed and open the repair pass.

        With `multiscale`, the buffer also votes in 10 s and 4 s windows. If
        those scales disagree on a winner, confidence is halved (always below
        the conditioning floor) so the tracker or the acoustic arbiter decides;
        agreement keeps the existing probability scale."""
        if self._mlxt is None:
            return None, None, False
        allowed = settings.get("languages") or []
        specs: list[tuple[list[int], int]] = [
            (_detect_window_starts(pcm.size), LANG_WINDOW_S * SAMPLE_RATE)
        ]
        if multiscale:
            for window_s, cap in (
                (LANG_MEDIUM_WINDOW_S, LANG_MEDIUM_MAX_WINDOWS),
                (LANG_SHORT_WINDOW_S, LANG_SHORT_MAX_WINDOWS),
            ):
                starts = _sample_starts(pcm.size, window_s, cap)
                if starts:
                    specs.append((starts, window_s * SAMPLE_RATE))
        votes: dict[str, float] = {}
        confident: set[str] = set()
        scale_winners: set[str] = set()
        windows = 0
        for starts, window_samples in specs:
            scale_votes: dict[str, float] = {}
            scale_windows = 0
            for start in starts:
                pairs = self._detect_probs(pcm[start : start + window_samples])
                if not pairs:
                    continue
                lang, prob = pick_language(pairs, allowed)
                if lang is None:
                    continue
                votes[lang] = votes.get(lang, 0.0) + float(prob)
                scale_votes[lang] = scale_votes.get(lang, 0.0) + float(prob)
                if float(prob) >= PARTIAL_LANG_SWITCH_CONFIDENCE:
                    confident.add(lang)
                windows += 1
                scale_windows += 1
            if scale_windows:
                scale_winners.add(max(scale_votes, key=scale_votes.__getitem__))
        if not votes or windows == 0:
            return None, None, False
        lang = max(votes, key=votes.__getitem__)
        # Mean per-window confidence for the winner: same scale as one window's
        # raw prob, so the shared PARTIAL_LANG_CONFIDENCE floor keeps meaning.
        prob = votes[lang] / windows
        if len(scale_winners) > 1:
            prob *= 0.5
        return lang, prob, len(confident) > 1

    def _detect_probs(self, pcm: np.ndarray) -> list[tuple[str, float]] | None:
        """The probability table for ONE 30 s window, or None on failure."""
        if self._mlxt is None:
            return None
        try:
            model = self._mlxt.ModelHolder.model
            mel = self._mlx.audio.log_mel_spectrogram(
                pcm, n_mels=model.dims.n_mels, padding=self._mlx.audio.N_SAMPLES
            )
            window = self._mlx.audio.pad_or_trim(mel, self._mlx.audio.N_FRAMES, axis=-2)
            _, probs = model.detect_language(window)
            return [(lang, float(prob)) for lang, prob in dict(probs).items()]
        except Exception:
            return None

    def _language(
        self, pcm: np.ndarray, *, final: bool = False, multiscale: bool = False
    ) -> tuple[str | None, float | None]:
        """(language, detection prob) for this buffer.

        The language_lock or a single selected language forces the pick —
        no detection at all. Zero or several selected: detect on this buffer.
        A PARTIAL feeds the sticky tracker, so one noisy window cannot flip
        the preview. The FINAL decode owns its language: its whole-buffer
        vote (`_detect_vote` samples windows across the take) wins whenever it
        is CONFIDENT — the vote is never one 30 s read, and never the state
        noisy partials locked. When it CONTRADICTS the tracker it needs the
        switch bar, not just the lock floor: a quiet take's whole-buffer vote
        read English audio fr at 0.66 after the tail's own previews had locked
        en at 0.96 (2027-01-01 forensics), and overriding turned the last
        sentence into a French translation. An unconfident vote defers to the
        tracker: stickier than one doubtful read. The full path also votes at
        several window scales (`multiscale`); scales that disagree drop the
        vote below the conditioning floor so the decoder's own confidence
        (`_arbitrate_decode`) can decide instead of a brittle token.
        """
        forced = self._forced_language()
        if forced is not None:
            if not final:
                self.preview_vote = (None, None)
            return forced, None
        detected, prob, mixed = self._detect_vote(pcm, multiscale=multiscale)
        if final:
            # The repair pass reads this: only a take whose confident windows
            # disagree can legitimately hold a segment in another language.
            self._take_mixed = mixed
            current = self._partial_lang.language
            if detected is not None and prob is not None:
                agrees = current is None or detected == current
                if prob >= PARTIAL_LANG_CONFIDENCE and (
                    agrees or prob >= PARTIAL_LANG_SWITCH_CONFIDENCE
                ):
                    return detected, prob
            return current, None
        self.preview_vote = detected, prob
        return self._partial_lang.update(detected, prob), prob

    def _forced_language(self) -> str | None:
        """The decode language configuration pins (language_lock, or exactly
        one selected language), or None when the take is auto/multi-detected."""
        lock = locked_language()
        if lock:
            return lock
        language, _multilingual = decode_language_opts(settings.get("languages") or [])
        return language

    def _decode(
        self,
        pcm: np.ndarray,
        *,
        context: str | None,
        word_timestamps: bool,
        language: str | None,
    ) -> dict:
        result = self._mlx.transcribe(
            pcm,
            path_or_hf_repo=self._repo,
            verbose=None,
            fp16=True,
            temperature=0.0,
            condition_on_previous_text=False,
            word_timestamps=word_timestamps,
            initial_prompt=_compose_prompt(_vocab_prompt(), context),
            language=language,
        )
        # The file path wants the segment list (timestamps); the live path
        # only wants text. Kept on the engine so both read one decode.
        self.last_segments = result.get("segments") or []
        return result

    def _arbitrate_decode(
        self,
        result: dict,
        language: str | None,
        prob: float | None,
        pcm: np.ndarray,
        context: str | None,
        *,
        adopt: bool = True,
    ) -> tuple[dict, str | None, float | None]:
        """Second opinion when the decode itself looks unsure.

        Runs whenever an auto/multi-selected decode's confidence is below
        DECODE_QUALITY_FLOOR, even when LID was confident: a confident LID on
        French-accented English still produced a poor decode (synthetic accent
        trap: fr 0.678 against en 0.730), while a translator-mode decode on the
        real take scored 0.765 against 0.90. Decode the other selected
        language(s) and keep the alternative when its mean word probability
        beats the current decode by both the absolute and relative margin.
        Adopts the corrected language into the sticky tracker so later
        previews and groups follow the correction."""
        quality = _decode_quality(result)
        if quality is None or quality >= DECODE_QUALITY_FLOOR:
            return result, language, prob
        selected = settings.get("languages") or []
        if len(selected) < 2:
            return result, language, prob
        used = language or result.get("language")
        best_quality, best_lang, best_result = quality, used, result
        for alt in (lang for lang in selected if lang != used):
            try:
                alternative = self._decode(
                    pcm, context=context, word_timestamps=True, language=alt
                )
            except Exception:
                continue
            alt_quality = _decode_quality(alternative)
            if alt_quality is None:
                continue
            if (
                alt_quality >= best_quality + DECODE_QUALITY_MARGIN
                and alt_quality >= best_quality * DECODE_QUALITY_RATIO
            ):
                best_quality, best_lang, best_result = alt_quality, alt, alternative
        self.last_segments = best_result.get("segments") or []
        if best_result is result:
            return result, language, prob
        if adopt and best_lang:
            self._partial_lang.adopt(best_lang)
        return best_result, best_lang, None

    # ── Post-decode language validation (translation-flip guard) ───────────
    # Mirrors GpuEngine._validate_and_correct_segments, adapted to mlx-whisper's
    # dict-based segments: the library conditions the WHOLE buffer on one
    # language (no per-segment `multilingual`), so a confident wrong detection
    # on the first ~30 s turned a 154 s all-English take into French —
    # wholesale translation, not mishearing (2026-11-13 forensics). Where
    # GpuEngine reads each segment's language off the decode itself, here the
    # flip check is a fresh detection per segment, gated on the
    # PARTIAL_LANG_SWITCH_CONFIDENCE bar so a short/noisy chunk's flaky
    # detection cannot *cause* a flip while hunting one.

    def _detector_covers(self, selected: set[str]) -> bool:
        """MLX returns scores for every language token, even near-zero ones.

        Check the actual model's vocabulary. With an unknown detector or
        unsupported selection, preserve pick_language's unrestricted fallback.
        """
        if self._mlxt is None:
            return False
        try:
            model = self._mlxt.ModelHolder.model
            tokenizer = self._mlxt.get_tokenizer(
                model.is_multilingual, num_languages=model.num_languages
            )
            return selected.issubset(tokenizer.all_language_codes)
        except Exception:
            return False

    def _validate_and_correct_segments(
        self, result: dict, language: str | None, audio: np.ndarray
    ) -> None:
        """Detect and fix segment-level language mismatches, in place.

        When a repair is possible, re-detect each segment. A segment confidently in the
        take's dominant language is left alone. One confidently in a language
        OUTSIDE the selection was decoded in translator mode toward something
        the user does not speak, and is re-encoded with the dominant forced. A
        segment confidently in another language the user SELECTED is re-encoded
        in its own language (a code-switch, or the flip that translated it —
        forcing the dominant would reproduce the translation) — but only on a
        MIXED take, one whose own confident windows disagreed; on a monolingual
        take that reading is far more likely a flaky window. A forced decode
        needs no validation (the conditioning token is the thing that flips;
        re-encoding with the same forced language would reproduce the same
        text), so this only runs on auto/multi-selected takes. Failures keep
        the original — a correction must never cost the take.
        """
        if self._mlxt is None:
            return
        segments = result.get("segments") or []
        dominant = result.get("language") or language
        if not segments or not dominant:
            return
        selected = settings.get("languages") or []
        sel_set = set(selected) if selected else None
        if sel_set is not None and dominant not in sel_set:
            # The dominant detection itself is unselected (auto mode picked
            # some third language): re-encoding toward it would force exactly
            # the language the user didn't ask for — keep every segment.
            return
        # With a full probability table, pick_language can only return a
        # selected language. On an unmixed take *every* such result is kept,
        # so another encoder pass per segment cannot change the transcript.
        if sel_set and not self._take_mixed and self._detector_covers(sel_set):
            return
        corrected = False
        for seg in segments:
            start_s = float(seg.get("start") or 0.0)
            end_s = float(seg.get("end") or 0.0)
            chunk = audio[int(start_s * SAMPLE_RATE) : int(end_s * SAMPLE_RATE)]
            if chunk.size < SAMPLE_RATE // 100:  # too short to decode (~0.01 s)
                continue
            chunk_pcm = prepare_pcm(chunk)
            seg_lang, seg_prob = self._detect(chunk_pcm)
            if (
                seg_lang is None
                or seg_prob is None
                or seg_prob < PARTIAL_LANG_SWITCH_CONFIDENCE
            ):
                continue
            if seg_lang == dominant:
                continue
            if sel_set is not None and seg_lang not in sel_set:
                # Outside the user's selection: likely a flip or a hallucination
                # into a language they do not use — re-encode toward the take.
                target = dominant
            elif self._take_mixed:
                # The take's confident windows disagreed: this is a genuinely
                # mixed take, and the segment's audio is in another language the
                # user speaks — a code-switch, or the flip that translated it.
                # Re-encode in the segment's own language; forcing the dominant
                # is what translated it in the first place (2026-12-07).
                target = seg_lang
            elif sel_set is None:
                target = dominant  # legacy auto-mode repair, no selection
            else:
                # Monolingual take: a within-selection reading is far more
                # likely a flaky window than a real switch. Leave it alone.
                continue
            try:
                re_encode = self._mlx.transcribe(
                    chunk_pcm,
                    path_or_hf_repo=self._repo,
                    verbose=None,
                    fp16=True,
                    temperature=0.0,
                    condition_on_previous_text=False,
                    initial_prompt=_vocab_prompt(),
                    language=target,
                )
                text = (re_encode.get("text") or "").strip()
                if text:
                    seg["text"] = text
                    # The old words describe the old text; drop them rather
                    # than hand the doubt UI spans that no longer line up.
                    seg["words"] = []
                    corrected = True
            except Exception:
                pass  # keep original on re-encode failure
        if corrected:
            # Keep the dict's text in step with the segments (self.last_segments
            # shares this list, so the file path sees the correction too).
            result["text"] = " ".join(
                s.get("text", "").strip() for s in segments
            ).strip()

    def _speech_chunks(self, audio: np.ndarray) -> list[tuple[int, int]]:
        """Slices between detected pauses, each at least half a second."""
        from tuparles.incremental import _pauses

        pauses = _pauses(audio)
        if not pauses:
            return []
        bounds = [0, *pauses, audio.size]
        merged: list[list[int]] = []
        for a, b in pairwise(bounds):
            if b <= a:
                continue
            if merged and b - a < SAMPLE_RATE // 2:
                merged[-1][1] = b
            else:
                merged.append([a, b])
        if len(merged) > 1 and merged[0][1] - merged[0][0] < SAMPLE_RATE // 2:
            merged[1][0] = merged[0][0]
            merged.pop(0)
        chunks = [(a, b) for a, b in merged if b - a >= SAMPLE_RATE // 2]
        return chunks if len(chunks) >= 2 else []

    def _language_runs(
        self, audio: np.ndarray
    ) -> list[tuple[int, int, str]] | None:
        """Pause-delimited language runs, or None when the buffer reads as one.

        A whole-buffer conditioning token cannot serve a code-switch: on a
        short mixed take (under 30 s there is ONE vote window, so `_take_mixed`
        is false and the per-segment repair is skipped) the dominant language
        translated or dropped the other-language clauses (2027-01-01 synthetic
        forensics). Detect per pause-delimited chunk at the switch bar; only a
        chunk at 0.85 or above can establish a run, unconfident chunks inherit
        the nearest confident run, and fewer than two confident languages means
        the normal single-language path is kept untouched.
        """
        if self._mlxt is None:
            return None
        chunks = self._speech_chunks(audio)
        if not chunks:
            return None
        allowed = settings.get("languages") or []
        labels: list[str | None] = []
        for a, b in chunks:
            pairs = self._detect_probs(prepare_pcm(audio[a:b]))
            lang, prob = pick_language(pairs or [], allowed)
            labels.append(
                lang
                if lang is not None and prob >= PARTIAL_LANG_SWITCH_CONFIDENCE
                else None
            )
        if len({lang for lang in labels if lang}) < 2:
            return None
        # Unconfident chunks join the nearest confident run (previous on a tie).
        for i, label in enumerate(labels):
            if label is not None:
                continue
            left = next(
                (labels[j] for j in range(i - 1, -1, -1) if labels[j]), None
            )
            right = next(
                (labels[j] for j in range(i + 1, len(labels)) if labels[j]), None
            )
            labels[i] = left if left is not None else right
        runs: list[tuple[int, int, str]] = []
        for (a, b), lang in zip(chunks, labels, strict=True):
            if runs and runs[-1][2] == lang:
                runs[-1] = (runs[-1][0], b, lang)
            else:
                runs.append((a, b, lang))
        return runs if len(runs) >= 2 else None

    def _transcribe_runs(
        self,
        audio: np.ndarray,
        runs: list[tuple[int, int, str]],
        context: str | None,
    ) -> Transcription:
        """Decode each language run in its own language and stitch the result."""
        texts: list[str] = []
        durations: dict[str, int] = {}
        segments: list[dict] = []
        qualities: list[tuple[float | None, int]] = []
        for index, (a, b, lang) in enumerate(runs):
            result = self._decode(
                prepare_pcm(audio[a:b]),
                context=context if index == 0 else None,
                word_timestamps=True,
                language=lang,
            )
            run_words = sum(
                len(seg.get("words") or []) for seg in result.get("segments") or []
            )
            qualities.append((_decode_quality(result), max(1, run_words)))
            text = (result.get("text") or "").strip()
            if text:
                texts.append(text)
            durations[lang] = durations.get(lang, 0) + (b - a)
            shift = a / SAMPLE_RATE
            for seg in result.get("segments") or []:
                shifted = dict(seg)
                shifted["start"] = float(seg.get("start") or 0.0) + shift
                shifted["end"] = float(seg.get("end") or 0.0) + shift
                words = []
                for word in seg.get("words") or []:
                    moved = dict(word)
                    for key in ("start", "end"):
                        if moved.get(key) is not None:
                            moved[key] = float(moved[key]) + shift
                    words.append(moved)
                shifted["words"] = words
                segments.append(shifted)
        self.last_segments = segments
        self._take_mixed = True
        dominant = max(durations, key=durations.__getitem__)
        known = [(q, n) for q, n in qualities if q is not None]
        confidence = (
            sum(q * n for q, n in known) / sum(n for _, n in known) if known else None
        )
        return Transcription(
            " ".join(texts).strip(),
            language=dominant,
            language_prob=None,
            words=_words_from_mlx(segments),
            confidence=confidence,
        )

    def transcribe(
        self,
        audio: np.ndarray,
        context: str | None = None,
        *,
        split_languages: bool = True,
    ) -> Transcription:
        if audio.size == 0:
            return Transcription("")
        forced = self._forced_language()
        if forced is None and split_languages:
            runs = self._language_runs(audio)
            if runs is not None:
                return self._transcribe_runs(audio, runs, context)
        pcm = prepare_pcm(audio)
        language, prob = self._language(
            pcm, final=True, multiscale=split_languages
        )
        result = self._decode(
            pcm, context=context, word_timestamps=True, language=language
        )
        if forced is None:
            result, language, prob = self._arbitrate_decode(
                result, language, prob, pcm, context
            )
        # Post-decode language validation: fix segment-level translation flips.
        # Skipped when configuration FORCED the language (lock / single
        # selection): the conditioning token is the thing that flips, and
        # re-encoding with the same forced language would reproduce the same
        # text. Still runs when the take's language came from detection.
        if forced is None:
            self._validate_and_correct_segments(result, language, audio)
        return _transcription_from_mlx(result, language, prob)

    def transcribe_group(
        self, audio: np.ndarray, context: str | None = None
    ) -> Transcription:
        """Decode one pause-group without the per-chunk language sweep.

        The incremental path already tracks the group's language and probes
        pauses for a switch; re-detecting every chunk here would pay encoder
        passes on each committed piece and eat the latency budget.
        """
        return self.transcribe(audio, context, split_languages=False)

    def decode_known_language(self, audio: np.ndarray, language: str) -> Transcription:
        """Decode audio whose language the caller already established."""
        if audio.size == 0:
            return Transcription("")
        result = self._decode(
            prepare_pcm(audio), context=None, word_timestamps=True, language=language
        )
        return _transcription_from_mlx(result, language)

    def transcribe_partial(self, audio: np.ndarray) -> str:
        if audio.size == 0:
            return ""
        pcm = prepare_pcm(audio)
        language, _prob = self._language(pcm, final=False)
        result = self._decode(
            pcm, context=None, word_timestamps=False, language=language
        )
        text = (result.get("text") or "").strip()
        return sanitize_partial([_PartialSeg(text)]) if text else ""


class _PartialSeg:
    """The one field `sanitize_partial` reads when an engine has no per-segment
    confidence. Missing confidence defaults to keep — a rough partial beats a
    blank bubble."""

    def __init__(self, text: str) -> None:
        self.text = text


def _transcription_from_mlx(
    result: dict, language: str | None, probability: float | None = None
) -> Transcription:
    return Transcription(
        (result.get("text") or "").strip(),
        language=result.get("language") or language,
        language_prob=probability,
        words=_words_from_mlx(result.get("segments") or []),
        confidence=_decode_quality(result),
    )


def _decode_quality(result: dict) -> float | None:
    """Mean decode confidence in [0, 1], or None when nothing is measurable.

    Mean per-word probability when the decode returned word timings; otherwise
    exp(mean segment avg_logprob), which lands on a comparable scale (0.78 vs
    0.54 for the 2027-01-01 tail's en/fr decodes, against 0.83 vs 0.60 in word
    probabilities). Used by the acoustic language arbiter."""
    segments = result.get("segments") or []
    probs = [
        float(word["probability"])
        for seg in segments
        for word in (seg.get("words") or [])
        if word.get("probability") is not None
    ]
    if probs:
        return sum(probs) / len(probs)
    logprobs = [
        float(seg["avg_logprob"])
        for seg in segments
        if seg.get("avg_logprob") is not None
    ]
    if logprobs:
        return float(np.exp(np.mean(logprobs)))
    return None


def _words_from_mlx(segments) -> list[Word]:
    """mlx-whisper segments carry word text and timings, not a probability.
    Probability 1.0 is the contract's 'no score' value: the doubt UI dims
    nothing rather than inventing a confidence."""
    words: list[Word] = []
    for seg in segments:
        for w in seg.get("words") or []:
            text = w.get("word")
            if not text:
                continue
            words.append(
                Word(
                    text=text,
                    probability=float(w.get("probability", 1.0)),
                    start=w.get("start"),
                    end=w.get("end"),
                )
            )
    return words


class CpuPartialsEngine:
    """A small whisper on CPU, for live *partials only* (#127). The qwen final
    decode stays the source of truth; this just paints provisional text while
    you speak, so CPU sessions get the streaming preview the GPU has — partials
    degrade GPU-or-CPU like every other feature, never GPU-or-nothing.

    Cheap by construction: faster-whisper is already a core dep and its CT2 CPU
    backend needs no CUDA, so this rides the lean install — only the small model
    weights fetch on first use (like the GPU model). A bounded window + greedy
    beam keep a re-decode well above realtime (`base` ≈ 0.6 s for an 8 s window
    on a laptop CPU), and the daemon's ~1 Hz loop self-paces, so a long window
    just yields fewer partials, never a backlog. Default `base`; drop to `tiny`
    on a low-power box via the `cpu_partials_model` setting.

    Partials ≠ final: this is a different (smaller) model than qwen, so the
    preview can drift slightly from what lands. That's the deal with every
    partial — provisional text the final decode overwrites.
    """

    def __init__(self, model: str | None = None) -> None:
        from faster_whisper import WhisperModel

        name = model or settings.get("cpu_partials_model") or "base"
        self._model = WhisperModel(name, device="cpu", compute_type="int8")
        # Last language this model detected on a partial — the qwen final decode
        # emits no language (it runs --silent), so on CPU this is the only
        # code-switch signal we have. It's the *partials* model's guess, not
        # qwen's, so a signal not ground truth; the final engine reads it (#10).
        self.last_language: str | None = None
        self.last_language_prob: float | None = None
        # Sticky per-take language for the partial path (translation-flip guard).
        self._partial_lang = StickyLanguage()

    def reset_partial_language(self) -> None:
        self._partial_lang.reset()

    def _decode_language_opts(self) -> tuple[str | None, bool]:
        """(language, multilingual) from the user's selection, hot-reloaded.
        A language_lock pins it, same as the GPU rung."""
        lock = locked_language()
        if lock:
            return lock, False
        return decode_language_opts(settings.get("languages") or [])

    @property
    def partial_language(self) -> str | None:
        """This take's partials-derived language (the sticky tracker's pick),
        or None while nothing confident has been seen. Read by the daemon
        before the final decode to language-gate the carryover context."""
        return self._partial_lang.language

    def transcribe_partial(self, audio: np.ndarray) -> str:
        if audio.size == 0:
            return ""
        pcm = prepare_pcm(audio)
        language, _multilingual = self._decode_language_opts()
        prob: float | None = None
        if language is None:
            # Same translation-flip guard as the GPU partial path (see
            # _sticky_window_language) — the small model mis-picks even more.
            language, prob = _sticky_window_language(
                self._model, self._partial_lang, pcm
            )
        segments, info = self._model.transcribe(
            pcm,
            beam_size=1,
            vad_filter=True,
            vad_parameters=TUNED_VAD_PARAMETERS,
            condition_on_previous_text=False,
            without_timestamps=True,
            language=language,
            multilingual=False,
        )
        if language is not None:
            # Conditioned decode: info.language just echoes the token — keep
            # the sticky language + the DETECTION's own confidence instead.
            self.last_language, self.last_language_prob = language, prob
        else:
            self.last_language = getattr(info, "language", None)
            self.last_language_prob = getattr(info, "language_probability", None)
        return sanitize_partial(segments)


class _CpuPartialsMixin:
    """Live-partials behaviour shared by every CPU *final* engine (qwen, whisper.cpp).

    The final CPU engines can't cheaply stream their own preview (qwen is a fresh
    process per utterance; whisper.cpp streaming is broken on CPU — Android #4),
    so both paint the live bubble from one small faster-whisper (`CpuPartialsEngine`,
    #127), built lazily on the first partial and opt-out via `cpu_partials_enabled`.
    If it can't load (e.g. no network on first use), partials degrade silently to a
    waveform-only bubble rather than crashing a take. Sharing this is the whole
    reason both CPU rungs feel identical while you speak; only the final decode
    differs. The mixin also exposes `self._partials` so a final engine can borrow
    the small model's last language detection as its code-switch signal (#10)."""

    active_backend = "cpu"

    def __init__(self, partials_factory=CpuPartialsEngine) -> None:
        self._partials_factory = partials_factory
        self._partials: CpuPartialsEngine | None = None  # built lazily
        self._partials_failed = False  # small model couldn't load → waveform-only

    @property
    def supports_partials(self) -> bool:
        """Opt-in (default on): the extra small model is worth it for the live
        preview, but a low-power box can turn it off. Optimistic — if enabled
        but the model later fails to load, `transcribe_partial` degrades to ''
        (waveform-only) rather than crashing a take."""
        return bool(settings.get("cpu_partials_enabled"))

    @property
    def partial_window_s(self) -> int:
        """Short tail (default 6 s) so the `base` model's one-language-per-window
        detection tracks the *current* language instead of a French-dominant past
        (#3 follow-up). Hot-reloaded — retune without a restart."""
        return int(settings.get("cpu_partials_window_s") or PARTIAL_WINDOW_S)

    def reset_partial_language(self) -> None:
        # Best-effort: the small model builds lazily; before it exists there
        # is no sticky state to clear.
        if self._partials is not None:
            self._partials.reset_partial_language()

    @property
    def partial_language(self) -> str | None:
        """The small partials model's sticky language for this take, or None
        (nothing built / nothing confident yet). Read by the daemon before the
        final decode to language-gate the carryover context — never builds the
        small model just to answer."""
        return self._partials.partial_language if self._partials is not None else None

    def _decode_language_opts(self) -> tuple[str | None, bool]:
        """(language, multilingual) from the user's selection, hot-reloaded.
        A language_lock pins it. (The CPU final engines take no per-segment
        `multilingual`; the tuple is read for its language half.)"""
        lock = locked_language()
        if lock:
            return lock, False
        return decode_language_opts(settings.get("languages") or [])

    def transcribe_partial(self, audio: np.ndarray) -> str:
        if self._partials_failed or not settings.get("cpu_partials_enabled"):
            return ""
        if self._partials is None:
            try:
                self._partials = self._partials_factory()
            except Exception as exc:
                print(
                    f"CPU partials model unavailable ({str(exc)[:120]}); waveform-only"
                )
                self._partials_failed = True
                return ""
        return self._partials.transcribe_partial(audio)


class QwenCpuEngine(_CpuPartialsMixin):
    """Fallback: vendored qwen-asr C binary, fresh process per utterance
    (weights are mmap'd, spawn costs ~0.65 s). Live partials come from the shared
    `_CpuPartialsMixin` (a small faster-whisper, #127). qwen takes no prompt, so it
    can't be vocab-biased — the reason whisper.cpp (#4) exists as the other CPU
    rung: same partials, but a promptable final decode that restores glossary bias.
    """

    def transcribe(
        self, audio: np.ndarray, context: str | None = None
    ) -> Transcription:
        # context is GPU-only (the qwen binary takes no prompt); accepted for a
        # uniform engine interface, ignored here (#18). Same for the
        # language_lock: the binary has no language argument, so the lock can
        # only reach this rung's partials (the small model honours it) — the
        # qwen final stays auto-detect, the documented ceiling of this rung.
        if audio.size == 0:
            return Transcription("")
        # Close the temp file before writing/reading it by name: Windows forbids
        # reopening a temp file whose handle is still open (PermissionError), so
        # mkstemp + close the fd, then write the WAV and hand the path to qwen,
        # and clean up by hand. Identical behaviour on Linux/macOS.
        fd, tmp_name = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            # Route qwen through the shared decode-prep too (#131): it used to
            # write the raw int16 buffer — the one engine that bypassed
            # normalization. Normalize on CPU, then back to int16 for the WAV the
            # C binary reads, so every rung conditions audio identically now.
            _write_wav(tmp_path, to_int16(prepare_pcm(audio)))
            result = subprocess.run(
                [
                    str(QWEN_BINARY),
                    "-d",
                    str(QWEN_MODEL_DIR),
                    "-i",
                    str(tmp_path),
                    "-t",
                    str(QWEN_THREADS),
                    "--silent",
                ],
                capture_output=True,
                text=True,
                timeout=120,
            )
        finally:
            tmp_path.unlink(missing_ok=True)
        if result.returncode != 0:
            raise RuntimeError(f"qwen_asr failed: {result.stderr.strip()[:500]}")
        # qwen emits no language, so borrow the partials model's last detection
        # as the take's code-switch signal (None when partials are off). Honest
        # about provenance: it's the small model's guess, not qwen's (#10).
        return Transcription(
            result.stdout.strip(),
            language=getattr(self._partials, "last_language", None),
            language_prob=getattr(self._partials, "last_language_prob", None),
        )


def _default_whispercpp_model(name: str):
    """Build the real whisper.cpp model (pywhispercpp). Isolated so the engine's
    decode logic is testable with a fake factory — and so the heavy, optional
    native import is lazy: it lives in the `whispercpp` poetry group, absent from
    the lean/GPU install, and only fires the moment this rung is actually chosen
    (load_engine catches the ImportError and falls back to qwen)."""
    from pywhispercpp.model import Model

    # n_threads at construction so every decode reuses it; logs muted (ggml is
    # chatty at load). `name` resolves a ggml weight by name (fetched + cached)
    # or an absolute path to a .bin.
    return Model(
        name,
        n_threads=WHISPERCPP_THREADS,
        print_realtime=False,
        print_progress=False,
        redirect_whispercpp_logs_to=None,
    )


class WhisperCppEngine(_CpuPartialsMixin):
    """The promptable CPU rung (#4): whisper.cpp via pywhispercpp.

    Why it exists *alongside* qwen, sharing the same partials: qwen takes no
    prompt, so the personal glossary + carryover context can't bias its decode
    (the documented "pipeline" → "payplane" fumble). whisper.cpp honours
    `initial_prompt`, so this rung restores on CPU exactly the vocab bias the GPU
    path has — same small-model live preview (`_CpuPartialsMixin`), a *promptable*
    final decode. It is also the portable engine: ggml does runtime SIMD dispatch,
    so the one source runs on no-AVX2 x86 AND ARM NEON where qwen's -march=native
    build can't (#9) — the reason it's the public CPU-rung host on the Pi 5
    (docs/research/2026-06-28-stt-host-decision.md).

    Optional + lazy: pywhispercpp lives in the `whispercpp` poetry group, so the
    lean/GPU install never pays for the native build. `load_engine()` prefers this
    over qwen only when it imports AND a model loads; otherwise qwen — GPU-or-CPU,
    never GPU-or-nothing, all the way down the gradient. The whisper.cpp model is
    injectable (`model_factory`) so the prompt/language logic is tested without the
    native lib; the real WER-vs-qwen bar is measured on real hardware (#5b/#19),
    not asserted here.
    """

    def __init__(
        self,
        model: str | None = None,
        *,
        model_factory=None,
        partials_factory=CpuPartialsEngine,
    ) -> None:
        super().__init__(partials_factory=partials_factory)
        name = model or settings.get("whispercpp_model") or WHISPERCPP_MODEL
        # Resolve the real factory at call time (module global, not a frozen
        # default) so a test can inject a fake and the chooser path is patchable.
        self._model = (model_factory or _default_whispercpp_model)(name)

    def transcribe(
        self, audio: np.ndarray, context: str | None = None
    ) -> Transcription:
        """Promptable final decode — the whole reason this rung exists. The
        glossary/dict-seed prompt + the previous take's carryover context ride
        `initial_prompt` (#68/#18), exactly like the GPU path; that's the bias
        qwen structurally can't take."""
        if audio.size == 0:
            return Transcription("")
        pcm = prepare_pcm(audio)
        language, _multilingual = self._decode_language_opts()
        # whisper.cpp has no per-segment `multilingual` flag (that's a
        # faster-whisper extension), so we can't follow a mid-sentence switch the
        # way the GPU does. "auto" lets it detect per decode (the best this binding
        # offers); a single forced language still pins when the user picked exactly
        # one. Honest limitation — the GPU rung remains the code-switch ceiling.
        segments = self._model.transcribe(
            pcm,
            language=language or "auto",
            initial_prompt=_compose_prompt(_vocab_prompt(), context) or "",
        )
        text = " ".join(seg.text.strip() for seg in segments).strip()
        # Borrow the partials model's last detection as the code-switch signal,
        # same as qwen (#10) — honest about provenance (the small preview model's
        # guess, not the final decode's). whisper.cpp can report its own detected
        # language, but the binding's surface for it varies across versions; revisit
        # if the per-decode language proves worth the version-coupling.
        return Transcription(
            text,
            language=getattr(self._partials, "last_language", None),
            language_prob=getattr(self._partials, "last_language_prob", None),
        )


def cpu_preference() -> str | None:
    """Why the settings want the CPU right now, or None for "use the GPU".

    "prefer_cpu" — the user asked to leave the card alone (#137).
    "battery" — `battery_aware` is on and the machine is discharging; the GPU
    would drain it for a faster decode nobody asked to pay for.

    Both are *preferences*: reversible the moment they lift. A GPU that failed
    is tracked separately by ResilientEngine and is never revived from here.
    """
    if settings.get("prefer_cpu"):
        return "prefer_cpu"
    if settings.get("battery_aware") and power.on_battery():
        return "battery"
    return None


def _cpu_fallback_factory():
    """The CPU rung chooser: prefer the promptable whisper.cpp engine when it's
    installed AND a model loads, else qwen. Restores glossary bias on CPU where
    available, degrades to qwen where not — never X-or-nothing. Lazy by design:
    the pywhispercpp import only fires here, when the CPU rung is actually built
    (GPU dead or absent), so the GPU/lean path never imports the native lib."""
    try:
        return WhisperCppEngine()
    except Exception as exc:
        print(f"whisper.cpp CPU rung unavailable ({str(exc)[:120]}); qwen-asr CPU")
        return QwenCpuEngine()


GPU_RETRY_S = 60.0  # min gap between retries of a GPU that was absent at startup


def nvidia_driver_loaded() -> bool:
    """Cheap "could CUDA work now?" gate: the kernel module is loaded. Linux
    only; elsewhere answer True and let the throttle bound the retries."""
    if not sys.platform.startswith("linux"):
        return True
    return Path("/proc/driver/nvidia/version").exists()


def _default_gpu_factory():
    """The CUDA engine, in a child process when idle unload is on (the only way
    the dGPU can power down between takes — see gpu_worker.py), in-process when
    it is off (`gpu_idle_unload_s` = 0: resident, no pipe, no spawn)."""
    try:
        idle = float(settings.get("gpu_idle_unload_s") or 0)
    except (TypeError, ValueError):
        idle = 0.0
    if idle > 0:
        from tuparles.gpu_proc import GpuProcessEngine

        return GpuProcessEngine()
    return GpuEngine()


class ResilientEngine:
    """GPU engine with mid-session recovery.

    A laptop suspend/resume invalidates the CUDA context: the model loads
    fine at startup and decodes for hours, then every decode throws after a
    sleep (the daemon holds a stale context even though `nvidia-smi` and
    fresh processes are fine). The old design only fell back to CPU at *load*
    time, so a post-resume context death meant every take silently yielded
    nothing.

    On a decode failure we rebuild the GPU engine once — a fresh CUDA context
    in the same process (~1.6 s), which is exactly what recovers from
    suspend/resume — and retry. Only if that also fails is the GPU genuinely
    gone, so we drop to qwen-CPU for the rest of the session. Either way a
    take never silently produces nothing.

    Factories are injectable so the recovery logic is testable without a GPU.
    """

    def __init__(
        self, gpu_factory=_default_gpu_factory, cpu_factory=_cpu_fallback_factory
    ) -> None:
        self._gpu_factory = gpu_factory
        self._cpu_factory = cpu_factory
        self._cpu = None  # built lazily, only when CPU actually serves a take
        # Which preference holds us on CPU ("prefer_cpu" | "battery"), for the
        # log line and the toast; None when not on CPU by preference.
        self._preference_source = cpu_preference()
        self._on_cpu = self._preference_source is not None
        # WHY we are on CPU, not just that we are: a preference can be undone,
        # a dead card cannot. Without this, toggling "prefer CPU" off would try
        # to resurrect a GPU that genuinely died and break every take after.
        self._on_cpu_reason = "preference" if self._on_cpu else None
        # Never construct the CUDA engine when asked to stay off the card:
        # GpuEngine() preloads the CUDA libs and allocates VRAM *in its
        # constructor*, so "build it, then fall back" would still take the
        # memory the user is trying to leave free. Lazy is the whole feature.
        # A card that is absent at startup (hybrid laptop in `prime-select intel`,
        # driver not loaded yet) is not a dead card: stay a ResilientEngine on
        # CPU and retry on later takes (`_retry_gpu`). Returning a bare CPU
        # engine from `load_engine` instead pinned the daemon to CPU for days
        # after the driver came back.
        self._gpu_retry = False
        self._gpu_error: str | None = None
        self._last_gpu_try = time.monotonic()
        self._gpu = None
        if not self._on_cpu:
            try:
                self._gpu = gpu_factory()
            except Exception as exc:
                self._mark_gpu_failed(exc)
                print(
                    f"GPU engine unavailable ({str(exc)[:120]}); CPU for now, "
                    f"the GPU is retried on a later take"
                )
        # Idle unload (setting `gpu_idle_unload_s`): after N s with no GPU decode
        # the CUDA engine is dropped so the dGPU can power down; the next take
        # rebuilds it lazily (warm() starts that while the user is still
        # speaking). `_busy` keeps the timer from pulling the card mid-decode.
        self._state_lock = threading.RLock()
        self._idle_released = False
        self._busy = 0
        self._last_gpu_use = time.monotonic()
        self._idle_timer: threading.Timer | None = None
        self._arm_idle()

    @property
    def engine_name(self) -> str:
        """Backend that actually served the last decode (for telemetry).

        Names the rung that really decoded — whisper.cpp or qwen, whichever
        `_cpu_fallback_factory` picked. This used to hardcode qwen, which was a
        rare white lie when CPU meant "the GPU died"; now that CPU can be the
        deliberate choice, it would be the common case.
        """
        if not self._on_cpu:
            return "GpuEngine"
        return type(self._cpu).__name__ if self._cpu is not None else "CpuEngine"

    @property
    def active_backend(self) -> str:
        """ "gpu" | "cpu" — which silicon is live. Drives the bubble/tray colour
        (green=GPU, blue=CPU). The fallback is sticky for the session, so this
        flips to "cpu" exactly when the GPU has truly given up and stays there."""
        return "cpu" if self._on_cpu else "gpu"

    @property
    def cpu_reason(self) -> str | None:
        """Why we're on CPU, for the user: "battery" | "preference" (Réglages'
        prefer-CPU) | "failure" (the card died) | None while on GPU."""
        if not self._on_cpu:
            return None
        if self._on_cpu_reason == "preference":
            return "battery" if self._preference_source == "battery" else "preference"
        return self._on_cpu_reason

    @property
    def gpu_wanted_unused(self) -> bool:
        """True when the GPU is wanted (no CPU preference, not on battery
        saving) yet is not serving takes: the card is absent or died. The
        daemon turns this into a desktop notification; a deliberate CPU choice
        (`cpu_reason` "preference"/"battery") is never a warning."""
        return self._on_cpu and self._on_cpu_reason == "failure"

    @property
    def gpu_error(self) -> str | None:
        """Short reason the GPU could not be used, for the notification."""
        return self._gpu_error if self.gpu_wanted_unused else None

    @property
    def supports_partials(self) -> bool:
        # The daemon probes this once at take start, which makes it the natural
        # place to honour a freshly flipped preference — otherwise the take you
        # toggle on would still run its live previews against the card you just
        # asked us to release.
        self._sync_cpu_preference()
        # On GPU: whenever a live context exists. After a sticky fallback: defer
        # to the CPU engine, which now streams via its own small model (#127).
        if self._on_cpu:
            return self._cpu_engine().supports_partials
        # An idle-unloaded GPU is about to be warm again (warm() ran at take-arm),
        # so live previews stay on; they simply start once the model is back.
        return self._gpu is not None or self._idle_released

    @property
    def partial_window_s(self) -> int:
        # The CPU backend wants a shorter window than the GPU (code-switch language
        # tracking, #3 follow-up). Follow the live backend so the daemon's tail
        # length always matches whichever silicon is decoding.
        if self._on_cpu:
            return self._cpu_engine().partial_window_s
        return PARTIAL_WINDOW_S

    @property
    def partial_language(self) -> str | None:
        """The live backend's partials-derived language, or None. Read-only by
        construction: an unbuilt backend has no sticky state to read, and we
        never construct one just to answer (the CPU engine is heavy, lazy)."""
        target = self._cpu if self._on_cpu else self._gpu
        return getattr(target, "partial_language", None) if target else None

    def transcribe(
        self, audio: np.ndarray, context: str | None = None
    ) -> Transcription:
        self._sync_cpu_preference()
        # `_gpu is None` is now reachable without a fallback having happened —
        # the preference leaves it unbuilt — so belt-and-braces it here rather
        # than trusting the two flags to stay in step.
        if not self._on_cpu and self._gpu is None and self._idle_released:
            self._ensure_gpu()  # the final decode WAITS for the card, never CPU
        if self._on_cpu or self._gpu is None:
            return self._cpu_engine().transcribe(audio, context)
        gpu = self._gpu
        self._enter_gpu()
        try:
            return gpu.transcribe(audio, context)
        except Exception as exc:
            print(f"GPU decode failed ({str(exc)[:120]}); rebuilding CUDA context")
            if self._rebuild_gpu() and self._gpu is not None:
                try:
                    return self._gpu.transcribe(audio, context)
                except Exception as exc2:
                    print(f"GPU still failing ({str(exc2)[:120]}); CPU fallback")
                    self._gpu_error = str(exc2)
            self._mark_gpu_failed()
            return self._cpu_engine().transcribe(audio, context)
        finally:
            self._exit_gpu()

    def reset_partial_language(self) -> None:
        # Reset BOTH backends, not just the live one (2026-07-16). A take that
        # STARTS on GPU but falls back to CPU mid-take would otherwise carry the
        # PREVIOUS take's sticky language on the already-built CPU engine — the
        # translation-flip guard leaking across the fallback boundary. So clear
        # the GPU (when a context exists) AND the CPU — but only if the CPU
        # engine is ALREADY built: never force-load the heavy fallback just to
        # reset it (an unbuilt CPU engine has no stale state, and a fresh one
        # built by a later fallback starts clean anyway). Best-effort per backend.
        for target in (self._gpu, self._cpu):
            if target is None:
                continue
            try:
                reset = getattr(target, "reset_partial_language", None)
                if callable(reset):
                    reset()
            except Exception:
                pass

    def transcribe_partial(self, audio: np.ndarray) -> str:
        # Partials are frequent and best-effort: never rebuild on one (it would
        # thrash), never fall back — let the final transcribe() drive recovery.
        # After a sticky CPU fallback, partials come from the CPU engine's own
        # small model (#127); before that, from the live GPU context.
        # No _sync_cpu_preference() here on purpose: a plug change mid-take
        # lands at the final decode (transcribe), not per partial.
        try:
            if self._on_cpu:
                return self._cpu_engine().transcribe_partial(audio)
            gpu = self._gpu
            if gpu is None:
                return ""  # unloaded / still warming: previews resume when ready
            self._enter_gpu()
            try:
                return gpu.transcribe_partial(audio)
            finally:
                self._exit_gpu()
        except Exception:
            return ""

    def _sync_cpu_preference(self) -> None:
        """Apply the CPU preference — "prefer CPU", or `battery_aware` while
        discharging — from the next take onward. The battery case behaves
        exactly like the checkbox: unplugging releases the card, plugging back
        in rebuilds it lazily, here, at the next take.

        Turning it **on** drops the CUDA engine so the card is genuinely
        released rather than merely idle — someone else wants the VRAM. It
        rides the same sticky-fallback state a suspend/resume death uses, so
        the bubble colour, telemetry and partials all follow with no second
        mechanism to keep in sync.

        Turning it **off** rebuilds the GPU only if the preference is what put
        us here. If that rebuild fails the card is really gone, so we record
        it as a failure and stop retrying — otherwise every take would pay
        ~1.6 s to rediscover the same dead GPU.
        """
        source = cpu_preference()
        if source and not self._on_cpu:
            self._release_gpu()
            self._on_cpu = True
            self._on_cpu_reason = "preference"
            self._preference_source = source
            if source == "battery":
                print("Sur batterie : décodage CPU, le GPU est libéré (Réglages)")
            else:
                print("CPU préféré (Réglages) : le GPU est libéré")
        elif source and self._on_cpu_reason == "preference":
            self._preference_source = source  # e.g. unplugged with the box ticked
        elif not source and self._gpu_retry:
            self._retry_gpu()
        elif not source and self._on_cpu_reason == "preference":
            self._preference_source = None
            if self._rebuild_gpu():
                self._on_cpu = False
                self._on_cpu_reason = None
                print("Préférence CPU levée (Réglages ou secteur) : retour au GPU")
            else:
                self._mark_gpu_failed()
                print("Préférence CPU levée mais le GPU ne répond pas, on reste CPU")

    def _mark_gpu_failed(self, exc: Exception | None = None) -> None:
        """The one place a session drops to CPU *because the GPU failed*.

        Always retryable: a card that was absent at launch, or whose context
        died after a suspend, can come back (driver loaded, `prime-select`
        switched), and a session stuck on CPU for days is the failure this
        exists to prevent. The retry is gated and throttled (`_retry_gpu`)."""
        self._on_cpu = True
        self._on_cpu_reason = "failure"
        self._gpu_retry = True
        self._last_gpu_try = time.monotonic()
        if exc is not None:
            self._gpu_error = str(exc)

    def _retry_gpu(self) -> None:
        """The GPU failed earlier: look again, cheaply, at take time.

        Gated twice so a box that really has no GPU never pays for it: the
        driver must be loaded (a /proc read, no CUDA touched), and a failed
        attempt waits `GPU_RETRY_S` before the next. Success returns the session
        to the GPU exactly like lifting a CPU preference does.
        """
        now = time.monotonic()
        if now - self._last_gpu_try < GPU_RETRY_S or not nvidia_driver_loaded():
            return
        self._last_gpu_try = now
        if self._rebuild_gpu():
            self._on_cpu = False
            self._on_cpu_reason = None
            self._gpu_retry = False
            self._gpu_error = None
            self._last_gpu_use = now
            print("GPU apparu : retour au GPU")

    # -- idle unload ---------------------------------------------------------

    def _idle_after(self) -> float:
        try:
            return float(settings.get("gpu_idle_unload_s") or 0)
        except (TypeError, ValueError):
            return 0.0

    def _arm_idle(self) -> None:
        """(Re)start the one-shot idle timer. Cheap: a single daemon Timer, no
        polling thread."""
        idle = self._idle_after()
        with self._state_lock:
            if self._idle_timer is not None:
                self._idle_timer.cancel()
                self._idle_timer = None
            if idle <= 0 or self._gpu is None:
                return
            timer = threading.Timer(idle, self._idle_check)
            timer.daemon = True
            self._idle_timer = timer
            timer.start()

    def _enter_gpu(self) -> None:
        with self._state_lock:
            self._busy += 1

    def _exit_gpu(self) -> None:
        with self._state_lock:
            self._busy = max(0, self._busy - 1)
            self._last_gpu_use = time.monotonic()
        self._arm_idle()

    def _idle_check(self) -> None:
        """Timer callback: unload only if the card really has been idle."""
        idle = self._idle_after()
        with self._state_lock:
            if self._gpu is None or self._on_cpu or idle <= 0:
                return
            waited = time.monotonic() - self._last_gpu_use
            if self._busy or waited < idle:
                rearm = True
            else:
                rearm = False
                self._release_gpu()
                self._idle_released = True
                print(
                    f"GPU libéré après {idle:.0f} s d'inactivité (rechargé à la demande)"
                )
        if rearm:
            self._arm_idle()

    def _ensure_gpu(self) -> None:
        """Rebuild an idle-released engine. A failed rebuild means the card is
        really gone: mark the sticky failure fallback like a decode failure."""
        with self._state_lock:
            if self._gpu is not None or self._on_cpu or not self._idle_released:
                return
            t0 = time.monotonic()
            if self._rebuild_gpu():
                self._idle_released = False
                self._last_gpu_use = time.monotonic()
                print(f"GPU rechargé en {time.monotonic() - t0:.1f} s")
            else:
                self._idle_released = False
                self._mark_gpu_failed()
                print("GPU indisponible au rechargement : CPU, nouvel essai plus tard")
        self._arm_idle()

    def warm(self) -> None:
        """Start reloading an idle-released GPU in the background. Called when a
        take is armed, so the model loads while the user speaks and the final
        decode finds it ready. No-op when nothing was released."""
        if self._idle_released and not self._on_cpu:
            threading.Thread(target=self._ensure_gpu, daemon=True).start()

    def _release_gpu(self) -> None:
        """Drop the CUDA engine and the VRAM with it.

        ctranslate2 frees the model on destruction, which only happens while
        nothing else holds a reference — `self._gpu` is the only one the daemon
        keeps. The explicit collect is because that reference may be the last
        of a cycle, and "later" is not good enough when the point is to hand
        the card to another process now.
        """
        gpu, self._gpu = self._gpu, None
        close = getattr(gpu, "close", None)
        if callable(close):  # a child-process engine: exit == the card sleeps
            close()
        del gpu
        gc.collect()

    def _rebuild_gpu(self) -> bool:
        try:
            self._gpu = self._gpu_factory()
            return True
        except Exception as exc:
            self._gpu = None
            self._gpu_error = str(exc)
            return False

    def _cpu_engine(self):
        if self._cpu is None:
            self._cpu = self._cpu_factory()
        return self._cpu


def apple_gpu_available() -> bool:
    """True on Apple Silicon when the optional MLX group is installed.

    Probed by import, not by architecture alone: an Intel Mac, or an arm64 Mac
    whose install skipped `--with mlx`, has no Metal rung and should land on
    the CPU fallback without a traceback at startup.
    """
    if not IS_MACOS:
        return False
    try:
        import mlx_whisper  # noqa: F401
    except ImportError:
        return False
    return True


def load_engine():
    """The best rung this box can actually run.

    Apple Silicon with mlx-whisper installed → `MlxEngine` (Metal, same
    large-v3-turbo family as the CUDA rung). Otherwise the CUDA engine,
    self-healing, with the CPU rung behind it. Never crash at startup, and
    never get stuck with no STT after a suspend/resume. The CPU rung is
    whisper.cpp when installed (promptable, portable), else qwen — chosen by
    `_cpu_fallback_factory`, here and inside ResilientEngine.

    Note that "prefer CPU" is handled *inside* ResilientEngine, not by
    returning a bare CPU engine here. A bare engine has nowhere to notice the
    setting changing back, so the toggle would be one-way: off the GPU forever,
    until a restart. ResilientEngine with a lazily-unbuilt GPU gives us both
    directions and still never touches CUDA while the preference holds. On a
    Mac the preference is moot: there is no CUDA card to lend back, and the
    Metal rung is the GPU.
    """
    if apple_gpu_available() and not settings.get("prefer_cpu"):
        try:
            return MlxEngine()
        except Exception as exc:
            print(f"MLX engine unavailable ({exc}); falling back to CPU rung")
            return _cpu_fallback_factory()
    try:
        return ResilientEngine()
    except Exception as exc:
        print(f"GPU engine unavailable ({exc}); falling back to CPU rung")
        return _cpu_fallback_factory()


def _write_wav(path: Path, audio: np.ndarray) -> None:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(audio.astype(np.int16).tobytes())
