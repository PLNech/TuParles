"""Local vocabulary corpus — the user's own text, indexed for dictation.

Point TuParles at folders of your writing (notes, repos, docs) and this
module scans them into a vocabulary/inverted-index store that later feeds
the dictation lexicon and TF-IDF analysis. Two house rules shape it:

**Encrypted at rest, or not at all.** The store is a SQLite database
sealed with SQLCipher (the ``sqlcipher3`` package); the 32-byte master key
lives in the OS keychain (``keyring``) and is generated with
``secrets`` on first use. There is deliberately NO silent fallback to
plaintext SQLite: if the crypto deps are missing, the store raises a typed
:class:`CorpusDependencyError` naming the fix (``poetry install --with
corpus``). A plaintext :class:`PlainBox` exists for tests and explicit
opt-in only — silently writing the user's words in the clear would break
the only privacy promise this project makes.

**Every feature degrades gracefully.** The heavy deps live in the optional
``corpus`` poetry group, both crypto seams (:class:`KeyStore`,
:class:`CipherBox`) are injectable, and importing this module costs
nothing — the imports happen lazily inside functions, so the lean install
keeps loading ``tuparles`` unchanged.

The schema is honest about itself: a ``metadata`` table carries the
schema version, creation date and the union of folders ever scanned, so a
re-scan (or a future migration) knows what it is looking at. Re-scans are
incremental by content hash: a file whose sha256 is unchanged is not
re-chunked. We store the *vocabulary index*, not the documents' text —
the smallest thing that answers the analysis questions.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import logging
import math
import re
import secrets
import sqlite3
from collections import Counter
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1

# Keychain coordinates for the master key (one 32-byte hex string).
KEY_SERVICE = "tuparles-corpus"
KEY_NAME = "master-key"

DEFAULT_EXTENSIONS = frozenset({".txt", ".md", ".rst", ".py", ".json"})
MAX_FILE_BYTES = 2 * 1024 * 1024  # cap per file; a corpus is not a backup
CHUNK_WORDS = 200
CHUNK_OVERLAP = 20
BINARY_PROBE_BYTES = 8192

# Unicode-aware simple tokenization: letters/digits/underscore runs,
# casefolded so «Kubernetes» and «kubernetes» are one term.
_WORD = re.compile(r"\w+", re.UNICODE)


class CorpusError(RuntimeError):
    """Something is wrong with the corpus store itself (bad key, bad path)."""


class CorpusDependencyError(CorpusError):
    """An optional corpus dependency (sqlcipher3, keyring) is missing.

    The message names the exact fix so the CLI can print it verbatim."""

    FIX = "poetry install --with corpus"

    def __init__(self, missing: str, reason: str | None = None) -> None:
        detail = f" ({reason})" if reason else ""
        super().__init__(
            f"the corpus feature needs {missing}, which is not available"
            f"{detail}. Fix: {self.FIX}"
        )


# --------------------------------------------------------------------------- #
# Seam 1: the keychain. Real one talks to the OS; tests inject a fake.         #
# --------------------------------------------------------------------------- #


class KeyStore:
    """Where the master key lives. Subclass = another keychain."""

    def load(self) -> bytes | None:
        """The stored key, or None when no key exists yet."""
        raise NotImplementedError

    def save(self, key: bytes) -> None:
        raise NotImplementedError


class KeychainKeyStore(KeyStore):
    """The real thing: one 32-byte key in the OS keychain via `keyring`.

    `keyring` is imported lazily — a missing dep must surface as a typed
    error at use time, not break `import tuparles.corpus` on a lean install."""

    def _module(self):
        try:
            import keyring
        except ImportError as exc:
            raise CorpusDependencyError("keyring", reason=str(exc)) from exc
        return keyring

    def load(self) -> bytes | None:
        try:
            stored = self._module().get_password(KEY_SERVICE, KEY_NAME)
        except CorpusDependencyError:
            raise
        except Exception as exc:  # NoKeyringError, dbus failures, keychain locks
            raise CorpusDependencyError("keyring", reason=str(exc)) from exc
        return bytes.fromhex(stored) if stored else None

    def save(self, key: bytes) -> None:
        try:
            self._module().set_password(KEY_SERVICE, KEY_NAME, key.hex())
        except CorpusDependencyError:
            raise
        except Exception as exc:
            raise CorpusDependencyError("keyring", reason=str(exc)) from exc


# --------------------------------------------------------------------------- #
# Seam 2: the encrypted box. SQLCipher for real; PlainBox for tests only.      #
# --------------------------------------------------------------------------- #


class CipherBox:
    """How a database file gets opened. Subclass = another crypto story."""

    encrypted = False

    def connect(self, path: Path, key: bytes) -> sqlite3.Connection:
        raise NotImplementedError


class SqlCipherBox(CipherBox):
    """SQLCipher via `sqlcipher3`: the whole database file is encrypted.

    The 32-byte master key's hex is fed as the passphrase (the sanctioned
    shortcut — SQLCipher salts it per-database in the file header and runs
    its own PBKDF2 on top, so we do not roll a second KDF at this layer).
    `sqlcipher3` is imported lazily for the same lean-install reason."""

    encrypted = True

    def connect(self, path: Path, key: bytes) -> sqlite3.Connection:
        try:
            import sqlcipher3
        except ImportError as exc:
            raise CorpusDependencyError("sqlcipher3", reason=str(exc)) from exc
        conn = sqlcipher3.connect(str(path))
        try:
            conn.execute(f"PRAGMA key = \"x'{key.hex()}'\"")
            # SQLCipher verifies the key lazily; touch the schema to force it
            # now, so a wrong key is an error here and not three calls later.
            conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
        except sqlite3.DatabaseError as exc:
            conn.close()
            raise CorpusError(
                f"cannot open the corpus database {path} — wrong key or "
                f"corrupt file ({exc})"
            ) from exc
        conn.execute("PRAGMA foreign_keys = ON")
        return conn


class PlainBox(CipherBox):
    """Plain SQLite, no encryption — for tests and nothing else.

    Never the default: a silent plaintext fallback would mean the feature
    "works" while breaking its whole reason to exist."""

    def connect(self, path: Path, key: bytes) -> sqlite3.Connection:
        conn = sqlite3.connect(str(path))
        conn.execute("PRAGMA foreign_keys = ON")
        return conn


# --------------------------------------------------------------------------- #
# The store                                                                    #
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class ScanStats:
    """What one scan pass did. seen == updated + unchanged + skipped + excluded."""

    seen: int = 0  # candidate files (right extension, not excluded)
    updated: int = 0  # hashed, chunked, indexed this pass
    unchanged: int = 0  # sha256 identical — not re-chunked
    skipped: int = 0  # binary-looking or over the size cap
    excluded: int = 0  # matched an exclusion pattern


class CorpusStore:
    """Create-or-open an encrypted vocabulary corpus.

    `CorpusStore.open(path)` is the entry point; both seams are injectable
    for tests (a fake keychain, a plain-SQLite box). The connection — and
    with it the keychain lookup — is deferred to the first operation, so a
    missing dependency surfaces as a :class:`CorpusDependencyError` at scan
    time where the CLI can catch it and print the fix."""

    def __init__(
        self,
        path: Path,
        key_store: KeyStore,
        cipher_box: CipherBox,
    ) -> None:
        self.path = path
        self.key_store = key_store
        self.cipher_box = cipher_box
        self._conn: sqlite3.Connection | None = None

    @classmethod
    def open(
        cls,
        path: str | Path,
        *,
        key_store: KeyStore | None = None,
        cipher_box: CipherBox | None = None,
    ) -> CorpusStore:
        """Create-or-open the corpus at `path` (keychain-backed, encrypted)."""
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        return cls(
            path=p,
            key_store=key_store or KeychainKeyStore(),
            cipher_box=cipher_box or SqlCipherBox(),
        )

    # -- lifecycle ---------------------------------------------------------- #

    def _connection(self) -> sqlite3.Connection:
        if self._conn is None:
            key = b""
            if self.cipher_box.encrypted:
                loaded = self.key_store.load()
                key = loaded if loaded is not None else secrets.token_bytes(32)
                if loaded is None:
                    self.key_store.save(key)
            self._conn = self.cipher_box.connect(self.path, key)
            self._init_schema()
        return self._conn

    def _init_schema(self) -> None:
        conn = self._conn
        assert conn is not None
        with conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS metadata (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS documents (
                    id INTEGER PRIMARY KEY,
                    path TEXT NOT NULL UNIQUE,
                    sha256 TEXT NOT NULL,
                    mtime REAL NOT NULL,
                    size INTEGER NOT NULL,
                    chunk_count INTEGER NOT NULL,
                    scanned_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS chunks (
                    id INTEGER PRIMARY KEY,
                    doc_id INTEGER NOT NULL REFERENCES documents(id)
                        ON DELETE CASCADE,
                    ordinal INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS vocabulary (
                    term TEXT PRIMARY KEY,
                    doc_frequency INTEGER NOT NULL,
                    total_frequency INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS postings (
                    term TEXT NOT NULL,
                    chunk_id INTEGER NOT NULL REFERENCES chunks(id)
                        ON DELETE CASCADE,
                    tf INTEGER NOT NULL,
                    PRIMARY KEY (term, chunk_id)
                );
                CREATE INDEX IF NOT EXISTS idx_postings_term
                    ON postings(term);
                CREATE TABLE IF NOT EXISTS exclusions (
                    pattern TEXT PRIMARY KEY
                );
                """
            )
            row = conn.execute(
                "SELECT value FROM metadata WHERE key = 'schema_version'"
            ).fetchone()
            if row is None:
                conn.executemany(
                    "INSERT INTO metadata(key, value) VALUES (?, ?)",
                    [
                        ("schema_version", str(SCHEMA_VERSION)),
                        ("created_at", _now()),
                    ],
                )

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> CorpusStore:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # -- exclusions --------------------------------------------------------- #

    def add_exclusions(self, patterns: list[str] | tuple[str, ...]) -> None:
        """Persist path patterns to keep out, forever (fnmatch-style)."""
        with self._connection() as conn:
            conn.executemany(
                "INSERT OR IGNORE INTO exclusions(pattern) VALUES (?)",
                [(p,) for p in patterns],
            )

    def exclusions(self) -> list[str]:
        rows = self._connection().execute(
            "SELECT pattern FROM exclusions ORDER BY pattern"
        )
        return [r[0] for r in rows]

    # -- scanning ----------------------------------------------------------- #

    def scan(
        self,
        folders: list[str] | tuple[str, ...],
        exclude: list[str] | tuple[str, ...] = (),
        *,
        extensions: frozenset[str] | set[str] | None = None,
    ) -> ScanStats:
        """Index the text files under `folders`, incrementally by content hash.

        `exclude` patterns are merged with (and persisted into) the store's
        exclusion table, so a re-scan remembers them. Returns per-pass stats;
        per-file skips are logged at DEBUG, the summary at INFO."""
        exts = frozenset(extensions) if extensions is not None else DEFAULT_EXTENSIONS
        for folder in folders:
            if not Path(folder).is_dir():
                raise CorpusError(f"corpus folder does not exist: {folder}")

        conn = self._connection()
        stats = ScanStats()
        # One transaction for the whole pass: either the scan lands or it
        # doesn't — a half-scanned corpus would lie to the next re-scan.
        with conn:
            conn.executemany(
                "INSERT OR IGNORE INTO exclusions(pattern) VALUES (?)",
                [(p,) for p in exclude],
            )
            patterns = [r[0] for r in conn.execute("SELECT pattern FROM exclusions")]
            row = conn.execute(
                "SELECT value FROM metadata WHERE key = 'source_folders'"
            ).fetchone()
            known_folders = json.loads(row[0]) if row else []
            merged_folders = sorted({*known_folders, *(str(Path(f)) for f in folders)})
            conn.execute(
                "INSERT OR REPLACE INTO metadata(key, value) VALUES (?, ?)",
                ("source_folders", json.dumps(merged_folders)),
            )

            for folder in folders:
                root = Path(folder)
                for file_path in sorted(p for p in root.rglob("*") if p.is_file()):
                    rel = file_path.relative_to(root).as_posix()
                    if _is_excluded(file_path, rel, patterns):
                        stats = _tick(stats, "excluded")
                        continue
                    if file_path.suffix.casefold() not in exts:
                        continue  # not corpus material; not a skip worth counting
                    stats = _tick(stats, "seen")
                    try:
                        stat = file_path.stat()
                    except OSError:
                        stats = _tick(stats, "skipped")
                        continue
                    if stat.st_size > MAX_FILE_BYTES:
                        logger.debug("corpus: oversize, skipped %s", file_path)
                        stats = _tick(stats, "skipped")
                        continue
                    try:
                        data = file_path.read_bytes()
                    except OSError:
                        logger.debug("corpus: unreadable, skipped %s", file_path)
                        stats = _tick(stats, "skipped")
                        continue
                    if b"\0" in data[:BINARY_PROBE_BYTES]:
                        logger.debug("corpus: binary, skipped %s", file_path)
                        stats = _tick(stats, "skipped")
                        continue
                    digest = hashlib.sha256(data).hexdigest()
                    seen_row = conn.execute(
                        "SELECT id FROM documents WHERE path = ? AND sha256 = ?",
                        (str(file_path.resolve()), digest),
                    ).fetchone()
                    if seen_row is not None:
                        stats = _tick(stats, "unchanged")
                        continue
                    self._index_document(conn, file_path, data, digest, stat.st_mtime)
                    stats = _tick(stats, "updated")

            # The vocabulary is an aggregate, not a cache: rebuild it ONCE per
            # pass, from the postings, so incremental scans can never let it
            # drift. Per-document recomputation would make a first scan
            # quadratic in corpus size — a 5k-file corpus would re-GROUP-BY
            # the whole postings table five thousand times.
            if stats.updated:
                self._rebuild_vocabulary(conn)

        logger.info(
            "corpus scan: %d seen, %d updated, %d unchanged, %d skipped, %d excluded",
            stats.seen,
            stats.updated,
            stats.unchanged,
            stats.skipped,
            stats.excluded,
        )
        return stats

    def _index_document(
        self,
        conn: sqlite3.Connection,
        file_path: Path,
        data: bytes,
        digest: str,
        mtime: float,
    ) -> None:
        """Store (or replace) one document: chunks, postings, then rebuild the
        aggregate vocabulary for the touched terms' corpus in one honest pass."""
        stored_path = str(file_path.resolve())
        old = conn.execute(
            "SELECT id FROM documents WHERE path = ?", (stored_path,)
        ).fetchone()
        if old is not None:  # changed content: drop the old chunks (postings go
            conn.execute("DELETE FROM documents WHERE id = ?", (old[0],))  # cascading

        tokens = [
            t.casefold() for t in _WORD.findall(data.decode("utf-8", errors="replace"))
        ]
        cur = conn.execute(
            "INSERT INTO documents(path, sha256, mtime, size, chunk_count,"
            " scanned_at) VALUES (?, ?, ?, ?, ?, ?)",
            (stored_path, digest, mtime, len(data), 0, _now()),
        )
        doc_id = cur.lastrowid
        chunk_count = 0
        for ordinal, counts in enumerate(_chunk_counters(tokens)):
            chunk_cur = conn.execute(
                "INSERT INTO chunks(doc_id, ordinal) VALUES (?, ?)",
                (doc_id, ordinal),
            )
            conn.executemany(
                "INSERT OR REPLACE INTO postings(term, chunk_id, tf) VALUES (?, ?, ?)",
                [(term, chunk_cur.lastrowid, tf) for term, tf in counts.items()],
            )
            chunk_count += 1
        conn.execute(
            "UPDATE documents SET chunk_count = ? WHERE id = ?", (chunk_count, doc_id)
        )

    @staticmethod
    def _rebuild_vocabulary(conn: sqlite3.Connection) -> None:
        """Recompute the aggregate vocabulary from the postings, exactly."""
        conn.execute("DELETE FROM vocabulary")
        conn.execute(
            """
            INSERT INTO vocabulary(term, doc_frequency, total_frequency)
            SELECT p.term, COUNT(DISTINCT c.doc_id), SUM(p.tf)
            FROM postings p JOIN chunks c ON c.id = p.chunk_id
            GROUP BY p.term
            """
        )

    # -- reading ------------------------------------------------------------- #

    def terms(self) -> list[tuple[str, int, int]]:
        """The whole vocabulary: (term, doc_frequency, total_frequency),
        most frequent first, alphabetical tiebreak for determinism."""
        rows = self._connection().execute(
            "SELECT term, doc_frequency, total_frequency FROM vocabulary"
            " ORDER BY total_frequency DESC, term ASC"
        )
        return [(r[0], r[1], r[2]) for r in rows]

    def search(self, query: str, top_n: int = 10) -> list[tuple[str, float]]:
        """TF-IDF-ranked terms matching the query (prefix match per token).

        idf = ln((1 + N) / (1 + df)) + 1 — smoothed so a term in every
        document cannot dominate; score = total_frequency × idf, so a term
        must be both present and distinctive to rank. (term, score) pairs,
        best first."""
        conn = self._connection()
        tokens = [t.casefold() for t in _WORD.findall(query)]
        if not tokens:
            return []
        total_docs = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        if total_docs == 0:
            return []
        candidates: dict[str, tuple[int, int]] = {}
        for token in tokens:
            # \w+ terms contain no GLOB metacharacters, so the pattern is safe.
            for term, df, tf_total in conn.execute(
                "SELECT term, doc_frequency, total_frequency FROM vocabulary"
                " WHERE term GLOB ? || '*'",
                (token,),
            ):
                candidates[term] = (df, tf_total)
        scored = [
            (
                term,
                tf_total * (math.log((1 + total_docs) / (1 + df)) + 1.0),
            )
            for term, (df, tf_total) in candidates.items()
        ]
        scored.sort(key=lambda pair: (-pair[1], pair[0]))
        return scored[:top_n]

    def stats(self) -> dict[str, object]:
        """A truthful summary of what is in the store right now."""
        conn = self._connection()
        meta = dict(conn.execute("SELECT key, value FROM metadata"))
        (docs,) = conn.execute("SELECT COUNT(*) FROM documents").fetchone()
        (chunks,) = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()
        (vocab,) = conn.execute("SELECT COUNT(*) FROM vocabulary").fetchone()
        (tokens,) = conn.execute(
            "SELECT COALESCE(SUM(total_frequency), 0) FROM vocabulary"
        ).fetchone()
        return {
            "schema_version": int(meta.get("schema_version", "0")),
            "created_at": meta.get("created_at"),
            "source_folders": json.loads(meta.get("source_folders", "[]")),
            "documents": docs,
            "chunks": chunks,
            "terms": vocab,
            "tokens": tokens,
            "encrypted": self.cipher_box.encrypted,
            "exclusions": len(self.exclusions()),
        }


# --------------------------------------------------------------------------- #
# Helpers                                                                      #
# --------------------------------------------------------------------------- #


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _chunk_counters(
    tokens: list[str], size: int = CHUNK_WORDS, overlap: int = CHUNK_OVERLAP
) -> list[Counter[str]]:
    """Sliding windows of ~`size` words with `overlap` look-back."""
    if not tokens:
        return []
    step = max(1, size - overlap)
    windows = []
    for start in range(0, len(tokens), step):
        windows.append(Counter(tokens[start : start + size]))
        if start + size >= len(tokens):
            break
    return windows


def _is_excluded(file_path: Path, rel: str, patterns: list[str]) -> bool:
    """fnmatch against the name, the relative path, the absolute path, or any
    ancestor directory — so 'node_modules' keeps out everything inside it."""
    candidates = [file_path.name, rel, str(file_path)]
    candidates.extend(p.as_posix() for p in Path(rel).parents)
    for pattern in patterns:
        if any(fnmatch.fnmatch(c, pattern) for c in candidates):
            return True
    return False


def _tick(stats: ScanStats, field: str) -> ScanStats:
    """One more tick in an immutable stats object."""
    return replace(stats, **{field: getattr(stats, field) + 1})
