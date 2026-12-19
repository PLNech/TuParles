"""The « Modèle » page: reflect, round-trip, and stay honest.

The ladder is wired to the two keys the engine already reads (`mlx_model`,
`whispercpp_model`); the page must show the shipped defaults as selected,
write a plain selection back as the remote name, a downloaded entry as its
verified local path, and a typed path as the total override. And the copy
must not lie about WHEN a switch takes effect: the engine is built once at
daemon boot, so it takes a relaunch — the page says so.
"""

import pytest

pytest.importorskip("PySide6")

ROLE = 0x0100  # Qt.UserRole


def _qt(tmp_path, monkeypatch, models_dir=None):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    if models_dir is not None:
        # The dialog builds its store via default_store(); point it at a
        # scratch dir so a test never writes into the repo's models/.
        import tuparles.model_store as model_store

        monkeypatch.setattr(
            model_store, "default_store", lambda: model_store.ModelStore(models_dir)
        )
    from tuparles.settings_ui import SettingsDialog

    return SettingsDialog()


def _selected_id(dlg, backend):
    item = dlg._model_lists[backend].currentItem()
    return item.data(ROLE) if item else None


class TestReflection:
    def test_shipped_defaults_are_preselected(self, tmp_path, monkeypatch):
        dlg = _qt(tmp_path, monkeypatch)
        assert _selected_id(dlg, "mlx") == "mlx-large-v3-turbo"
        assert _selected_id(dlg, "whispercpp") == "ggml-small"

    def test_page_sits_between_writing_and_decoding(self, tmp_path, monkeypatch):
        dlg = _qt(tmp_path, monkeypatch)
        titles = [dlg._nav.item(i).text() for i in range(dlg._nav.count())]
        assert any("Modèle" in t for t in titles)
        assert titles.index(next(t for t in titles if "Modèle" in t)) < titles.index(
            next(t for t in titles if "Décodage" in t)
        )


class TestRoundTrip:
    def test_selection_writes_the_remote_name(self, tmp_path, monkeypatch):
        from tuparles import settings

        dlg = _qt(tmp_path, monkeypatch)
        dlg._model_lists["mlx"].setCurrentRow(1)  # Small
        dlg._model_lists["whispercpp"].setCurrentRow(2)  # Small
        dlg._save()
        assert settings.get("mlx_model") == "mlx-community/whisper-small-mlx"
        assert settings.get("whispercpp_model") == "small"

    def test_custom_path_is_the_total_override(self, tmp_path, monkeypatch):
        from tuparles import settings

        dlg = _qt(tmp_path, monkeypatch)
        dlg._custom_fields["mlx"].setText("/opt/voices/whisper-large-v3-turbo")
        dlg._save()
        assert settings.get("mlx_model") == "/opt/voices/whisper-large-v3-turbo"

    def test_installed_entry_writes_its_local_path(self, tmp_path, monkeypatch):
        from pathlib import Path

        from tuparles import settings
        from tuparles.model_catalog import by_id

        models = tmp_path / "models"
        dlg = _qt(tmp_path, monkeypatch, models_dir=models)
        spec = by_id("mlx-small")
        assert spec is not None
        # Fabricate a size-exact copy on disk (sparse files cost nothing) so
        # the store honestly reports it installed.
        entry = models / spec.id
        entry.mkdir(parents=True)
        for f in spec.files:
            with open(entry / f.name, "wb") as fh:
                fh.truncate(f.size_bytes)
        dlg._model_lists["mlx"].setCurrentRow(1)
        dlg._save()
        assert settings.get("mlx_model") == str(entry)
        assert Path(settings.get("mlx_model")) == entry


class TestHonestCopy:
    def test_the_page_says_a_switch_needs_a_relaunch(self, tmp_path, monkeypatch):
        """The engine loads once at boot: promising « prochaine prise » would
        be a UI line that lies. It must say relaunch instead."""
        from PySide6.QtWidgets import QLabel

        dlg = _qt(tmp_path, monkeypatch)
        texts = " ".join(lab.text() for lab in dlg.findChildren(QLabel))
        assert "relance" in texts.lower()

    def test_sha256_verification_is_named(self, tmp_path, monkeypatch):
        from PySide6.QtWidgets import QLabel

        dlg = _qt(tmp_path, monkeypatch)
        texts = " ".join(lab.text() for lab in dlg.findChildren(QLabel))
        assert "sha256" in texts.lower()
