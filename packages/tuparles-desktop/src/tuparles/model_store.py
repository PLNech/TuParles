"""Download, verify and place the catalog models on disk.

Ported from the Android trio (`ModelStore.kt` + `ModelDownloadState.kt` + the
HTTP streamers) with the same invariants, because the same asymmetric risk
applies on a Mac or a Pi:

- a model counts as installed only when every file is present at its EXACT
  catalog size — a truncated file never masquerades as a model;
- the sha256 gate runs BEFORE activation: unverified bytes are never renamed
  into place, and a failed verify deletes them;
- downloads stream to a `<name>.part` inside the models dir (same filesystem
  as the destination, so the final move is an atomic POSIX rename) — the model
  appears whole or not at all;
- an existing destination is never overwritten silently: the install refuses
  (CONFLICT) unless the caller passes `replace=True` after the user confirmed,
  and even then the old file is only removed once the NEW bytes have verified.

Pure `urllib` + `hashlib` + `pathlib` — no Qt, no engine imports, so every rule
above is unit-testable against a temp directory (and a `file://` URL), and the
download can run on a worker thread without touching the GUI thread.
"""

from __future__ import annotations

import enum
import hashlib
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tuparles.model_catalog import MODELS, ModelFile, ModelSpec

# 512 KiB chunks: small enough that a cancel is noticed ~instantly, large
# enough that the progress callback is not called millions of times.
CHUNK_BYTES = 512 * 1024


class Phase(enum.Enum):
    """The per-model download lifecycle, mirrored from ModelDownloadState.kt.

    A model is either not on disk (IDLE) or its bytes are in flight; once
    verified and moved into place it becomes *installed* (tracked by
    `ModelStore.is_installed`, not a phase here) — READY is the transient
    "just landed" beat.
    """

    IDLE = "idle"
    DOWNLOADING = "downloading"
    VERIFYING = "verifying"
    READY = "ready"
    FAILED = "failed"


class FailReason(enum.Enum):
    """Why a download failed, kept coarse and honest (Android's FailReason)."""

    NETWORK = "network"  # connection dropped / server error
    CHECKSUM = "checksum"  # bytes arrived but the sha256 did not match
    STORAGE = "storage"  # could not write the models dir (space, permissions)
    CANCELLED = "cancelled"  # the user cancelled
    CONFLICT = "conflict"  # a file is already there; nothing was overwritten
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class DownloadState:
    """What the UI renders. `fraction` is 0..1, 0 while the total is unknown."""

    phase: Phase
    bytes_done: int = 0
    bytes_total: int = 0
    reason: FailReason | None = None

    @property
    def fraction(self) -> float:
        if self.bytes_total <= 0:
            return 0.0
        return max(0.0, min(1.0, self.bytes_done / self.bytes_total))

    @property
    def ok(self) -> bool:
        return self.phase is Phase.READY


def sha256_of(path: Path) -> str:
    """Lower-case hex sha256, streamed in chunks (never the model in heap)."""
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(CHUNK_BYTES), b""):
            digest.update(block)
    return digest.hexdigest()


def _discard_staged(staged: dict[str, Path]) -> None:
    """Delete every staged file — nothing partial survives a failure."""
    for p in staged.values():
        try:
            Path(p).unlink(missing_ok=True)
        except OSError:
            pass


class ModelStore:
    """The on-disk home of downloaded models.

    A ggml rung sits flat (`models/ggml-base.bin`, like the Android
    filesDir/models/); an MLX rung is a directory per model
    (`models/mlx-small/weights.npz` + `config.json`) because mlx-whisper's
    `load_model` reads exactly that layout.
    """

    def __init__(self, models_dir: Path) -> None:
        self.models_dir = Path(models_dir)

    # ---- layout -----------------------------------------------------------

    def entry_dir(self, spec: ModelSpec) -> Path:
        return self.models_dir / spec.id if spec.repo_id else self.models_dir

    def dest_for(self, spec: ModelSpec, f: ModelFile) -> Path:
        return self.entry_dir(spec) / f.name

    def selection_value(self, spec: ModelSpec) -> str:
        """What the settings key should hold when this entry is selected with
        a verified local copy present: an absolute path the engine already
        accepts (the conversion directory for MLX, the .bin for whisper.cpp).
        Only meaningful when `is_installed(spec)` — otherwise select with
        `spec.remote_name` and the engine fetches it itself."""
        if spec.repo_id:
            return str(self.entry_dir(spec))
        return str(self.dest_for(spec, spec.file(spec.file_for_url)))

    # ---- status -----------------------------------------------------------

    def is_installed(self, spec: ModelSpec) -> bool:
        """Present at the EXACT expected size, every file. Cheap; the sha256
        was checked at install and the file is never touched after."""
        return all(
            (p := self.dest_for(spec, f)).is_file() and p.stat().st_size == f.size_bytes
            for f in spec.files
        )

    def installed_ids(self) -> set[str]:
        return {m.id for m in MODELS if self.is_installed(m)}

    def total_bytes_used(self) -> int:
        if not self.models_dir.is_dir():
            return 0
        return sum(p.stat().st_size for p in self.models_dir.rglob("*") if p.is_file())

    def delete(self, spec: ModelSpec) -> bool:
        """Remove a model's files. True when something was actually there."""
        gone = False
        for f in spec.files:
            p = self.dest_for(spec, f)
            if p.is_file():
                p.unlink()
                gone = True
        entry = self.entry_dir(spec)
        if entry.is_dir() and entry != self.models_dir and not any(entry.iterdir()):
            entry.rmdir()
        return gone

    # ---- the safety gate --------------------------------------------------

    def install(
        self,
        spec: ModelSpec,
        staged: dict[str, Path],
        *,
        replace: bool = False,
    ) -> DownloadState:
        """Verify every staged file (size then sha256) and only then move it
        into place. On any failure the staged files are deleted and the
        destination is left untouched — an unverified file is never activated.

        `staged` maps each file name to its downloaded path, which must live
        INSIDE the models dir so the final move is a same-filesystem rename.
        """
        # Conflict check first: never overwrite anything, silently or otherwise.
        dests = {f.name: self.dest_for(spec, f) for f in spec.files}
        existing = [n for n, d in dests.items() if d.exists()]
        if existing and not replace:
            _discard_staged(staged)
            return DownloadState(Phase.FAILED, reason=FailReason.CONFLICT)

        # Verify BEFORE destroying anything, the old file included.
        for f in spec.files:
            s = staged.get(f.name)
            if s is None or not Path(s).is_file():
                _discard_staged(staged)
                return DownloadState(Phase.FAILED, reason=FailReason.UNKNOWN)
            if Path(s).stat().st_size != f.size_bytes:
                _discard_staged(staged)
                return DownloadState(Phase.FAILED, reason=FailReason.CHECKSUM)
            if sha256_of(Path(s)) != f.sha256:
                _discard_staged(staged)
                return DownloadState(Phase.FAILED, reason=FailReason.CHECKSUM)

        if not self.models_dir.is_dir():
            try:
                self.models_dir.mkdir(parents=True, exist_ok=True)
            except OSError:
                _discard_staged(staged)
                return DownloadState(Phase.FAILED, reason=FailReason.STORAGE)

        try:
            for f in spec.files:
                dest = dests[f.name]
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.exists():  # only reachable with replace=True, verified above
                    dest.unlink()
                staged[f.name].rename(dest)
        except OSError:
            _discard_staged(staged)
            return DownloadState(Phase.FAILED, reason=FailReason.STORAGE)
        return DownloadState(Phase.READY, spec.size_bytes, spec.size_bytes)


class _Cancelled(Exception):
    """Internal: the cancel poll fired mid-stream."""


def download(
    spec: ModelSpec,
    store: ModelStore,
    *,
    progress: Callable[[DownloadState], None] | None = None,
    cancel: Callable[[], bool] | None = None,
    opener: Callable[..., Any] | None = None,
    replace: bool = False,
) -> DownloadState:
    """Fetch every file of `spec` into staged `.part` paths and install it.

    Runs synchronously (call it from a worker thread in the UI); `progress` is
    called with the live state and `cancel` polled between chunks. `opener` is
    injectable so tests never need a network (they pass a fake). With
    `replace=True` an existing destination is replaced — only ever after the
    user confirmed and the new bytes verified; the default refuses with
    CONFLICT and overwrites nothing.

    Returns the terminal state: READY (installed) or FAILED with a coarse
    reason the UI can state honestly. A cancel leaves nothing behind.
    """
    open_url = opener or urllib.request.urlopen
    total = spec.size_bytes
    report = progress or (lambda _s: None)
    cancelled = cancel or (lambda: False)

    def state(phase: Phase, done: int = 0, reason: FailReason | None = None):
        s = DownloadState(phase, done, total, reason)
        report(s)
        return s

    state(Phase.DOWNLOADING, 0)
    # Conflict before bytes: an existing destination is never overwritten
    # silently. The caller can re-enter with replace=True once the user has
    # confirmed — the old file is then removed only after the new one verified.
    if not replace and any(store.dest_for(spec, f).exists() for f in spec.files):
        return state(Phase.FAILED, 0, FailReason.CONFLICT)
    staged: dict[str, Path] = {}
    done = 0
    try:
        for f in spec.files:
            dest = store.dest_for(spec, f)
            part = dest.with_name(f.name + ".part")
            staged[f.name] = part
            # The .part must exist on the same filesystem as the destination
            # for the install's rename to be atomic — create the parent first
            # (an MLX rung lands in models/<id>/, which may not exist yet).
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                # Opened here, closed by the with below — split only so a
                # local write error is STORAGE while a read error is NETWORK.
                out = open(part, "wb")  # noqa: SIM115
            except OSError:
                return state(Phase.FAILED, done, FailReason.STORAGE)
            try:
                req = urllib.request.Request(spec.url_for(f))
                with open_url(req, timeout=30) as resp, out:
                    while True:
                        if cancelled():
                            raise _Cancelled()
                        chunk = resp.read(CHUNK_BYTES)
                        if not chunk:
                            break
                        out.write(chunk)
                        done += len(chunk)
                        state(Phase.DOWNLOADING, done)
            except OSError:
                # A socket that dies mid-stream usually surfaces as an
                # OSError, not a URLError — still a network failure.
                return state(Phase.FAILED, done, FailReason.NETWORK)
            except _Cancelled:
                raise
            except (urllib.error.URLError, TimeoutError):
                return state(Phase.FAILED, done, FailReason.NETWORK)
    except _Cancelled:
        _discard_staged(staged)
        return state(Phase.FAILED, done, FailReason.CANCELLED)

    state(Phase.VERIFYING, done)
    result = store.install(spec, staged, replace=replace)
    if result.phase is Phase.FAILED:
        return state(Phase.FAILED, done, result.reason)
    return state(Phase.READY, done)


def default_store() -> ModelStore:
    """The repo's models/ home (config.MODELS_DIR); the late import keeps this
    module importable without pulling the desktop config's engine constants."""
    from tuparles.config import MODELS_DIR

    return ModelStore(MODELS_DIR)
