"""NotebookStore: the plain-file half of Le Carnet (no Qt needed)."""

from pathlib import Path

import pytest

from tuparles import settings
from tuparles.carnet import (
    DEFAULT_DOC,
    NotebookStore,
    default_notebook_dir,
    display_name,
    notebook_dir,
    sanitize_title,
)


def _store(tmp_path: Path) -> NotebookStore:
    return NotebookStore(tmp_path / "carnets")


def test_default_dir_follows_xdg_data_home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    assert default_notebook_dir() == tmp_path / "data" / "tuparles" / "carnet"


def test_default_dir_falls_back_to_home(tmp_path, monkeypatch):
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert default_notebook_dir() == tmp_path / ".local/share/tuparles/carnet"


def test_notebook_dir_honours_setting(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    assert notebook_dir() == default_notebook_dir()
    settings.put("notebook_dir", "")
    assert notebook_dir() == default_notebook_dir()
    target = tmp_path / "mes carnets"
    settings.put("notebook_dir", str(target))
    assert notebook_dir() == target


def test_ensure_default_creates_bloc_once(tmp_path):
    store = _store(tmp_path)
    store.ensure_default()
    path = tmp_path / "carnets" / "bloc.md"
    assert path.exists()
    assert path.read_text(encoding="utf-8") == ""
    path.write_text("déjà là", encoding="utf-8")
    store.ensure_default()
    assert path.read_text(encoding="utf-8") == "déjà là"


def test_list_docs_puts_bloc_first_then_case_insensitive_order(tmp_path):
    store = _store(tmp_path)
    store.ensure_default()
    for name in ("zèbre", "Alpha", "beta"):
        store.create(name)
    assert store.list_docs() == [DEFAULT_DOC, "Alpha", "beta", "zèbre"]


def test_create_dedupes_and_defaults_to_sans_titre(tmp_path):
    store = _store(tmp_path)
    store.ensure_default()
    assert store.create() == "sans-titre"
    assert store.create() == "sans-titre-2"
    assert store.create("notes") == "notes"
    assert store.create("notes") == "notes-2"
    assert store.create("notes") == "notes-3"
    assert (tmp_path / "carnets" / "notes-3.md").exists()
    assert store.list_docs() == [
        DEFAULT_DOC,
        "notes",
        "notes-2",
        "notes-3",
        "sans-titre",
        "sans-titre-2",
    ]


def test_create_sanitizes_the_name(tmp_path):
    store = _store(tmp_path)
    store.ensure_default()
    stem = store.create("../secret/note")
    assert "/" not in stem and "\\" not in stem
    assert stem in store.list_docs()
    assert not (tmp_path / "secret").exists()


def test_rename_sanitizes_and_keeps_content(tmp_path):
    store = _store(tmp_path)
    store.ensure_default()
    stem = store.create("brouillon")
    store.save(stem, "à garder")
    renamed = store.rename(stem, "Mon Projet/Été")
    assert renamed == "Mon Projet-Été"
    assert not (tmp_path / "carnets" / "brouillon.md").exists()
    assert (tmp_path / "carnets" / "Mon Projet-Été.md").read_text(
        encoding="utf-8"
    ) == "à garder"
    assert store.list_docs() == [DEFAULT_DOC, "Mon Projet-Été"]


def test_rename_dedupes_on_collision(tmp_path):
    store = _store(tmp_path)
    store.ensure_default()
    store.create("notes")
    other = store.create("autre")
    assert store.rename(other, "notes") == "notes-2"
    assert (tmp_path / "carnets" / "notes-2.md").exists()
    assert not (tmp_path / "carnets" / "autre.md").exists()
    # The default « Bloc » name is taken too: renaming onto it dedupes.
    third = store.create("troisieme")
    assert store.rename(third, "bloc") == "bloc-2"


def test_rename_onto_itself_is_a_no_op(tmp_path):
    store = _store(tmp_path)
    store.ensure_default()
    stem = store.create("notes")
    store.save(stem, "inchangé")
    assert store.rename(stem, "notes") == "notes"
    assert store.rename(stem, "  notes  ") == "notes"
    assert (tmp_path / "carnets" / "notes.md").read_text(encoding="utf-8") == (
        "inchangé"
    )


def test_default_bloc_stays_bloc(tmp_path):
    store = _store(tmp_path)
    store.ensure_default()
    store.save(DEFAULT_DOC, "contenu du bloc")
    assert store.rename(DEFAULT_DOC, "autre nom") == DEFAULT_DOC
    assert (tmp_path / "carnets" / "bloc.md").read_text(encoding="utf-8") == (
        "contenu du bloc"
    )
    assert not (tmp_path / "carnets" / "autre nom.md").exists()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Été à Paris", "Été à Paris"),
        ("Mon/Projet", "Mon-Projet"),
        ('a\\b:c*d?e"f<g>h|i', "a-b-c-d-e-f-g-h-i"),
        ("  ..titre..  ", "titre"),
        ("ligne\nsautée\x00", "lignesautée"),
        ("", "sans-titre"),
        ("   ", "sans-titre"),
        ("...", "sans-titre"),
        ("/", "sans-titre"),
    ],
)
def test_sanitize_title(raw, expected):
    assert sanitize_title(raw) == expected


def test_sanitize_title_caps_length():
    long = "a" * 200
    assert len(sanitize_title(long)) == 80
    assert sanitize_title("é" * 200) == "é" * 80


def test_save_load_roundtrip_is_atomic_and_leaves_no_temp(tmp_path):
    store = _store(tmp_path)
    store.ensure_default()
    text = "# Titre\n\nUne ligne avec accents : été, çà, œuf.\n"
    store.save("notes", text)
    assert store.load("notes") == text
    names = sorted(p.name for p in (tmp_path / "carnets").iterdir())
    assert names == ["bloc.md", "notes.md"]
    # A second save replaces cleanly, still no leftovers.
    store.save("notes", "seconde version")
    assert store.load("notes") == "seconde version"
    assert sorted(p.name for p in (tmp_path / "carnets").iterdir()) == [
        "bloc.md",
        "notes.md",
    ]


def test_load_missing_document_is_empty(tmp_path):
    store = _store(tmp_path)
    assert store.load("inconnu") == ""


def test_display_name_maps_only_bloc():
    assert display_name(DEFAULT_DOC) == "Bloc"
    assert display_name("notes") == "notes"
    assert display_name("Mon Projet-Été") == "Mon Projet-Été"
