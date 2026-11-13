"""The curated-lexicon reader (tuparles.data.tech_lexicon).

The artifact's content is the reseed script's contract (test_reseed_lexicon);
here we pin the reader's own behaviour: comments/blanks stripped, priority
order kept, and fail-soft to [] — a broken artifact degrades the bias, never
dictation.
"""

from tuparles.data import tech_lexicon


class _ExplodingResource:
    @staticmethod
    def files(*_a, **_k):
        raise OSError("boom")


def test_load_strips_comments_and_keeps_order(tmp_path, monkeypatch):
    artifact = tmp_path / "tech_lexicon.txt"
    artifact.write_text("# header\n\nAlgolia\n  Grok  \n# ai-lab\nKubernetes\n")
    monkeypatch.setattr(tech_lexicon, "DATA_FILE", artifact.name)
    monkeypatch.setattr(tech_lexicon.resources, "files", lambda *_: _Stub(artifact))
    assert tech_lexicon.load() == ["Algolia", "Grok", "Kubernetes"]


class _Stub:
    def __init__(self, path):
        self._path = path

    def joinpath(self, _name):
        return self

    def read_text(self, encoding=None):
        return self._path.read_text(encoding=encoding)


def test_load_fails_soft_on_missing_file(monkeypatch):
    monkeypatch.setattr(tech_lexicon, "resources", _ExplodingResource)
    assert tech_lexicon.load() == []


def test_load_fails_soft_on_non_utf8_artifact(monkeypatch):
    # a hand-mangled artifact must not crash the import (TERMS = load()):
    # UnicodeDecodeError degrades to the same no-bias [] as a missing file.
    class _CorruptResource:
        @staticmethod
        def files(*_a, **_k):
            return _BrokenStub()

    class _BrokenStub:
        def joinpath(self, _name):
            return self

        def read_text(self, encoding=None):
            raise UnicodeDecodeError("utf-8", b"\xff\xfe", 0, 1, "invalid start byte")

    monkeypatch.setattr(tech_lexicon, "resources", _CorruptResource)
    assert tech_lexicon.load() == []


def test_terms_loaded_from_the_real_artifact():
    # the checked-in artifact yields the flagship mishears, in priority order
    assert tech_lexicon.TERMS[:3] == ["Hugging Face", "Grok", "xAI"]
    folded = [t.casefold() for t in tech_lexicon.TERMS]
    assert len(folded) == len(set(folded))  # no duplicates
