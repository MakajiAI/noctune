"""Strata fills what CUDA calls free, and on Windows that leaves out other programs' memory until the
card is nearly full (measured 2026-12-23: 11.0 GB "free" with 9.9 GB really free). So what a launch
really took is measured, and a launch that took too much is repeated with a larger reserve."""
import pytest

from yonabe_tune import probe
from yonabe_tune.engines import strata
from yonabe_tune.engines.strata import DEFAULT_RESERVE_MIB, RESERVE

from conftest import fake_strata_cmd, free_port
from test_applied_settings import ASKED
from test_fixes_5_8 import strata_engine

REAL_FREE = 10_097
CUDA_SEES = 11_181  # what a launch takes and keeps free together, as measured


@pytest.fixture
def gpu(tmp_path, monkeypatch):
    """A Strata whose memory use follows the reserve it was launched with."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    cmd, _ = fake_strata_cmd(tmp_path)
    eng = strata_engine(free_port(), strata_cmd=str(cmd), ja_head_path="C:/h.gguf")

    class Gpu:
        engine, launches, running, sees = eng, [], False, CUDA_SEES
        blind = True  # False: the card is nearly full and CUDA tells the truth

        def free(self):
            if not self.running:
                return REAL_FREE
            return REAL_FREE - ((self.sees if self.blind else REAL_FREE) - self.launches[-1])

        def go(self, budget, **settings):
            eng.gpu_budget_mib = budget
            eng.start({**ASKED, **settings}, {}, tmp_path / "l.log")
            return eng.wait_ready(60)
    g = Gpu()
    popen, stop = strata.StrataEngine._launch, strata.StrataEngine._stop_locked

    def launch(self, *a):
        popen(self, *a)
        g.launches.append(self._reserve.get(RESERVE, DEFAULT_RESERVE_MIB))
        g.running = True

    def stopped(self):
        g.running = False
        return stop(self)
    monkeypatch.setattr(strata.StrataEngine, "_launch", launch)
    monkeypatch.setattr(strata.StrataEngine, "_stop_locked", stopped)
    monkeypatch.setattr(strata, "poll_ready", lambda *a, **k: "m" if g.running else None)
    monkeypatch.setattr(probe, "gpu_free_mib", g.free)
    yield g
    eng.stop()


def taken(g):
    return REAL_FREE - g.free()


def test_a_small_budget_is_kept(gpu):
    assert gpu.go(6144) == "m"
    assert len(gpu.launches) == 2 and taken(gpu) == 6144 - 960


def test_the_next_trial_starts_with_what_was_learned(gpu):
    gpu.go(6144)
    gpu.engine.stop()
    gpu.go(6144, kv="q4_0")
    assert len(gpu.launches) == 3 and taken(gpu) == 6144 - 960


def test_each_budget_learns_for_itself(gpu):
    gpu.go(6144)
    gpu.engine.stop()
    gpu.blind = False
    gpu.go(9216)
    assert len(gpu.launches) == 3 and taken(gpu) == 9216 - 960


def test_a_correction_that_no_longer_fits_is_taken_back(gpu):
    gpu.go(6144)
    gpu.engine.stop()
    gpu.blind = False
    gpu.go(6144)
    assert taken(gpu) == 6144 - 960


def test_a_launch_that_keeps_the_budget_is_not_repeated(gpu):
    gpu.sees = REAL_FREE + 200  # other programs move a little all the time
    gpu.go(6144)
    assert len(gpu.launches) == 1


def test_using_less_than_the_budget_is_fine(gpu):
    gpu.sees = REAL_FREE - 3000  # e.g. the whole model fits
    gpu.go(6144)
    assert len(gpu.launches) == 1


def test_an_engine_that_cannot_keep_it_is_not_restarted_for_ever(gpu, monkeypatch):
    monkeypatch.setattr(probe, "gpu_free_mib", lambda: REAL_FREE - (8000 if gpu.running else 0))
    assert gpu.go(6144) == "m"
    assert len(gpu.launches) == 3


def test_without_a_budget_nothing_is_repeated(gpu):
    gpu.go(None)
    assert len(gpu.launches) == 1


def test_a_stop_during_loading_is_not_followed_by_another_launch(gpu, monkeypatch):
    """The watchdog stops the engine from another thread, e.g. when RAM runs out."""
    def ready(*a, **k):
        gpu.engine.stop()
        return "m"
    monkeypatch.setattr(strata, "poll_ready", ready)
    monkeypatch.setattr(probe, "gpu_free_mib", lambda: REAL_FREE - 8000 if gpu.launches else REAL_FREE)
    assert gpu.go(6144) is None
    assert len(gpu.launches) == 1


def test_the_settings_check_expects_the_corrected_reserve(gpu):
    gpu.go(6144)
    assert gpu.engine._expected({**ASKED, **gpu.engine._reserve})["--vram-reserve-mib"] == str(gpu.launches[-1])
