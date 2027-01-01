"""Integration: synthetic language-robustness eval on the real MLX engine.

Opt in on Apple Silicon with local Piper voices and ffmpeg:

    poetry run pytest tests/test_language_robustness_mlx.py -m mlx -q
"""

import importlib.util
import shutil
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.mlx

ROOT = Path(__file__).resolve().parents[1]
_PATH = ROOT / "scripts" / "eval_language_robustness.py"
_SPEC = importlib.util.spec_from_file_location("eval_language_robustness", _PATH)
_MODULE = importlib.util.module_from_spec(_SPEC)
sys.modules.setdefault("eval_language_robustness", _MODULE)
_SPEC.loader.exec_module(_MODULE)


def _mlx_available() -> bool:
    try:
        import mlx_whisper  # noqa: F401
    except Exception:
        return False
    return True


def _piper_available() -> bool:
    if shutil.which("ffmpeg") is None:
        return False
    if not (shutil.which("piper") or importlib.util.find_spec("piper")):
        return False
    voices = _MODULE.VOICES
    return all(
        (voices / name).is_file()
        for name in ("en_US-amy-medium.onnx", "fr_FR-siwis-medium.onnx")
    )


requires_mlx = pytest.mark.skipif(
    not (_mlx_available() and _piper_available()),
    reason="needs Apple Silicon MLX, Piper and its bundled voices",
)


@requires_mlx
def test_synthetic_switch_and_quiet_cases_keep_every_language_segment(tmp_path):
    cases = _MODULE.build_cases(tmp_path)
    rows = _MODULE.evaluate(cases, _MODULE._engine(), ("full", "incremental"))
    failures = _MODULE.failed_gated(rows)
    assert failures == [], failures
