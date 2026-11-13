"""The downloadable-model ladder for the Réglages « Modèle » page.

Ported from the Android app's `ModelCatalog.kt` (android/.../model/): same shape,
same spirit — one honest line per rung, exact byte sizes, sha256 digests verified
before a download is ever activated, exactly one recommended default.

Pure data — no Qt, no network, no disk. A follow-up bench that revises the
ladder edits `MODELS` alone (the bench lane owns the numbers; the catalog only
carries them), and every rule that matters — unique ids, one recommended, the
digest format — is asserted in `tests/test_model_catalog.py`.

Two backends share the page because the desktop has two model-consuming rungs
(see engine.py):

- ``mlx``         — the Apple Silicon GPU rung. The setting `mlx_model` holds a
  HF repo id (the engine streams/caches it itself) or, once the catalog copy is
  downloaded and verified, an absolute path to the local conversion directory
  (`config.json` + weights, the layout mlx-whisper's `load_model` reads).
- ``whispercpp``  — the CPU rung. The setting `whispercpp_model` holds a
  whisper.cpp model *name* (pywhispercpp fetches it into its own cache) or an
  absolute path to a local `.bin` — which is what a verified catalog download
  provides.

Sizes and digests for the ggml rungs are mirrored verbatim from the Android
catalog (same Hugging Face mirror, ggerganov/whisper.cpp). The MLX rungs were
fetched from the HF API at authoring time (2026-11-13): file size + the git-LFS
`sha256` oid for the weights, and the sha256 of the small `config.json` each
local conversion directory must carry.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Android's mirror — the same ggml files, exact same bytes.
GGML_HF_BASE = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/"
HF_BASE = "https://huggingface.co/"

_BYTES_PER_MB = 1024 * 1024
_BYTES_PER_GB = 1024 * _BYTES_PER_MB
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True)
class ModelFile:
    """One file of a model, with the exact bytes and digest it must have."""

    name: str
    size_bytes: int
    sha256: str


@dataclass(frozen=True)
class ModelSpec:
    """One downloadable on-device whisper model (see the module docstring).

    Attributes:
        id: stable machine key — the persisted selection never stores it, but
            the catalog, the store and the tests all key on it.
        backend: which engine rung consumes it, and so which settings key the
            selection writes: ``"mlx"`` → `mlx_model`, ``"whispercpp"`` →
            `whispercpp_model`.
        label: French-flavoured user-facing name.
        character: honest one-line speed/quality trade-off, Android-style.
        files: the exact byte set, sha256-verified before activation. A ggml
            rung is one `.bin`; an MLX rung is `weights` + `config.json`.
        remote_name: the value the settings key holds while nothing is
            downloaded — a HF repo id (mlx) or a whisper.cpp model name that
            pywhispercpp resolves itself (AVAILABLE_MODELS in 1.5.1 covers every
            ggml rung here, quantized names included).
        repo_id: the HF repo the files fetch from (None = the ggml mirror).
    """

    id: str
    backend: str
    label: str
    character: str
    files: tuple[ModelFile, ...]
    remote_name: str
    repo_id: str | None = None
    recommended: bool = False

    def file(self, name: str) -> ModelFile:
        return next(f for f in self.files if f.name == name)

    @property
    def size_bytes(self) -> int:
        return sum(f.size_bytes for f in self.files)

    @property
    def url(self) -> str:
        """The weights URL. The ggml mirror streams the actual bytes."""
        if self.repo_id is None:
            return GGML_HF_BASE + self.file_for_url
        return HF_BASE + self.repo_id + "/resolve/main/" + self.file_for_url

    @property
    def file_for_url(self) -> str:
        """The name of the big file (the weights; never the tiny config)."""
        return max(self.files, key=lambda f: f.size_bytes).name

    def url_for(self, f: ModelFile) -> str:
        if self.repo_id is None:
            return GGML_HF_BASE + f.name
        return HF_BASE + self.repo_id + "/resolve/main/" + f.name

    @property
    def size_label(self) -> str:
        """Compact French size for the UI: « 466 Mo », « 1,5 Go »."""
        size = self.size_bytes
        if size >= _BYTES_PER_GB:
            return f"{size / _BYTES_PER_GB:.1f}".replace(".", ",") + " Go"
        return f"{round(size / _BYTES_PER_MB)} Mo"


@dataclass(frozen=True)
class CustomModel:
    """The total override: an absolute path typed by an advanced user.

    The desktop engine already accepts a local MLX conversion directory
    (`mlx_model`) or a `.bin` path (`whispercpp_model`); Android has no such
    field, the desktop always has — the page keeps it.
    """

    backend: str
    path: str


def _mlx(
    id: str,
    repo: str,
    label: str,
    character: str,
    weight_name: str,
    weight_size: int,
    weight_sha: str,
    config_size: int,
    config_sha: str,
    recommended: bool = False,
) -> ModelSpec:
    return ModelSpec(
        id=id,
        backend="mlx",
        label=label,
        character=character,
        files=(
            ModelFile(weight_name, weight_size, weight_sha),
            ModelFile("config.json", config_size, config_sha),
        ),
        remote_name=f"mlx-community/{repo}",
        repo_id=f"mlx-community/{repo}",
        recommended=recommended,
    )


def _ggml(
    id: str,
    file_name: str,
    name: str,
    label: str,
    character: str,
    size_bytes: int,
    sha256: str,
) -> ModelSpec:
    return ModelSpec(
        id=id,
        backend="whispercpp",
        label=label,
        character=character,
        files=(ModelFile(file_name, size_bytes, sha256),),
        remote_name=name,
    )


# Ordered by backend then descending footprint, so the page reads as a ladder
# from the recommended default down to the pocket rungs.
MODELS: list[ModelSpec] = [
    _mlx(
        "mlx-large-v3-turbo",
        "whisper-large-v3-turbo",
        "Large v3 turbo",
        "la qualité du GPU par défaut, la même voix des deux côtés",
        "weights.safetensors",
        1_613_977_612,
        "951ed3fc1203e6a62467abb2144a96ce7eafca8fa77e3704fdb8635ff3e7f8a6",
        268,
        "b34fc29e4e11e0a25e812775dd67f4dd16fc2c8eb43d28ae25ff7d660ecb6379",
        recommended=True,
    ),
    _mlx(
        "mlx-small",
        "whisper-small-mlx",
        "Small",
        "le meilleur équilibre GPU quand la carte est petite",
        "weights.npz",
        481_307_592,
        "55b6674c9b339702d486e2b1573839a66f8ec8f821ed2886993ef717a86b09f5",
        266,
        "e8f58e638208af66d5d5d67801259dc7a12d199e971967a9f9d33a8e3635668e",
    ),
    _mlx(
        "mlx-base",
        "whisper-base-mlx",
        "Base",
        "léger, bute sur le vocabulaire technique",
        "weights.npz",
        143_724_204,
        "2f57d5f3ef473054c638961f90716f4ee415e8108de81313eccb2c5fd62eff0b",
        262,
        "737220a6d958b3ad48e78f840fa991556266983c84ea2ca40e413389c62e4c2f",
    ),
    _mlx(
        "mlx-tiny",
        "whisper-tiny-mlx",
        "Tiny",
        "le plus rapide, le plus brouillon",
        "weights.npz",
        74_418_540,
        "0e03a5993d6eea43b07ee2dcc772b0e4cef5bb227257dacc24bf289387d49186",
        262,
        "aaff20ce8f69beddee3fe0cc1e08f4e92f58586cb9f12ba00a6f73cbfec1cb1c",
    ),
    _ggml(
        "ggml-large-v3-turbo-q5_0",
        "ggml-large-v3-turbo-q5_0.bin",
        "large-v3-turbo-q5_0",
        "Large v3 turbo",
        "quasi parfait, le plus lent — pour le différé",
        574_041_195,
        "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2",
    ),
    _ggml(
        "ggml-medium-q5_0",
        "ggml-medium-q5_0.bin",
        "medium-q5_0",
        "Medium",
        "le plus précis du barreau CPU, lent — pour le différé",
        539_212_467,
        "19fea4b380c3a618ec4723c3eef2eb785ffba0d0538cf43f8f235e7b3b34220f",
    ),
    _ggml(
        "ggml-small",
        "ggml-small.bin",
        "small",
        "Small",
        "le meilleur équilibre CPU (~3.4x temps réel sur le Pi 5)",
        487_601_967,
        "1be3a9b2063867b937e64e2ec7483364a79917e157fa98c5d94b5c1fffea987b",
    ),
    _ggml(
        "ggml-base",
        "ggml-base.bin",
        "base",
        "Base",
        "léger, quasi temps réel, bute sur le vocabulaire technique",
        147_951_465,
        "60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe",
    ),
    _ggml(
        "ggml-tiny-q5_1",
        "ggml-tiny-q5_1.bin",
        "tiny-q5_1",
        "Tiny",
        "le plus rapide, le plus brouillon",
        32_152_673,
        "818710568da3ca15689e31a743197b520007872ff9576237bda97bd1b469c3d7",
    ),
]


def recommended() -> ModelSpec:
    """The house default the page flags first (the shipped `mlx_model`)."""
    return next(m for m in MODELS if m.recommended)


def by_id(id_: str | None) -> ModelSpec | None:
    return None if id_ is None else next((m for m in MODELS if m.id == id_), None)


def by_backend(backend: str) -> list[ModelSpec]:
    return [m for m in MODELS if m.backend == backend]


def is_sha256(value: str) -> bool:
    return bool(_SHA256_RE.match(value))
