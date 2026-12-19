"""Central knobs. One place to retune when the hardware or taste changes."""

import os
import sys
from pathlib import Path

from tuparles import config_core as _core

SAMPLE_RATE = _core.SAMPLE_RATE
CHANNELS = _core.CHANNELS
NORMALIZE_TARGET_PEAK = _core.NORMALIZE_TARGET_PEAK
NORMALIZE_MAX_GAIN = _core.NORMALIZE_MAX_GAIN
NORMALIZE_SILENCE_FLOOR = _core.NORMALIZE_SILENCE_FLOOR
TRIM_PAD_LEAD_MS = _core.TRIM_PAD_LEAD_MS
TRIM_PAD_TAIL_MS = _core.TRIM_PAD_TAIL_MS
TRIM_MIN_RESULT_S = _core.TRIM_MIN_RESULT_S
TRIM_MAX_REMOVED_FRAC = _core.TRIM_MAX_REMOVED_FRAC
TRIM_RMS_TOP_DB = _core.TRIM_RMS_TOP_DB
TRIM_RMS_FRAME_MS = _core.TRIM_RMS_FRAME_MS
COMPRESS_THRESHOLD_DB = _core.COMPRESS_THRESHOLD_DB
COMPRESS_RATIO = _core.COMPRESS_RATIO
COMPRESS_FRAME_MS = _core.COMPRESS_FRAME_MS
COMPRESS_RELEASE_FRAMES = _core.COMPRESS_RELEASE_FRAMES
COMPRESS_MAX_MAKEUP = _core.COMPRESS_MAX_MAKEUP
LEVEL_NOISE_FLOOR = _core.LEVEL_NOISE_FLOOR
LEVEL_FULL_SCALE = _core.LEVEL_FULL_SCALE
LEVEL_GAMMA = _core.LEVEL_GAMMA
PARTIAL_NO_SPEECH_MAX = _core.PARTIAL_NO_SPEECH_MAX
PARTIAL_AVG_LOGPROB_MIN = _core.PARTIAL_AVG_LOGPROB_MIN
PARTIAL_COMPRESSION_MAX = _core.PARTIAL_COMPRESSION_MAX
PARTIAL_WINDOW_S = _core.PARTIAL_WINDOW_S
PARTIAL_MIN_AUDIO_S = _core.PARTIAL_MIN_AUDIO_S
PARTIAL_PERIOD_S = _core.PARTIAL_PERIOD_S


def _repo_root() -> Path:
    """The git-checkout root — home of vendor/, models/, vocab.txt, docs/.

    Found by walking up to the `.git` marker (a dir in a clone, a file in a
    worktree) rather than a fixed parent index, so it survives the monorepo
    layout (this module lives at packages/tuparles-desktop/src/tuparles/). A
    non-checkout install has no .git; fall back to the package-tree root.
    """
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / ".git").exists():
            return parent
    return here.parents[4] if len(here.parents) > 4 else here.parents[-1]


REPO_ROOT = _repo_root()

# Wayland needs different hotkey and delivery backends than X11 (evdev +
# ydotool/wl-copy instead of pynput + xdotool/xsel). One probe imported by
# both modules so they can never disagree and leave a half-Wayland setup.
IS_WAYLAND = os.environ.get("XDG_SESSION_TYPE") == "wayland"

# macOS has neither X11 nor Wayland. Paste is pbcopy + Cmd+V, and the chord
# is Right Option + Right Command (the built-in keyboard has no right Ctrl).
IS_MACOS = sys.platform == "darwin"

QWEN_BINARY = REPO_ROOT / "vendor" / "qwen-asr" / "qwen_asr"
QWEN_MODEL_DIR = REPO_ROOT / "models" / "qwen3-asr-0.6b"

# Where the Réglages « Modèle » page lands verified downloads (model_store.py):
# the same models/ home qwen uses. Git-ignored (models/), local by construction.
MODELS_DIR = REPO_ROOT / "models"

# Spike result: BLAS plateaus at the P-core thread count on the i9-13900H.
QWEN_THREADS = 14

# whisper.cpp CPU rung (#4): the promptable, portable engine for hosts where
# faster-whisper's CTranslate2 / qwen's -march=native build can't run (no-AVX2
# x86, ARM NEON) — ggml does runtime SIMD dispatch, so one source spans the
# gradient. See docs/research/2026-06-28-stt-host-decision.md. Default model is
# overridable via the `whispercpp_model` setting; threads reuse the qwen-measured
# P-core sweet spot (the same BLAS plateau applies). pywhispercpp resolves a
# bundled ggml weight by name, or pass an absolute path to a .bin.
WHISPERCPP_MODEL = "small"
WHISPERCPP_THREADS = QWEN_THREADS

# Apple Silicon GPU rung. mlx-community ships the same large-v3-turbo weights
# the CUDA rung uses, converted for MLX. Overridable via the `mlx_model`
# setting; an absolute path to a local conversion also works.
MLX_MODEL = "mlx-community/whisper-large-v3-turbo"

# Chatter guard: ignore a SECOND combo-engage within this span of the last one.
# The edge detector (_ComboState._combo_since) already collapses a single
# physical press to one fire, so this only ever suppresses a distinct re-press —
# its sole job is mechanical switch chatter on release→re-press (sub-20 ms).
# It was 0.4 s, which silently ate legitimate rapid toggles (a quick start→stop,
# or stop→start-next): the "press again doesn't register" gap. 0.12 s clears real
# chatter while allowing ~8 toggles/s — fast enough to never feel it.
HOTKEY_DEBOUNCE_S = 0.12

# Combo held at least this long = push-to-talk: releasing stops the take.
# Shorter = a tap → toggle mode, recording continues until the next tap.
HOTKEY_HOLD_S = 0.5

# Personal glossary fed to Whisper as initial_prompt (names, jargon).
VOCAB_FILE = REPO_ROOT / "vocab.txt"
