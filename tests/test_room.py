"""The GPU memory budget: how much the engine may use, so that all trials of a night are alike."""
import dataclasses

import pytest

from yonabe_tune import probe, room
from yonabe_tune.config import ConfigError, load_config
from yonabe_tune.engines.base import EngineBusy

from conftest import fake_strata_cmd, free_port
from test_applied_settings import ASKED, STARTED, sets
from test_fixes_5_8 import strata_engine
from test_probe import M, state
from test_runner import write_cfg


# ---------- reading the GPU ----------
def test_snapshot_reads_free_memory_and_load(monkeypatch):
    monkeypatch.setattr(probe.subprocess, "run",
                        lambda *a, **k: type("R", (), {"stdout": "4838, 45, 591.44, 7157, 12\n"})())
    s = probe.snapshot([])
    assert (s["gpu_used_mib"], s["gpu_free_mib"], s["gpu_util"]) == (4838, 7157, 12)


# ---------- the budget ----------
GPU = {"gpu_used_mib": 4838, "gpu_free_mib": 7157}


def test_the_budget_is_what_is_left_after_the_reserve():
    assert room.default_budget(state(**GPU), M) == 4838 + 7157 - 4608


def test_a_budget_from_the_config_wins():
    assert room.default_budget(state(**GPU), dataclasses.replace(M, gpu_budget_mib=6000)) == 6000


@pytest.mark.parametrize("machine, reading", [
    (dataclasses.replace(M, gpu_reserve_mib=1_000_000), GPU), (M, {"gpu_used_mib": None, "gpu_free_mib": None}), (M, {})])
def test_without_a_reading_or_with_a_huge_reserve_there_is_no_budget(machine, reading):
    assert room.default_budget(state(**reading), machine) is None


def test_the_smaller_budget_leaves_a_margin_and_is_a_round_number():
    assert room.smaller_budget(state(gpu_free_mib=7157)) == 6400
    assert room.smaller_budget(state(gpu_free_mib=700)) is None
    assert room.smaller_budget(state()) is None


def test_too_little_free_memory_is_off_conditions():
    assert probe.off_conditions(state(**GPU), M, 7157) == []
    [reason] = probe.off_conditions(state(**GPU), M, 7387)
    assert "7.0" in reason and "7.2" in reason
    assert probe.off_conditions(state(gpu_used_mib=11_000, gpu_free_mib=995), M, None) == []


@pytest.mark.parametrize("line", ["gpu_budget_mib = 0", 'gpu_budget_mib = "6GB"', 'when_short = "maybe"'])
def test_bad_budget_settings_are_config_errors(tmp_path, line):
    write_cfg(tmp_path)
    p = tmp_path / "cfg.toml"
    p.write_text(p.read_text(encoding="utf-8").replace("[machine]", "[machine]\n" + line), encoding="utf-8")
    with pytest.raises(ConfigError, match=line.split()[0]):
        load_config(p)


def test_budget_settings_are_optional(tmp_path):
    m = write_cfg(tmp_path).machine
    assert (m.gpu_budget_mib, m.when_short) == (None, "ask")


# ---------- Strata takes all the free memory, so the rest is added to its reserve ----------
@pytest.fixture
def launched(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    log = tmp_path / "Strata" / "launch" / "m-64k.engine.log"
    log.parent.mkdir(parents=True)
    cmd, marker = fake_strata_cmd(tmp_path)
    eng = strata_engine(free_port(), strata_cmd=str(cmd), ja_head_path="C:/h.gguf")

    def go(free, budget, settings=ASKED, line=STARTED):
        monkeypatch.setattr(probe, "gpu_free_mib", lambda: free)
        eng.gpu_budget_mib = budget
        eng.start(settings, {}, tmp_path / "l.log")
        eng._proc.wait(20)
        log.write_text(line, encoding="utf-8")
        calls = [x for x in marker.read_text(encoding="utf-8").splitlines() if "--plan" not in x]
        return calls[-1], eng.not_applied(settings, {})
    go.marker = marker
    yield go
    eng.stop()


def test_memory_above_the_budget_is_kept_free(launched):
    call, wrong = launched(10_000, 7000, line=STARTED.replace("--vram-reserve-mib 960", "--vram-reserve-mib 3960"))
    assert "vram-reserve-mib=3960" in call and wrong == []


def test_an_engine_that_ignored_the_budget_is_noticed(launched):
    _, wrong = launched(10_000, 7000, line=STARTED)
    assert wrong == ["--vram-reserve-mib: 3960 -> 960"]


def test_the_reserve_is_added_when_it_is_not_tuned(launched):
    settings = {k: v for k, v in ASKED.items() if k != "set.vram-reserve-mib"}
    assert "vram-reserve-mib=1060" in launched(7100, 7000, settings)[0]


def test_without_a_budget_nothing_is_changed(launched):
    assert "vram-reserve-mib=960" in launched(10_000, None)[0]


def test_strata_does_not_start_with_less_than_the_budget(launched):
    with pytest.raises(EngineBusy):
        launched(6900, 7000)
    calls = launched.marker.read_text(encoding="utf-8").splitlines()
    assert all("--plan" in c for c in calls), "asking what it would do is fine, starting is not"


def test_the_daily_command_keeps_the_tuned_reserve():
    eng = strata_engine(free_port(), ja_head_path="C:/h.gguf")
    eng.gpu_budget_mib = 5000
    assert "vram-reserve-mib=960" in eng.best_command(ASKED)


def test_the_download_check_is_not_repeated_for_every_reserve(launched):
    launched(10_000, 7000)
    plans = launched.marker.read_text(encoding="utf-8").count("--plan")
    assert plans == 1
