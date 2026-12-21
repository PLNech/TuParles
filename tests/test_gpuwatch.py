"""GPU-wanted-but-unused notification policy (gpuwatch.GpuWatch)."""

from tuparles.gpuwatch import BACK_TEXT, REMIND_S, GpuWatch, warn_text


class Eng:
    def __init__(self, unused=False, error=None):
        self.gpu_wanted_unused = unused
        self.gpu_error = error


def _watch():
    sent, t = [], [1000.0]
    return GpuWatch(lambda title, body: sent.append(body), lambda: t[0]), sent, t


def test_a_healthy_gpu_is_silent():
    w, sent, _ = _watch()
    w.check(Eng())
    assert sent == []


def test_unused_gpu_warns_once_with_the_reason():
    w, sent, _ = _watch()
    eng = Eng(True, "no CUDA-capable device is detected")
    w.check(eng)
    w.check(eng)
    assert len(sent) == 1 and "no CUDA-capable device" in sent[0]
    assert "CPU" in sent[0]


def test_it_reminds_after_the_interval_not_before():
    w, sent, t = _watch()
    eng = Eng(True)
    w.check(eng)
    t[0] += REMIND_S - 1
    w.check(eng)
    assert len(sent) == 1
    t[0] += 2
    w.check(eng)
    assert len(sent) == 2


def test_recovery_says_the_gpu_is_back_exactly_once():
    w, sent, _ = _watch()
    w.check(Eng(True))
    w.check(Eng(False))
    w.check(Eng(False))
    assert sent[-1] == BACK_TEXT and len(sent) == 2


def test_an_engine_without_the_attribute_never_warns():
    w, sent, _ = _watch()
    w.check(object())  # MLX / bare CPU engines
    assert sent == []


def test_warn_text_flattens_and_clips_a_noisy_reason():
    text = warn_text("a\nb  " + "x" * 500)
    assert "\n" not in text and len(text) < 300
