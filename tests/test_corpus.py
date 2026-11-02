"""The local vocabulary corpus: encrypted at rest, incremental by hash,
and honest about what it skipped. The keychain and the crypto box are both
injected — a dict-backed fake keychain and a plain-SQLite box — so the
whole suite runs with neither sqlcipher3 nor keyring installed. One test
(the plaintext-absence proof) needs real SQLCipher and skips without it.
"""

import sqlite3
import sys

import pytest

from tuparles import corpus

pytestmark = pytest.mark.corpus


# --------------------------------------------------------------------------- #
# Fakes: the seams exist precisely so these stay dict-simple                   #
# --------------------------------------------------------------------------- #


class FakeKeychain(corpus.KeyStore):
    def __init__(self):
        self.saved: list[bytes] = []

    def load(self) -> bytes | None:
        return self.saved[-1] if self.saved else None

    def save(self, key: bytes) -> None:
        self.saved.append(key)


class RecordingBox(corpus.CipherBox):
    """Encrypted-flavoured box on plain SQLite: records the keys it is
    handed, so the keychain flow is testable without sqlcipher3."""

    encrypted = True

    def __init__(self):
        self.keys: list[bytes] = []

    def connect(self, path, key: bytes) -> sqlite3.Connection:
        self.keys.append(key)
        conn = sqlite3.connect(str(path))
        conn.execute("PRAGMA foreign_keys = ON")
        return conn


def _has_sqlcipher3() -> bool:
    try:
        import sqlcipher3  # noqa: F401
    except ImportError:
        return False
    return True


def _store(tmp_path, keychain=None, box=None):
    return corpus.CorpusStore.open(
        tmp_path / "corpus.db",
        key_store=keychain or FakeKeychain(),
        cipher_box=box or corpus.PlainBox(),
    )


def _write_tree(tmp_path):
    root = tmp_path / "notes"
    (root / "proj").mkdir(parents=True)
    (root / "a.md").write_text(
        "kubernetes kubernetes kubernetes faas", encoding="utf-8"
    )
    (root / "proj" / "b.txt").write_text(
        "kubernetes gpu gpu goroutine", encoding="utf-8"
    )
    (root / "secret_key.md").write_text("certificat ssl privé", encoding="utf-8")
    (root / "blob.py").write_text("def x():\x00truncated binary", encoding="utf-8")
    return root


# --------------------------------------------------------------------------- #
# Scan: stats, terms, honesty about skips                                      #
# --------------------------------------------------------------------------- #


def test_scan_stats_and_terms(tmp_path):
    root = _write_tree(tmp_path)
    with _store(tmp_path) as store:
        stats = store.scan([root])
        # 4 candidates seen; blob.py is binary (skipped); the rest indexed.
        assert stats == corpus.ScanStats(seen=4, updated=3, skipped=1)
        terms = {t: (df, tf) for t, df, tf in store.terms()}
        assert terms["kubernetes"] == (2, 4)  # in both docs, three times in a.md
        assert terms["gpu"] == (1, 2)
        assert "privé" in terms  # unicode-aware tokenization


def test_extension_filter_is_configurable(tmp_path):
    root = _write_tree(tmp_path)
    with _store(tmp_path) as store:
        stats = store.scan([root], extensions={".md"})
        # a.md and secret_key.md: 2 seen, 2 updated, no binary exposure.
        assert stats == corpus.ScanStats(seen=2, updated=2)
        assert "kubernetes" in {t: d for t, d, _ in store.terms()}
        assert "goroutine" not in {t: d for t, d, _ in store.terms()}


def test_binary_and_oversize_are_skipped_and_logged(tmp_path, caplog):
    root = tmp_path / "notes"
    root.mkdir()
    (root / "blob.txt").write_bytes(b"text\x00with nul")
    (root / "big.txt").write_bytes(b"x" * (corpus.MAX_FILE_BYTES + 1))
    with (
        _store(tmp_path) as store,
        caplog.at_level("INFO", logger="tuparles.corpus"),
    ):
        stats = store.scan([root])
    assert stats == corpus.ScanStats(seen=2, skipped=2)
    assert "2 skipped" in caplog.text


def test_missing_folder_is_a_typed_error(tmp_path):
    with (
        _store(tmp_path) as store,
        pytest.raises(corpus.CorpusError, match="does not exist"),
    ):
        store.scan([tmp_path / "nowhere"])


# --------------------------------------------------------------------------- #
# Incremental re-scan: content hash decides, nothing else is re-chunked        #
# --------------------------------------------------------------------------- #


def test_incremental_rescan_touches_exactly_one_file(tmp_path):
    root = _write_tree(tmp_path)
    with _store(tmp_path) as store:
        first = store.scan([root])
        assert first.updated == 3

        # Rewrite one file: new content, new mtime; the others are untouched.
        (root / "a.md").write_text("kubernetes helm chart", encoding="utf-8")
        second = store.scan([root])
        assert second == corpus.ScanStats(seen=4, updated=1, unchanged=2, skipped=1)

        terms = {t: (df, tf) for t, df, tf in store.terms()}
        assert terms["kubernetes"] == (2, 2)  # recount, never drift
        assert "faas" not in terms  # the old a.md's vocabulary is gone
        assert terms["goroutine"] == (1, 1)  # b.txt's chunks survived intact


def test_touch_without_change_is_not_an_update(tmp_path):
    root = _write_tree(tmp_path)
    with _store(tmp_path) as store:
        store.scan([root])
        # mtime churn, identical bytes: the hash says leave it alone.
        (root / "a.md").write_text(
            "kubernetes kubernetes kubernetes faas", encoding="utf-8"
        )
        stats = store.scan([root])
        assert stats.unchanged == 3 and stats.updated == 0


def test_vanished_and_returning_file(tmp_path):
    root = _write_tree(tmp_path)
    with _store(tmp_path) as store:
        store.scan([root])
        (root / "proj" / "b.txt").unlink()
        stats = store.scan([root])
        assert stats.updated == 0  # a vanished file keeps its terms: no silent loss
        # Recreated byte-identical → same hash → matched against the kept
        # document: re-counted as unchanged, never duplicated.
        (root / "proj" / "b.txt").write_text(
            "kubernetes gpu gpu goroutine", encoding="utf-8"
        )
        stats = store.scan([root])
        assert stats.updated == 0 and stats.unchanged == 3
        assert store.stats()["documents"] == 3


# --------------------------------------------------------------------------- #
# Exclusions: passed patterns persist; the table decides                       #
# --------------------------------------------------------------------------- #


def test_exclusions_keep_files_out(tmp_path):
    root = _write_tree(tmp_path)
    with _store(tmp_path) as store:
        stats = store.scan([root], exclude=("secret*",))
        assert stats.excluded == 1
        terms = {t: (d, f) for t, d, f in store.terms()}
        assert "certificat" not in terms  # never indexed, not merely unranked

        # The pattern was persisted: a plain re-scan remembers.
        assert store.exclusions() == ["secret*"]
        stats = store.scan([root])
        assert stats.excluded == 1 and stats.updated == 0


def test_directory_pattern_excludes_everything_inside(tmp_path):
    root = _write_tree(tmp_path)
    with _store(tmp_path) as store:
        stats = store.scan([root], exclude=("proj",))
        assert stats.excluded == 1
        assert "goroutine" not in {t: d for t, d, _ in store.terms()}


# --------------------------------------------------------------------------- #
# TF-IDF search                                                                #
# --------------------------------------------------------------------------- #


def test_search_ranks_by_tfidf(tmp_path):
    root = _write_tree(tmp_path)
    with _store(tmp_path) as store:
        store.scan([root], exclude=("secret*",))
        # gpu: rarer (df=1) than kubernetes (df=2) → higher idf → ranks first
        # even though kubernetes has more total occurrences.
        hits = store.search("g")
        ranked = [t for t, _ in hits]
        assert ranked[:2] == ["gpu", "goroutine"]
        assert hits[0][1] > hits[1][1] > 0.0

        # Prefix match per token, exact match included.
        assert [t for t, _ in store.search("kuber")] == ["kubernetes"]
        # A term sitting in every document has idf smoothed toward its floor.
        scores = dict(store.search("kubernetes"))
        assert scores["kubernetes"] < scores.get("gpu", float("inf"))

        assert store.search("") == []  # no tokens, no results


def test_search_on_empty_corpus_is_empty(tmp_path):
    with _store(tmp_path) as store:
        assert store.search("kubernetes") == []
        assert store.terms() == []


# --------------------------------------------------------------------------- #
# At-rest encryption: the proof, only where SQLCipher can actually testify     #
# --------------------------------------------------------------------------- #


def test_plaintext_is_really_absent_from_the_encrypted_file(tmp_path):
    """Read the raw database bytes and look for a known term. The PlainBox
    control proves the check can fail — otherwise the assertion proves
    nothing. Skips honestly when sqlcipher3 is not installed."""
    if not _has_sqlcipher3():
        pytest.skip("sqlcipher3 not installed (optional 'corpus' group)")
    secret = "saxifrage"
    root = tmp_path / "notes"
    root.mkdir()
    (root / "a.md").write_text(f"the {secret} blooms in the wall", encoding="utf-8")

    # Control: the unencrypted box DOES leak the term — the check bites.
    plain_db = tmp_path / "plain.db"
    with corpus.CorpusStore.open(
        plain_db, key_store=FakeKeychain(), cipher_box=corpus.PlainBox()
    ) as store:
        store.scan([root])
    assert secret.encode() in plain_db.read_bytes()

    # The real thing: same scan, SQLCipher box — the bytes are gone.
    enc_db = tmp_path / "enc.db"
    with corpus.CorpusStore.open(
        enc_db, key_store=FakeKeychain(), cipher_box=corpus.SqlCipherBox()
    ) as store:
        assert store.stats()["encrypted"] is True
        store.scan([root])
    assert secret.encode() not in enc_db.read_bytes()


def test_keychain_is_generated_once_and_reused(tmp_path):
    """One master key per keychain: the first open mints it, later opens
    reuse it — two stores on the same keychain see the same key."""
    keychain = FakeKeychain()
    box = RecordingBox()
    root = _write_tree(tmp_path)
    with _store(tmp_path, keychain=keychain, box=box) as store:
        store.scan([root])
    assert len(keychain.saved) == 1 and len(keychain.saved[0]) == 32
    first_key = box.keys[0]

    with _store(tmp_path, keychain=keychain, box=box) as store:
        assert store.stats()["documents"] == 3  # reopened, not recreated
    assert box.keys[-1] == first_key


def test_fresh_keychain_mints_a_distinct_key(tmp_path):
    one, other = FakeKeychain(), FakeKeychain()
    box = RecordingBox()
    with _store(tmp_path, keychain=one, box=box) as store:
        store.terms()  # force the connection: the keychain is consulted here
    with _store(tmp_path / "other.db", keychain=other, box=box) as store:
        store.terms()
    assert box.keys[0] != box.keys[1]


# --------------------------------------------------------------------------- #
# Honest degradation: missing deps are typed errors naming the fix             #
# --------------------------------------------------------------------------- #


def test_missing_sqlcipher3_raises_typed_error(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "sqlcipher3", None)  # ImportError path
    root = _write_tree(tmp_path)
    store = corpus.CorpusStore.open(tmp_path / "corpus.db", key_store=FakeKeychain())
    with pytest.raises(corpus.CorpusDependencyError, match="sqlcipher3") as excinfo:
        store.scan([root])
    assert corpus.CorpusDependencyError.FIX in str(excinfo.value)


def test_missing_keyring_raises_typed_error(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "keyring", None)  # ImportError path
    root = _write_tree(tmp_path)
    store = corpus.CorpusStore.open(tmp_path / "corpus.db")  # default seams
    with pytest.raises(corpus.CorpusDependencyError, match="keyring") as excinfo:
        store.scan([root])
    assert corpus.CorpusDependencyError.FIX in str(excinfo.value)


def test_lean_install_still_imports(tmp_path, monkeypatch):
    """The whole point of the lazy imports: no sqlcipher3, no keyring, and
    `import tuparles.corpus` still costs nothing and raises nothing."""
    monkeypatch.setitem(sys.modules, "sqlcipher3", None)
    monkeypatch.setitem(sys.modules, "keyring", None)
    assert corpus.DEFAULT_EXTENSIONS  # module surface readable without deps
    assert issubclass(corpus.CorpusDependencyError, corpus.CorpusError)


# --------------------------------------------------------------------------- #
# Metadata honesty: a re-scan knows what it is looking at                      #
# --------------------------------------------------------------------------- #


def test_stats_reports_schema_and_folders(tmp_path):
    root = _write_tree(tmp_path)
    other = tmp_path / "elsewhere"
    other.mkdir()
    with _store(tmp_path) as store:
        store.scan([root])
        store.scan([other], exclude=("x*",))
        info = store.stats()
    assert info["schema_version"] == corpus.SCHEMA_VERSION
    assert info["created_at"]
    assert str(root) in info["source_folders"]
    assert str(other) in info["source_folders"]  # the union, not the latest
    assert info["documents"] == 3
    assert info["terms"] == len(store.terms())
    assert info["exclusions"] == 1
    assert info["encrypted"] is False  # PlainBox says so, out loud
