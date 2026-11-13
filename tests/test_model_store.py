"""The download → verify → activate gate, with zero network and zero GPU.

The invariants under test are the ones that protect the user's takes: a bad
sha256 never activates, a truncated file never counts as installed, a cancel
leaves nothing behind, and an existing model file is never overwritten without
an explicit, verified replace. Everything runs against a temp dir with a fake
opener — the real catalog bytes are far too big to fetch in a test.
"""

import hashlib
import urllib.error

from tuparles.model_catalog import ModelFile, ModelSpec
from tuparles.model_store import (
    DownloadState,
    FailReason,
    ModelStore,
    Phase,
    download,
    sha256_of,
)

WEIGHTS = "weights.npz"
GOOD_WEIGHTS = b"fake whisper weights" * 100
GOOD_CONFIG = b'{"n_mels": 80}'
WEIGHTS_SHA = hashlib.sha256(GOOD_WEIGHTS).hexdigest()
CONFIG_SHA = hashlib.sha256(GOOD_CONFIG).hexdigest()


def make_spec(backend="mlx", model_id="fake-small") -> ModelSpec:
    if backend == "mlx":
        return ModelSpec(
            id=model_id,
            backend="mlx",
            label="Fake Small",
            character="un modèle de test, léger et faux",
            files=(
                ModelFile(WEIGHTS, len(GOOD_WEIGHTS), WEIGHTS_SHA),
                ModelFile("config.json", len(GOOD_CONFIG), CONFIG_SHA),
            ),
            remote_name="mlx-community/fake-small",
            repo_id="mlx-community/fake-small",
        )
    return ModelSpec(
        id=model_id,
        backend="whispercpp",
        label="Fake Bin",
        character="un modèle de test, léger et faux",
        files=(ModelFile("ggml-fake.bin", len(GOOD_WEIGHTS), WEIGHTS_SHA),),
        remote_name="fake",
    )


def fake_opener(payloads: dict[str, bytes]):
    """An opener that streams the given bytes per URL, like urlopen would."""

    class Resp:
        def __init__(self, data):
            self._data = data

        def read(self, n):
            out, self._data = self._data[:n], self._data[n:]
            return out

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def opener(request, timeout=30):
        url = request.full_url
        if url not in payloads:
            raise urllib.error.URLError(f"no route to {url}")
        return Resp(payloads[url])

    return opener


def payload_urls(
    spec: ModelSpec, sizes: dict[str, int] | None = None
) -> dict[str, bytes]:
    """Bytes per URL, optionally wrong-sized, with matching content per file."""
    contents = {
        WEIGHTS: GOOD_WEIGHTS,
        "config.json": GOOD_CONFIG,
        "ggml-fake.bin": GOOD_WEIGHTS,
    }
    return {
        spec.url_for(f): contents[f.name][: sizes[f.name]]
        if sizes
        else contents[f.name]
        for f in spec.files
    }


def test_sha256_of_known_vector(tmp_path):
    p = tmp_path / "abc"
    p.write_bytes(b"abc")
    assert sha256_of(p) == hashlib.sha256(b"abc").hexdigest()


def test_download_verifies_and_installs(tmp_path):
    store = ModelStore(tmp_path / "models")
    spec = make_spec()
    states: list[DownloadState] = []
    final = download(
        spec, store, progress=states.append, opener=fake_opener(payload_urls(spec))
    )
    assert final.ok
    assert store.is_installed(spec)
    # Both files landed, verified; no staged .part survives.
    assert not list(store.models_dir.rglob("*.part"))
    assert [s.phase for s in states][-2:] == [Phase.VERIFYING, Phase.READY]
    # Progress walked the full size, in order.
    assert states[0].bytes_done == 0 and states[-1].bytes_done == spec.size_bytes


def test_download_rejects_a_bad_sha256(tmp_path):
    store = ModelStore(tmp_path / "models")
    spec = make_spec()
    # Right size, wrong bytes — the exact trap the gate exists for.
    payloads = payload_urls(spec)
    payloads[spec.url_for(spec.file(WEIGHTS))] = b"x" * len(GOOD_WEIGHTS)
    final = download(spec, store, opener=fake_opener(payloads))
    assert final.phase is Phase.FAILED
    assert final.reason is FailReason.CHECKSUM
    assert not store.is_installed(spec)
    # Nothing partial survived: no destination, no staged bytes.
    assert not [p for p in store.models_dir.rglob("*") if p.is_file()]


def test_download_rejects_a_truncated_transfer(tmp_path):
    store = ModelStore(tmp_path / "models")
    spec = make_spec()
    sizes = {WEIGHTS: len(GOOD_WEIGHTS) - 5, "config.json": len(GOOD_CONFIG)}
    final = download(spec, store, opener=fake_opener(payload_urls(spec, sizes)))
    assert final.reason is FailReason.CHECKSUM
    assert not store.is_installed(spec)


def test_cancel_leaves_nothing_behind(tmp_path):
    store = ModelStore(tmp_path / "models")
    spec = make_spec()
    final = download(
        spec, store, cancel=lambda: True, opener=fake_opener(payload_urls(spec))
    )
    assert final.reason is FailReason.CANCELLED
    assert not store.is_installed(spec)
    assert not list(store.models_dir.rglob("*.part"))


def test_network_failure_is_honest(tmp_path):
    store = ModelStore(tmp_path / "models")
    spec = make_spec()
    final = download(spec, store, opener=fake_opener({}))  # no route to anything
    assert final.reason is FailReason.NETWORK
    assert not store.is_installed(spec)


def test_conflict_refuses_then_replace_verifies_before_destroying(tmp_path):
    store = ModelStore(tmp_path / "models")
    spec = make_spec(backend="whispercpp")
    dest = store.dest_for(spec, spec.files[0])
    dest.parent.mkdir(parents=True)
    dest.write_bytes(b"an older, different model")

    # Default: refuse, touch nothing.
    final = download(spec, store, opener=fake_opener(payload_urls(spec)))
    assert final.reason is FailReason.CONFLICT
    assert dest.read_bytes() == b"an older, different model"

    # Explicit replace: the new bytes verify FIRST, only then the old file goes.
    final = download(spec, store, opener=fake_opener(payload_urls(spec)), replace=True)
    assert final.ok
    assert dest.read_bytes() == GOOD_WEIGHTS
    assert store.is_installed(spec)


def test_install_directly_reports_missing_staged(tmp_path):
    store = ModelStore(tmp_path / "models")
    spec = make_spec()
    result = store.install(spec, {})
    assert result.reason is FailReason.UNKNOWN


def test_install_storage_failure(tmp_path):
    blocked = tmp_path / "blocked"
    blocked.write_text("a file where the models dir should be")
    store = ModelStore(blocked)
    spec = make_spec(backend="whispercpp")
    staged = {spec.files[0].name: tmp_path / "stage.bin"}
    staged[spec.files[0].name].write_bytes(GOOD_WEIGHTS)
    result = store.install(spec, staged)
    assert result.reason is FailReason.STORAGE


def test_is_installed_requires_exact_size(tmp_path):
    store = ModelStore(tmp_path / "models")
    spec = make_spec(backend="whispercpp")
    dest = store.dest_for(spec, spec.files[0])
    dest.parent.mkdir(parents=True)
    dest.write_bytes(GOOD_WEIGHTS[:-1])  # one byte short
    assert not store.is_installed(spec)
    dest.write_bytes(GOOD_WEIGHTS)
    assert store.is_installed(spec)


def test_delete_removes_files_and_empty_dir(tmp_path):
    store = ModelStore(tmp_path / "models")
    spec = make_spec()
    download(spec, store, opener=fake_opener(payload_urls(spec)))
    assert store.delete(spec) is True
    assert not store.is_installed(spec)
    assert not (tmp_path / "models" / spec.id).exists()
    assert store.delete(spec) is False


def test_total_bytes_used(tmp_path):
    store = ModelStore(tmp_path / "models")
    assert store.total_bytes_used() == 0
    spec = make_spec()
    download(spec, store, opener=fake_opener(payload_urls(spec)))
    assert store.total_bytes_used() == spec.size_bytes


def test_selection_value_is_a_path_for_installed_entries(tmp_path):
    store = ModelStore(tmp_path / "models")
    mlx = make_spec()
    ggml = make_spec(backend="whispercpp", model_id="fake-bin")
    assert str(store.entry_dir(mlx)) in store.selection_value(mlx)
    download(ggml, store, opener=fake_opener(payload_urls(ggml)))
    assert store.selection_value(ggml) == str(store.dest_for(ggml, ggml.files[0]))


def test_entry_dir_layout(tmp_path):
    store = ModelStore(tmp_path / "models")
    mlx = make_spec()
    assert store.entry_dir(mlx) == store.models_dir / mlx.id
    ggml = make_spec(backend="whispercpp")
    assert store.entry_dir(ggml) == store.models_dir
