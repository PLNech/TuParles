"""Exercise the movable overlay through synthetic Qt mouse events offscreen."""

import pytest


@pytest.fixture
def overlay(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    from PySide6.QtWidgets import QApplication

    from tuparles.ui import BubbleGroup

    app = QApplication.instance() or QApplication([])
    group = BubbleGroup(level_source=lambda: 0.3, view="full")
    group.start_recording()
    bubble = group._active[0]
    yield app, group, bubble
    bubble.close()
    if group._chips is not None:
        group._chips.close()


def _mouse(app, bubble, event_type, pos, button, buttons):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent

    event = QMouseEvent(
        event_type,
        QPointF(bubble.mapFromGlobal(pos)),
        QPointF(pos),
        button,
        buttons,
        Qt.NoModifier,
    )
    app.sendEvent(bubble, event)


def _start_drag(app, bubble):
    from PySide6.QtCore import QEvent, QPoint, Qt

    offset = QPoint(30, 20)
    _mouse(
        app,
        bubble,
        QEvent.MouseButtonPress,
        bubble.pos() + offset,
        Qt.LeftButton,
        Qt.LeftButton,
    )
    return offset


def _drag_to(app, bubble, pos, offset):
    from PySide6.QtCore import QEvent, Qt

    _mouse(app, bubble, QEvent.MouseMove, pos + offset, Qt.NoButton, Qt.LeftButton)


def test_drag_survives_fade_in_and_processing_transition(overlay):
    from PySide6.QtCore import QEvent, QPoint, Qt

    app, group, bubble = overlay
    assert bubble.windowFlags() & Qt.WindowDoesNotAcceptFocus
    assert bubble.testAttribute(Qt.WA_ShowWithoutActivating)
    assert bubble.focusPolicy() == Qt.NoFocus
    assert bubble.cursor().shape() == Qt.OpenHandCursor
    offset = _start_drag(app, bubble)
    assert bubble.cursor().shape() == Qt.ClosedHandCursor
    assert bubble._slide is None
    group.start_processing()
    assert bubble.cursor().shape() == Qt.ClosedHandCursor
    pos = bubble.screen().availableGeometry().topLeft() + QPoint(40, 100)
    _drag_to(app, bubble, pos, offset)
    assert bubble.pos() == pos
    _mouse(
        app, bubble, QEvent.MouseButtonRelease, pos + offset, Qt.LeftButton, Qt.NoButton
    )
    assert bubble.cursor().shape() == Qt.OpenHandCursor
    assert bubble._drag_offset is None


def test_dragged_ribbon_stays_on_screen_during_resize_and_resets_next_take(overlay):
    from PySide6.QtCore import QPoint

    app, group, bubble = overlay
    offset = _start_drag(app, bubble)
    geo = bubble.screen().availableGeometry()
    _drag_to(app, bubble, geo.bottomRight() + QPoint(100, 100), offset)
    assert bubble.geometry().bottomRight() == geo.bottomRight()
    group.set_partial("Le bandeau doit rester dans la zone disponible. " * 25)
    assert bubble.width() > 460
    assert geo.contains(bubble.geometry())
    assert bubble.geometry().bottomRight() == geo.bottomRight()
    group.start_processing()
    group.show_final("Texte final")
    bubble._fade_out()
    assert bubble._slide is None
    group.start_recording()
    assert bubble._drag_anchor is None
    assert bubble._slide.endValue() == bubble._home_pos()


def test_queue_chips_follow_ribbon_and_flip_below_at_top_edge(overlay):
    from PySide6.QtCore import QPoint

    from tuparles.ui import CHIP_GAP_ABOVE

    app, group, bubble = overlay
    group.on_queued(1)
    group.set_partial("Une longue dictée transforme la bulle en un bandeau. " * 20)
    chips = group._chips
    assert chips.geometry().bottom() + CHIP_GAP_ABOVE + 1 == bubble.geometry().top()
    offset = _start_drag(app, bubble)
    geo = bubble.screen().availableGeometry()
    _drag_to(app, bubble, geo.topLeft() + QPoint(25, 0), offset)
    assert chips.geometry().top() == bubble.geometry().bottom() + CHIP_GAP_ABOVE + 1
    assert abs(chips.geometry().center().x() - bubble.geometry().center().x()) <= 1


def test_missing_screen_leaves_no_visible_queue_strip(overlay, monkeypatch):
    from tuparles import ui

    _, group, bubble = overlay
    monkeypatch.setattr(ui.QApplication, "primaryScreen", lambda: None)
    group.start_recording()
    group.on_queued(1)
    assert group._chip_bubble is None
    assert not bubble.isVisible()
    assert not group._chips.isVisible()
