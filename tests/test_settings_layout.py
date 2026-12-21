"""Réglages must scroll, not squash.

The dialog was once a single flat QVBoxLayout with no scroll area: its natural
height ran well past a thousand pixels, so once the window manager capped the
window Qt compressed every row past its minimum and the word-wrapped hints
printed on top of each other. This is the regression guard — offscreen has no
window manager, so the test imposes the cramped size itself.
"""

import pytest

# The size from the original bug report, where the text overlapped.
CRAMPED = (738, 578)


def _qt(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _squashed(dialog) -> list[str]:
    """Visible widgets laid out shorter than they can legibly be."""
    from PySide6.QtWidgets import QWidget

    bad = []
    for widget in dialog.findChildren(QWidget):
        if not widget.isVisible():
            continue
        needed = widget.minimumSizeHint().height()
        if needed > 0 and widget.height() < needed:
            text = widget.text()[:40] if hasattr(widget, "text") else ""
            bad.append(f"{type(widget).__name__}({text!r}) {widget.height()}<{needed}")
    return bad


class TestNoSquash:
    def test_every_page_survives_a_cramped_window(self, tmp_path, monkeypatch):
        app = _qt(tmp_path, monkeypatch)
        from tuparles.settings_ui import SettingsDialog

        dlg = SettingsDialog()
        dlg.resize(*CRAMPED)
        dlg.show()
        app.processEvents()

        for row in range(dlg._nav.count()):
            dlg._nav.setCurrentRow(row)
            app.processEvents()
            assert not _squashed(dlg), (
                f"page {dlg._nav.item(row).text()!r} squashes its widgets"
            )

    def test_pages_are_scrollable_not_fixed(self, tmp_path, monkeypatch):
        _qt(tmp_path, monkeypatch)
        from PySide6.QtWidgets import QScrollArea

        from tuparles.settings_ui import SettingsDialog

        dlg = SettingsDialog()
        assert dlg._pages.count() == dlg._nav.count() > 0
        for row in range(dlg._pages.count()):
            page = dlg._pages.widget(row)
            assert isinstance(page, QScrollArea)
            # Without widgetResizable the inner widget keeps its size hint and
            # the area clips instead of scrolling — and wrapped labels, which
            # need a definite width, mis-measure their height.
            assert page.widgetResizable()

    def test_nav_selects_the_matching_page(self, tmp_path, monkeypatch):
        app = _qt(tmp_path, monkeypatch)
        from tuparles.settings_ui import SettingsDialog

        dlg = SettingsDialog()
        dlg.show()
        for row in range(dlg._nav.count()):
            dlg._nav.setCurrentRow(row)
            app.processEvents()
            assert dlg._pages.currentIndex() == row


class TestSettingsStillRoundTrip:
    """Re-homing widgets across pages must not lose a single setting."""

    def test_every_page_widget_is_saved(self, tmp_path, monkeypatch):
        _qt(tmp_path, monkeypatch)
        from tuparles import settings
        from tuparles.settings_ui import SettingsDialog

        dlg = SettingsDialog()
        dlg._trim_silence.setChecked(True)  # Décodage page
        dlg._far_field_gain.setChecked(True)
        dlg._tray_anim.setChecked(False)  # Bulle page
        dlg._clipboard_restore.setChecked(True)  # Écriture page
        dlg._auto_paste.setChecked(False)  # Écriture page
        dlg._ribbon_lines.setValue(3)
        dlg._save()

        assert settings.get("trim_silence") is True
        assert settings.get("far_field_gain") is True
        assert settings.get("tray_animation") is False
        assert settings.get("clipboard_restore") is True
        assert settings.get("auto_paste") is False
        assert settings.get("bubble_lines") == 3

    def test_auto_paste_defaults_on_and_is_discoverable(self, tmp_path, monkeypatch):
        """Smart default on, total override: shipped on, checkbox in Réglages ›
        Écriture, round-trips off."""
        _qt(tmp_path, monkeypatch)
        from tuparles import settings
        from tuparles.settings_ui import SettingsDialog

        assert settings._DEFAULTS["auto_paste"] is True
        dlg = SettingsDialog()
        assert dlg._auto_paste.isChecked() is True
        dlg._auto_paste.setChecked(False)
        dlg._save()
        assert settings.get("auto_paste") is False

    def test_mic_is_stored_by_id_not_label(self, tmp_path, monkeypatch):
        _qt(tmp_path, monkeypatch)
        from tuparles import audio, settings
        from tuparles.settings_ui import SettingsDialog

        monkeypatch.setattr(
            audio,
            "list_mics",
            lambda refresh=False: [
                {
                    "id": "bluez_input.AA_BB.0",
                    "label": "Studio Headset",
                    "default": False,
                    "kind": "pulse",
                }
            ],
        )
        import tuparles.settings_ui as ui

        monkeypatch.setattr(ui, "list_mics", audio.list_mics)

        dlg = SettingsDialog()
        i = dlg._mic.findData("bluez_input.AA_BB.0")
        assert i >= 0, "the pulse source is not offered"
        assert dlg._mic.itemText(i) == "Studio Headset"  # human label shown…
        dlg._mic.setCurrentIndex(i)
        dlg._save()
        assert settings.get("input_device") == "bluez_input.AA_BB.0"  # …id stored

    @pytest.mark.parametrize("macos", [True, False])
    def test_incremental_decoding_is_opt_in_and_only_shown_on_macos(
        self, tmp_path, monkeypatch, macos
    ):
        _qt(tmp_path, monkeypatch)
        from tuparles import settings, settings_ui

        monkeypatch.setattr(settings_ui, "IS_MACOS", macos)
        dlg = settings_ui.SettingsDialog()
        assert settings.get("incremental_mlx") is False
        if macos:
            assert not dlg._incremental_mlx.isChecked()
            dlg._incremental_mlx.setChecked(True)
        else:
            assert dlg._incremental_mlx is None
        dlg._save()
        assert settings.get("incremental_mlx") is macos


class TestTrayAnimationIsHonest:
    """The tray glyph no longer breathes at rest (the 24/7 D-Bus icon churn
    that froze gnome-shell); the checkbox must say what it now does."""

    def test_label_scopes_the_animation_to_live_takes(self, tmp_path, monkeypatch):
        _qt(tmp_path, monkeypatch)
        from tuparles.settings_ui import SettingsDialog

        dlg = SettingsDialog()
        label = dlg._tray_anim.text().lower()
        hint = dlg._tray_anim.toolTip().lower()
        assert "dictée" in label and "décodage" in label
        assert "respire" not in hint, "rest no longer breathes"
        assert "repos" in hint, "say what happens at rest: nothing moves"


class TestBatteryAwareToggle:
    """« Économiser la batterie » — smart default on, total override in Réglages."""

    def test_checkbox_defaults_on_and_round_trips(self, tmp_path, monkeypatch):
        _qt(tmp_path, monkeypatch)
        from tuparles import settings
        from tuparles.settings_ui import SettingsDialog

        dlg = SettingsDialog()
        assert dlg._battery_aware.isChecked() is True  # the shipped default
        hint = dlg._battery_aware.toolTip().lower()
        assert "batterie" in hint and "secteur" in hint  # says both halves
        dlg._battery_aware.setChecked(False)
        dlg._save()
        assert settings.get("battery_aware") is False


class TestCarnetSettingsPage:
    """The « Carnet » page: folder, glass opacity and always-on-top."""

    def test_defaults_are_reflected(self, tmp_path, monkeypatch):
        _qt(tmp_path, monkeypatch)
        from tuparles.carnet import default_notebook_dir
        from tuparles.settings_ui import SettingsDialog

        dlg = SettingsDialog()
        assert dlg._carnet_opacity.value() == 93
        assert dlg._carnet_opacity_label.text() == "93 %"
        assert dlg._carnet_always_on_top.isChecked() is True
        assert dlg._carnet_dir.text() == ""
        assert dlg._carnet_dir.placeholderText() == str(default_notebook_dir())

    def test_carnet_settings_round_trip(self, tmp_path, monkeypatch):
        _qt(tmp_path, monkeypatch)
        from tuparles import settings
        from tuparles.settings_ui import SettingsDialog

        dlg = SettingsDialog()
        folder = tmp_path / "mes-carnets"
        dlg._carnet_dir.setText(str(folder))
        dlg._carnet_opacity.setValue(80)
        assert dlg._carnet_opacity_label.text() == "80 %"
        dlg._carnet_always_on_top.setChecked(False)
        dlg._save()
        assert settings.get("notebook_dir") == str(folder)
        assert settings.get("carnet_opacity") == 0.8
        assert settings.get("carnet_always_on_top") is False


def test_non_finite_carnet_opacity_falls_back_to_default(tmp_path, monkeypatch):
    _qt(tmp_path, monkeypatch)
    from tuparles import settings
    from tuparles.settings_ui import SettingsDialog

    for bad in (float("inf"), float("-inf"), float("nan")):
        settings.put("carnet_opacity", bad)
        dlg = SettingsDialog()
        assert dlg._carnet_opacity.value() == 93
        assert dlg._carnet_opacity_label.text() == "93 %"


class TestDevDiagnostics:
    """The Dev page probes what this machine actually allows and names gaps."""

    def test_names_an_actionable_gap_and_lets_user_request_permissions(
        self, tmp_path, monkeypatch
    ):
        _qt(tmp_path, monkeypatch)
        from tuparles import capability, permissions, settings_ui

        caps = capability.Capabilities(
            "macos",
            {
                "Quartz": capability.Tool(
                    "Quartz", True, note="event posting not authorized"
                )
            },
            (
                capability.Chain(
                    "paste",
                    (capability.Layer("NSPasteboard+osascript", True),),
                    fallback="clipboard, manual paste",
                ),
            ),
        )
        monkeypatch.setattr(capability, "probe", lambda: caps)
        monkeypatch.setattr(settings_ui, "IS_MACOS", True)
        monkeypatch.setattr(
            permissions,
            "macos_grant_status",
            lambda: {
                permissions.ACCESSIBILITY_LABEL: False,
                permissions.LISTEN_LABEL: True,
                permissions.MIC_LABEL: True,
            },
        )
        dlg = settings_ui.SettingsDialog()
        text = dlg._diag_label.text()
        assert "Collage automatique indisponible" in text
        assert "Accessibilité" in text  # the fix names the pane

        requested: list[bool] = []
        opened: list[str] = []
        monkeypatch.setattr(
            permissions,
            "request_macos_permissions",
            lambda: requested.append(True) or [permissions.ACCESSIBILITY_LABEL],
        )
        monkeypatch.setattr(
            settings_ui.QDesktopServices,
            "openUrl",
            lambda url: opened.append(url.toString()) or True,
        )
        dlg._diag_ask.click()
        assert requested == [True]
        assert opened == [permissions.GRANT_PANES[permissions.ACCESSIBILITY_LABEL]]
