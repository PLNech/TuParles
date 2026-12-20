"""Le Carnet window, offscreen: autosave, docs, read mode, dictation anchor,
drag, geometry and settings."""

import time

import pytest

pytest.importorskip("PySide6")


@pytest.fixture
def carnet(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    from tuparles.carnet import Carnet

    widget = Carnet()
    yield app, widget
    widget.close()
    widget.deleteLater()
    app.processEvents()


def _wait_until(app, predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(0.01)
    pytest.fail("timed out waiting for Qt state")


def _mouse(app, widget, event_type, global_pos, button, buttons):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent

    event = QMouseEvent(
        event_type,
        QPointF(widget.mapFromGlobal(global_pos)),
        QPointF(global_pos),
        button,
        buttons,
        Qt.NoModifier,
    )
    app.sendEvent(widget, event)


def _set_cursor(editor, pos, end=None):
    from PySide6.QtGui import QTextCursor

    cursor = editor.textCursor()
    cursor.setPosition(pos)
    if end is not None:
        cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
    editor.setTextCursor(cursor)
    return cursor


# ── open / documents / autosave ─────────────────────────────────────────────


def test_bloc_is_created_on_open(carnet):
    app, c = carnet
    from tuparles.carnet import display_name, notebook_dir

    assert (notebook_dir() / "bloc.md").exists()
    assert c.stem == "bloc"
    assert c.current_doc == "bloc"
    assert c._title.text() == display_name("bloc") == "Bloc"
    assert c._chips["bloc"].property("active") is True
    assert c.read_mode is False
    assert c._stack.currentWidget() is c._editor


def test_placeholder_teaches_the_dictation_chord(carnet):
    app, c = carnet
    from tuparles.config import IS_MACOS

    chord = "Right Option + Right Command" if IS_MACOS else "Right Ctrl + Right Alt"
    placeholder = c._editor.placeholderText()
    assert placeholder.startswith("Commence à dicter…")
    assert chord in placeholder


def test_placeholder_chord_follows_platform(carnet, monkeypatch):
    app, _ = carnet
    import tuparles.carnet as carnet_mod

    monkeypatch.setattr(carnet_mod, "IS_MACOS", True)
    mac = carnet_mod.Carnet()
    try:
        assert "Right Option + Right Command" in mac._editor.placeholderText()
    finally:
        mac.close()
    monkeypatch.setattr(carnet_mod, "IS_MACOS", False)
    other = carnet_mod.Carnet()
    try:
        assert "Right Ctrl + Right Alt" in other._editor.placeholderText()
    finally:
        other.close()


def test_typing_autosaves_after_debounce_and_save_now_flushes(carnet):
    app, c = carnet
    path = c._store.directory / "bloc.md"
    c._editor.setPlainText("bonjour le monde")
    assert path.read_text(encoding="utf-8") == ""  # debounce still pending
    _wait_until(app, lambda: path.read_text(encoding="utf-8") == "bonjour le monde")
    c._editor.setPlainText("vite")
    assert c.save_now() is True
    assert path.read_text(encoding="utf-8") == "vite"


def test_doc_switch_saves_current_and_chips_switch(carnet):
    app, c = carnet
    c._editor.setPlainText("texte du bloc")
    second = c.new_document()
    assert second == "sans-titre"
    assert (c._store.directory / "bloc.md").read_text(encoding="utf-8") == (
        "texte du bloc"
    )
    c._editor.setPlainText("dans le second")
    c.set_document("bloc")
    app.processEvents()
    assert c.stem == "bloc"
    assert c.text() == "texte du bloc"
    assert (c._store.directory / "sans-titre.md").read_text(encoding="utf-8") == (
        "dans le second"
    )
    chip = c._chips[second]
    chip.click()
    app.processEvents()
    assert c.stem == second
    assert c.text() == "dans le second"


def test_new_document_unique_and_title_rename(carnet):
    app, c = carnet
    first = c.new_document()
    second = c.new_document()
    assert (first, second) == ("sans-titre", "sans-titre-2")
    c.set_document(first)
    c._editor.setPlainText("contenu")
    c._title.setText("Journal/Été 2026")
    c._title.editingFinished.emit()
    app.processEvents()
    assert c.stem == "Journal-Été 2026"
    assert c._title.text() == "Journal-Été 2026"
    assert not (c._store.directory / "sans-titre.md").exists()
    assert (c._store.directory / "Journal-Été 2026.md").read_text(
        encoding="utf-8"
    ) == "contenu"
    assert "Journal-Été 2026" in c._chips

    # Renaming onto another document's title dedupes instead of clobbering.
    c.set_document(second)
    c._title.setText("Journal/Été 2026")
    c._title.editingFinished.emit()
    app.processEvents()
    assert c.stem == "Journal-Été 2026-2"
    assert (c._store.directory / "Journal-Été 2026.md").read_text(
        encoding="utf-8"
    ) == "contenu"

    # The default « Bloc » stays Bloc.
    c.set_document("bloc")
    c._title.setText("Autre chose")
    c._title.editingFinished.emit()
    app.processEvents()
    assert c.stem == "bloc"
    assert c._title.text() == "Bloc"


def test_title_rename_failure_reverts(carnet, monkeypatch):
    app, c = carnet
    c.new_document()

    def boom(old, new):
        raise OSError("disque plein")

    monkeypatch.setattr(c._store, "rename", boom)
    c._title.setText("Nouveau Titre")
    c._title.editingFinished.emit()
    app.processEvents()
    assert c.stem == "sans-titre"
    assert c._title.text() == "sans-titre"


def test_word_count_is_live(carnet):
    app, c = carnet
    c._editor.setPlainText("un")
    assert c.word_count == 1
    assert c._words.text() == "1 mot"
    c._editor.setPlainText("un deux trois")
    assert c.word_count == 3
    assert c._words.text() == "3 mots"
    c._editor.setPlainText("")
    assert c.word_count == 0
    assert c._words.text() == "0 mots"


# ── Lire / Écrire ───────────────────────────────────────────────────────────


def test_read_mode_renders_and_toggles_back(carnet):
    app, c = carnet
    c.show()
    c.activateWindow()
    app.processEvents()
    source = "# Titre\n\n**gras** et `code`"
    c._editor.setPlainText(source)
    c._mode_btn.click()
    app.processEvents()
    assert c.read_mode is True
    assert c._stack.currentWidget() is c._viewer
    assert c._mode_btn.text() == "Écrire"
    rendered = c._viewer.toPlainText()
    assert "Titre" in rendered
    assert "gras" in rendered
    assert "**" not in rendered
    assert c.text() == source  # source stays untouched
    c._mode_btn.click()
    app.processEvents()
    assert c.read_mode is False
    assert c._stack.currentWidget() is c._editor
    assert c._mode_btn.text() == "Lire"
    assert c.text() == source
    assert app.focusWidget() is c._editor


# ── dictation sink ──────────────────────────────────────────────────────────


def test_insert_at_recorded_anchor_after_prior_edits(carnet):
    app, c = carnet
    from PySide6.QtGui import QTextCursor

    c._editor.setPlainText("hello world")
    _set_cursor(c._editor, 6)
    anchor = c.begin_take()
    # The user (or an edit elsewhere) types before the anchor while decoding.
    earlier = QTextCursor(c._editor.document())
    earlier.setPosition(0)
    earlier.insertText("big ")
    assert anchor.position() == 10
    c.insert_take("there ", anchor)
    assert c.text() == "big hello there world"
    # The caret was still at the anchor, so it follows the inserted text.
    assert c._editor.textCursor().position() == 16
    assert c.word_count == 4
    assert c._words.text() == "4 mots"


def test_selection_is_replaced_in_one_undo_step(carnet):
    app, c = carnet
    c._editor.setPlainText("hello world")
    _set_cursor(c._editor, 6, 11)
    anchor = c.begin_take()
    c.insert_take("monde entier", anchor)
    assert c.text() == "hello monde entier"
    assert c._editor.textCursor().position() == len("hello monde entier")
    c._editor.undo()
    assert c.text() == "hello world"


def test_caret_moved_elsewhere_is_not_disturbed(carnet):
    app, c = carnet
    c._editor.setPlainText("hello world")
    _set_cursor(c._editor, 6)
    anchor = c.begin_take()
    _set_cursor(c._editor, 2)  # the user clicks elsewhere while it decodes
    c.insert_take("there", anchor)
    assert c.text() == "hello thereworld"
    assert c._editor.textCursor().position() == 2


def test_doc_switch_fallback_never_loses_text(carnet):
    app, c = carnet
    c._editor.setPlainText("sur le bloc")
    _set_cursor(c._editor, len("sur le bloc"))
    anchor = c.begin_take()
    c.new_document()
    c._editor.setPlainText("début ")
    _set_cursor(c._editor, len("début "))
    c.insert_take("suite", anchor)
    assert c.text() == "début suite"
    c.set_document("bloc")
    assert c.text() == "sur le bloc"


def test_none_or_foreign_anchor_falls_back_to_current_cursor(carnet):
    app, c = carnet
    from PySide6.QtGui import QTextCursor, QTextDocument

    c._editor.setPlainText("base")
    _set_cursor(c._editor, 4)
    other = QTextDocument()
    other.setPlainText("ailleurs")
    foreign = QTextCursor(other)
    foreign.setPosition(2)
    c.insert_take(" + un", None)
    assert c.text() == "base + un"
    c.insert_take(" deux", foreign)
    assert c.text() == "base + un deux"


def test_commit_from_worker_is_queued_onto_the_gui_thread(carnet):
    app, c = carnet
    import threading

    c._editor.setPlainText("")
    _set_cursor(c._editor, 0)
    anchor = c.begin_take()
    errors = []

    def worker():
        try:
            c.commit_from_worker("depuis le worker", anchor)
        except Exception as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join(2)
    _wait_until(app, lambda: c.text() == "depuis le worker")
    assert not errors
    # The anchor was the user's caret, so it followed the landed take.
    assert c._editor.textCursor().position() == len("depuis le worker")


# ── visibility / settings / geometry / drag ────────────────────────────────


def test_esc_buries_saves_and_persists_visibility(carnet):
    app, c = carnet
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent

    from tuparles import settings

    c.toggle_visible()
    app.processEvents()
    assert c.isVisible()
    assert settings.get("carnet_visible") is True
    c._editor.setPlainText("à conserver")
    c._editor.setFocus()
    app.processEvents()
    app.sendEvent(c._editor, QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
    app.processEvents()
    assert not c.isVisible()
    assert settings.get("carnet_visible") is False
    assert (c._store.directory / "bloc.md").read_text(encoding="utf-8") == (
        "à conserver"
    )
    c.toggle_visible()
    app.processEvents()
    assert c.isVisible()
    assert settings.get("carnet_visible") is True
    c.toggle_visible()
    app.processEvents()
    assert not c.isVisible()
    assert settings.get("carnet_visible") is False


def test_esc_from_title_also_buries(carnet):
    app, c = carnet
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent

    c.show()
    app.processEvents()
    c._title.setFocus()
    app.sendEvent(c._title, QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
    app.processEvents()
    assert not c.isVisible()


def test_show_restored_shows_without_activating(carnet):
    app, c = carnet
    from PySide6.QtCore import Qt

    c.show_restored()
    app.processEvents()
    assert c.isVisible()
    assert not c.testAttribute(Qt.WA_ShowWithoutActivating)


def test_window_shape_and_flags(carnet):
    app, c = carnet
    from PySide6.QtCore import Qt

    assert c.windowTitle() == "TuParles · Carnet"
    assert c.testAttribute(Qt.WA_TranslucentBackground)
    assert bool(c.windowFlags() & Qt.FramelessWindowHint)
    assert bool(c.windowFlags() & Qt.Window)
    assert bool(c.windowFlags() & Qt.WindowStaysOnTopHint)
    assert (c.minimumWidth(), c.minimumHeight()) == (420, 320)
    assert (c.width(), c.height()) == (640, 720)


def test_is_active_target_needs_visibility_and_focus(carnet):
    app, c = carnet
    assert c.is_active_target() is False  # hidden
    c.show()
    c.activateWindow()
    c._editor.setFocus()
    app.processEvents()
    assert app.focusWidget() is c._editor or c.isActiveWindow()
    assert c.is_active_target() is True
    c.hide()
    app.processEvents()
    assert c.is_active_target() is False


def test_apply_settings_opacity_and_always_on_top(carnet):
    app, c = carnet
    from PySide6.QtCore import Qt

    from tuparles import settings

    c.show()
    app.processEvents()
    settings.put("carnet_opacity", 0.8)
    settings.put("carnet_always_on_top", False)
    c.apply_settings()
    app.processEvents()
    assert c._opacity == pytest.approx(0.8)
    assert not bool(c.windowFlags() & Qt.WindowStaysOnTopHint)
    assert c.isVisible()
    settings.put("carnet_always_on_top", True)
    settings.put("carnet_opacity", 2.0)
    c.apply_settings()
    app.processEvents()
    assert bool(c.windowFlags() & Qt.WindowStaysOnTopHint)
    assert c._opacity == 1.0
    assert c.isVisible()
    settings.put("carnet_opacity", 0.1)
    c.apply_settings()
    assert c._opacity == 0.75
    settings.put("carnet_opacity", "pas un nombre")
    c.apply_settings()
    assert c._opacity == pytest.approx(0.93)


def test_apply_settings_switches_notebook_dir(carnet, tmp_path):
    app, c = carnet
    from tuparles import settings

    old_dir = c._store.directory
    c._editor.setPlainText("dans l'ancien")
    new_dir = tmp_path / "nouveaux-carnets"
    settings.put("notebook_dir", str(new_dir))
    c.apply_settings()
    app.processEvents()
    assert c._store.directory == new_dir
    assert (old_dir / "bloc.md").read_text(encoding="utf-8") == "dans l'ancien"
    assert (new_dir / "bloc.md").exists()
    assert c.stem == "bloc"
    assert c.text() == ""
    assert "bloc" in c._chips
    c._editor.setPlainText("nouveau contenu")
    settings.put("notebook_dir", "")
    c.apply_settings()
    app.processEvents()
    assert (new_dir / "bloc.md").read_text(encoding="utf-8") == "nouveau contenu"
    assert c._store.directory == old_dir
    assert c.text() == "dans l'ancien"


def test_apply_settings_keeps_current_named_doc_when_present(carnet, tmp_path):
    app, c = carnet
    from tuparles import settings

    old_dir = c._store.directory
    c._store.create("notes")
    c.set_document("notes")
    c._editor.setPlainText("ancienne note")
    new_dir = tmp_path / "partage"
    new_dir.mkdir()
    (new_dir / "notes.md").write_text("note du nouveau dossier", encoding="utf-8")
    settings.put("notebook_dir", str(new_dir))
    c.apply_settings()
    app.processEvents()
    assert c.stem == "notes"
    assert c.text() == "note du nouveau dossier"
    assert (old_dir / "notes.md").read_text(encoding="utf-8") == "ancienne note"


def test_header_background_drag_moves_window(carnet):
    app, c = carnet
    from PySide6.QtCore import QEvent, QPoint, Qt

    c.show()
    app.processEvents()
    offset = QPoint(30, 20)
    press = c.pos() + offset
    _mouse(app, c._header, QEvent.MouseButtonPress, press, Qt.LeftButton, Qt.LeftButton)
    target = c.screen().availableGeometry().topLeft() + QPoint(40, 100)
    _mouse(
        app, c._header, QEvent.MouseMove, target + offset, Qt.NoButton, Qt.LeftButton
    )
    assert c.pos() == target
    _mouse(
        app,
        c._header,
        QEvent.MouseButtonRelease,
        target + offset,
        Qt.LeftButton,
        Qt.NoButton,
    )
    assert c._drag_offset is None


def test_outer_margin_drag_moves_window(carnet):
    app, c = carnet
    from PySide6.QtCore import QEvent, QPoint, Qt

    c.show()
    app.processEvents()
    offset = QPoint(4, 100)  # in the left outer margin, outside any child
    press = c.pos() + offset
    _mouse(app, c, QEvent.MouseButtonPress, press, Qt.LeftButton, Qt.LeftButton)
    target = c.screen().availableGeometry().topLeft() + QPoint(20, 60)
    _mouse(app, c, QEvent.MouseMove, target + offset, Qt.NoButton, Qt.LeftButton)
    assert c.pos() == target
    _mouse(
        app, c, QEvent.MouseButtonRelease, target + offset, Qt.LeftButton, Qt.NoButton
    )
    assert c._drag_offset is None


def test_geometry_persists_and_restores(carnet):
    app, c = carnet
    from tuparles import settings
    from tuparles.carnet import Carnet

    c.show()
    app.processEvents()
    c.setGeometry(120, 90, 500, 400)
    expected = {"x": 120, "y": 90, "w": 500, "h": 400}
    _wait_until(app, lambda: settings.get("carnet_geometry") == expected)
    c.hide()
    assert settings.get("carnet_geometry") == expected

    restored = Carnet()
    try:
        assert restored.geometry().getRect() == (120, 90, 500, 400)
    finally:
        restored.close()

    # Garbage / partial geometry is tolerated (defaults instead of crashing).
    settings.put("carnet_geometry", "n'importe quoi")
    junk = Carnet()
    try:
        assert junk.size().width() == 640
    finally:
        junk.close()
    settings.put("carnet_geometry", {"x": 10, "y": 20})
    partial = Carnet()
    try:
        assert partial.size().width() == 640
    finally:
        partial.close()

    # An off-screen saved position is clamped back onto the screen.
    settings.put("carnet_geometry", {"x": -900, "y": -900, "w": 640, "h": 720})
    clamped = Carnet()
    try:
        avail = app.primaryScreen().availableGeometry()
        assert avail.contains(clamped.geometry())
    finally:
        clamped.close()


# ── regression fixes ────────────────────────────────────────────────────────


def test_anchor_from_another_carnet_falls_back_instead_of_crossing_docs(carnet):
    app, c1 = carnet
    from tuparles.carnet import Carnet

    c1._editor.setPlainText("doc un")
    _set_cursor(c1._editor, 3)
    anchor = c1.begin_take()
    c2 = Carnet()
    try:
        c2._editor.setPlainText("doc deux")
        _set_cursor(c2._editor, len("doc deux"))
        c2.insert_take("!", anchor)
        assert c2.text() == "doc deux!"
        assert c1.text() == "doc un"
    finally:
        c2.close()


def test_huge_corrupted_geometry_falls_back_to_defaults(carnet):
    app, _ = carnet
    from tuparles import settings
    from tuparles.carnet import Carnet

    huge = 10**30
    for raw in (
        {"x": huge, "y": huge, "w": huge, "h": huge},
        {"x": -huge, "y": 10, "w": 640, "h": 720},
        {"x": 10, "y": 10, "w": huge, "h": 720},
        {"x": float("inf"), "y": 0, "w": 640, "h": 720},
    ):
        settings.put("carnet_geometry", raw)
        other = Carnet()
        try:
            assert (other.width(), other.height()) == (640, 720)
        finally:
            other.close()


def test_selection_made_while_decoding_is_left_undisturbed(carnet):
    app, c = carnet
    c._editor.setPlainText("hello world")
    _set_cursor(c._editor, 10)
    anchor = c.begin_take()
    # While the take decodes, the user selects "worl" (ending at the anchor).
    _set_cursor(c._editor, 6, 10)
    c.insert_take("X", anchor)
    assert c.text() == "hello worlXd"
    user = c._editor.textCursor()
    assert user.hasSelection()
    assert user.anchor() == 6
    assert user.selectedText() == "worlX"


def test_save_failure_is_visible_and_editing_continues(carnet, monkeypatch):
    app, c = carnet
    original_save = c._store.save

    def boom(stem, text):
        raise OSError("disque plein")

    monkeypatch.setattr(c._store, "save", boom)
    c._editor.setPlainText("jamais perdu")
    assert c.save_now() is False
    assert c.text() == "jamais perdu"
    assert c._words.text() == "Échec de l'enregistrement"
    assert c._words.property("error") is True
    # Editing continues; the failure stays visible until a save succeeds.
    c._editor.setPlainText("jamais perdu, modifié")
    assert c._words.text() == "Échec de l'enregistrement"
    assert c.word_count == 3
    monkeypatch.setattr(c._store, "save", original_save)
    assert c.save_now() is True
    assert c._words.text() == "3 mots"
    assert c._words.property("error") is False
    assert (c._store.directory / "bloc.md").read_text(encoding="utf-8") == (
        "jamais perdu, modifié"
    )


def test_failed_save_aborts_doc_switch_and_new_document(carnet, monkeypatch):
    app, c = carnet
    c._store.create("autre")
    (c._store.directory / "autre.md").write_text("contenu autre", encoding="utf-8")
    c._editor.setPlainText("brouillon courant")
    original_save = c._store.save

    def boom(stem, text):
        raise OSError("disque plein")

    monkeypatch.setattr(c._store, "save", boom)
    c.set_document("autre")
    assert c.stem == "bloc"
    assert c.text() == "brouillon courant"
    assert c._words.text() == "Échec de l'enregistrement"
    stem = c.new_document()
    assert stem == "bloc"
    assert c.stem == "bloc"
    assert c.text() == "brouillon courant"
    assert "sans-titre" not in c._store.list_docs()
    monkeypatch.setattr(c._store, "save", original_save)
    c.set_document("autre")
    assert c.stem == "autre"
    assert c.text() == "contenu autre"
    assert (c._store.directory / "bloc.md").read_text(encoding="utf-8") == (
        "brouillon courant"
    )


def test_failed_save_aborts_title_rename_and_keeps_buffer(carnet, monkeypatch):
    app, c = carnet
    c.new_document()
    c._editor.setPlainText("texte")
    original_save = c._store.save

    def boom(stem, text):
        raise OSError("disque plein")

    monkeypatch.setattr(c._store, "save", boom)
    c._title.setText("Nouveau nom")
    c._title.editingFinished.emit()
    app.processEvents()
    assert c.stem == "sans-titre"
    assert c._title.text() == "sans-titre"
    assert c.text() == "texte"
    assert not (c._store.directory / "Nouveau nom.md").exists()
    assert c._words.text() == "Échec de l'enregistrement"
    monkeypatch.setattr(c._store, "save", original_save)
    assert c.save_now() is True
    assert c._words.text() == "1 mot"


def test_esc_stays_open_when_save_fails(carnet, monkeypatch):
    app, c = carnet
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent

    c.show()
    app.processEvents()
    c._editor.setPlainText("précieux")
    original_save = c._store.save

    def boom(stem, text):
        raise OSError("disque plein")

    monkeypatch.setattr(c._store, "save", boom)
    app.sendEvent(c._editor, QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
    app.processEvents()
    assert c.isVisible()
    assert c.text() == "précieux"
    assert c._words.text() == "Échec de l'enregistrement"
    monkeypatch.setattr(c._store, "save", original_save)
    app.sendEvent(c._editor, QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
    app.processEvents()
    assert not c.isVisible()
    assert (c._store.directory / "bloc.md").read_text(encoding="utf-8") == "précieux"


def test_close_is_refused_when_save_fails(carnet, monkeypatch):
    app, c = carnet
    c.show()
    app.processEvents()
    c._editor.setPlainText("à protéger")
    original_save = c._store.save

    def boom(stem, text):
        raise OSError("disque plein")

    monkeypatch.setattr(c._store, "save", boom)
    c.close()
    app.processEvents()
    assert c.isVisible()
    assert c.text() == "à protéger"
    assert c._words.text() == "Échec de l'enregistrement"
    monkeypatch.setattr(c._store, "save", original_save)
    assert c.close() is True


def test_failed_save_aborts_notebook_dir_switch(carnet, monkeypatch, tmp_path):
    app, c = carnet
    from tuparles import settings

    old_dir = c._store.directory
    c._editor.setPlainText("local")
    original_save = c._store.save

    def boom(stem, text):
        raise OSError("disque plein")

    monkeypatch.setattr(c._store, "save", boom)
    settings.put("notebook_dir", str(tmp_path / "ailleurs"))
    c.apply_settings()
    app.processEvents()
    assert c._store.directory == old_dir
    assert c.text() == "local"
    assert c._words.text() == "Échec de l'enregistrement"
    monkeypatch.setattr(c._store, "save", original_save)
    assert c.save_now() is True
    assert c._words.text() == "1 mot"


def test_autosave_failure_keeps_editing_alive(carnet, monkeypatch):
    app, c = carnet
    calls = []
    original_save = c._store.save

    def boom(stem, text):
        calls.append(stem)
        raise OSError("disque plein")

    monkeypatch.setattr(c._store, "save", boom)
    c._editor.setPlainText("premier")
    _wait_until(
        app,
        lambda: bool(calls) and c._words.text() == "Échec de l'enregistrement",
    )
    _set_cursor(c._editor, len("premier"))
    c._editor.insertPlainText(" essai")
    assert c.text() == "premier essai"
    assert c._words.text() == "Échec de l'enregistrement"
    monkeypatch.setattr(c._store, "save", original_save)
    assert c.save_now() is True
    assert c._words.text() == "2 mots"


def test_failed_save_on_direct_hide_keeps_visible_marker(carnet, monkeypatch):
    app, c = carnet
    from tuparles import settings

    c.show()
    app.processEvents()
    assert settings.get("carnet_visible") is True
    c._editor.setPlainText("pas encore écrit")
    original_save = c._store.save

    def boom(stem, text):
        raise OSError("disque plein")

    monkeypatch.setattr(c._store, "save", boom)
    c.hide()
    app.processEvents()
    assert not c.isVisible()  # direct hide still happens
    assert settings.get("carnet_visible") is True  # marker stays truthful
    assert c.text() == "pas encore écrit"
    assert c._words.text() == "Échec de l'enregistrement"
    monkeypatch.setattr(c._store, "save", original_save)
    c.show()
    app.processEvents()
    c.hide()
    app.processEvents()
    assert not c.isVisible()
    assert settings.get("carnet_visible") is False
    assert (c._store.directory / "bloc.md").read_text(encoding="utf-8") == (
        "pas encore écrit"
    )
