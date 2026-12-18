"""The catalog is data, so its integrity is assertable without any hardware.

Ported spirit from the Android ModelCatalogTest: every rule the downloader and
the page rely on — unique ids, exactly one recommended rung, digest format,
sane sizes, the remote names matching the shipped setting defaults — is checked
here so a bench-lane edit of `MODELS` that breaks one of them fails a test
instead of failing a download at midnight.
"""

import re

from tuparles import settings
from tuparles.model_catalog import GGML_HF_BASE, MODELS, by_backend, by_id, recommended


def test_ids_are_unique():
    ids = [m.id for m in MODELS]
    assert len(ids) == len(set(ids))


def test_exactly_one_recommended():
    assert [m.recommended for m in MODELS].count(True) == 1
    # And the recommended rung is the shipped default, so the page's
    # preselection can never disagree with what the engine actually loads.
    assert recommended().remote_name == "mlx-community/whisper-large-v3-turbo"
    assert recommended().remote_name == settings.get("mlx_model")


def test_sha256_format_every_file():
    for m in MODELS:
        for f in m.files:
            assert re.fullmatch(r"[0-9a-f]{64}", f.sha256), (m.id, f.name)


def test_sizes_are_sane():
    for m in MODELS:
        assert 10 * 1024 * 1024 < m.size_bytes < 3 * 1024 * 1024 * 1024, m.id
        # Every file individually: a typo'd digit must not hide behind siblings.
        for f in m.files:
            assert 0 < f.size_bytes < 3 * 1024 * 1024 * 1024, (m.id, f.name)


def test_two_backends_both_present():
    assert by_backend("mlx") and by_backend("whispercpp")
    assert {m.backend for m in MODELS} == {"mlx", "whispercpp"}


def test_mlx_entries_carry_the_config_each_local_dir_needs():
    """mlx-whisper's load_model reads config.json next to the weights in a
    local dir — an entry without it would install a model that can't load."""
    for m in by_backend("mlx"):
        assert m.repo_id and m.repo_id.startswith("mlx-community/")
        names = {f.name for f in m.files}
        assert "config.json" in names, m.id
        assert any(f.name.startswith("weights") for f in m.files), m.id


def test_whispercpp_remote_names_are_bare_names():
    # The exact AVAILABLE_MODELS list from pywhispercpp 1.5.1 (the `whispercpp`
    # poetry group pins >=1.2, which already carried the quantized names).
    PYWHISPERCPP_AVAILABLE = {
        "base",
        "base-q5_1",
        "base-q8_0",
        "base.en",
        "base.en-q5_1",
        "base.en-q8_0",
        "large-v1",
        "large-v2",
        "large-v2-q5_0",
        "large-v2-q8_0",
        "large-v3",
        "large-v3-q5_0",
        "large-v3-turbo",
        "large-v3-turbo-q5_0",
        "large-v3-turbo-q8_0",
        "medium",
        "medium-q5_0",
        "medium-q8_0",
        "medium.en",
        "medium.en-q5_0",
        "medium.en-q8_0",
        "small",
        "small-q5_1",
        "small-q8_0",
        "small.en",
        "small.en-q5_1",
        "small.en-q8_0",
        "tiny",
        "tiny-q5_1",
        "tiny-q8_0",
        "tiny.en",
        "tiny.en-q5_1",
        "tiny.en-q8_0",
    }
    for m in by_backend("whispercpp"):
        assert m.repo_id is None  # ggml entries come from the mirror
        assert m.remote_name in PYWHISPERCPP_AVAILABLE, m.id
        assert m.url.startswith(GGML_HF_BASE)


def test_whispercpp_default_setting_is_a_ladder_name():
    # The shipped `whispercpp_model` default ("small") must name a rung the
    # page offers, so the dialog can reflect it honestly.
    assert settings.get("whispercpp_model") in {
        m.remote_name for m in by_backend("whispercpp")
    }


def test_labels_and_characters_are_honest_french():
    for m in MODELS:
        assert m.label.strip()
        # The one-liner is the honesty contract: it must exist and say
        # something about the trade-off, not marketing.
        assert len(m.character) > 15, m.id


def test_by_id_round_trip():
    assert by_id("mlx-small") is not None
    assert by_id("nope") is None
    assert by_id(None) is None


def test_size_label_reads_french():
    big = recommended()
    assert big.size_label.endswith("Go")  # 1.5 Go — decimal comma, unit Go
    assert "," in big.size_label
    small = by_id("ggml-tiny-q5_1")
    assert small is not None and small.size_label.endswith("Mo")
