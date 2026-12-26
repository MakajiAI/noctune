"""Findings of the whole-branch review of phase 1 (I1-I9)."""
import functools
import sys
import time

import psutil
import pytest

import yonabe_tune.engines.strata as strata_mod
from yonabe_tune import probe, text
from yonabe_tune.config import ConfigError
from yonabe_tune.confirm import judge_rows
from yonabe_tune.engines.base import EngineBusy, EngineRefused
from yonabe_tune.ledger import Ledger
from yonabe_tune.report import summary_from_records, write_report

from conftest import fake_strata_cmd, free_port
from test_fixes_5_8 import strata_engine
from test_minors_9_11 import Sim
from test_real_run_findings import BASE, report
from test_report_cli import records_no_difference, row
from test_runner import FINE, write_cfg


def py_child(tmp_path, name, code):
    """A .cmd line that runs a Python child, as strata.cmd does."""
    script = tmp_path / name
    script.write_text(code, encoding="utf-8")
    return f'"{sys.executable}" "{script}"'


def running(script_name):
    return [p for p in psutil.process_iter(["name", "cmdline"]) if (p.info["name"] or "").startswith("python")
            and any(a.endswith(script_name) for a in p.info["cmdline"] or [])]


# I1. a launcher still preparing must not bring the engine up after stop()
def test_stop_ends_a_launcher_that_is_still_preparing(tmp_path):
    started = tmp_path / "engine-started"
    late = py_child(tmp_path, "late_engine.py", f"import time; time.sleep(8); open({str(started)!r}, 'w')")
    cmd, marker = fake_strata_cmd(tmp_path, launch=f'echo %* | findstr /C:"--stop" >nul || {late}')
    eng = strata_engine(free_port(), strata_cmd=str(cmd))
    eng.start(BASE, {}, tmp_path / "l.log")
    end = time.monotonic() + 10
    while not running("late_engine.py") and time.monotonic() < end:
        time.sleep(0.1)
    assert eng.stop() is True
    assert running("late_engine.py") == []
    assert not started.exists()


def test_stop_is_not_done_while_an_engine_process_remains(tmp_path, monkeypatch):
    cmd, _ = fake_strata_cmd(tmp_path)
    eng = strata_engine(free_port(), strata_cmd=str(cmd))
    eng.start(BASE, {}, tmp_path / "l.log")
    monkeypatch.setattr(strata_mod, "STOP_TIMEOUT_S", 2)
    monkeypatch.setattr(eng, "already_running", lambda: True)
    assert eng.stop() is False


# I2. a Strata on another port, or still loading, is never touched
def test_start_refuses_when_any_strata_is_running(tmp_path, monkeypatch):
    cmd, marker = fake_strata_cmd(tmp_path)
    eng = strata_engine(free_port(), strata_cmd=str(cmd))
    monkeypatch.setattr(eng, "already_running", lambda: True)
    with pytest.raises(EngineBusy):
        eng.start(BASE, {}, tmp_path / "l.log")
    eng.stop()
    assert not marker.exists()


def test_trial_waits_when_someone_else_runs_the_engine(tmp_path, monkeypatch):
    sim = Sim(monkeypatch)
    plain = sim.start

    def start(settings, overrides, log_path):
        if sim.calls == 2:  # both baselines are done
            sim.calls += 1
            raise EngineBusy("busy")
        plain(settings, overrides, log_path)

    sim.start = start
    sim.go(write_cfg(tmp_path, max_trials=2), tmp_path / "run")
    led = Ledger(tmp_path / "run" / "results.jsonl")
    assert [r["status"] for r in led.find("search")] == ["ok", "ok"]
    assert Ledger(tmp_path / "run" / "waits.jsonl").records()[0]["reasons"] == ["busy"]


# I3. updates during a run
def test_strata_needs_a_feed_folder():
    with pytest.raises(ConfigError, match="feed"):
        strata_engine(free_port(), feed="")


# I4. a plan that hangs
def test_hanging_plan_is_cut_off(tmp_path, monkeypatch):
    hang = py_child(tmp_path, "hanging_plan.py", "import time; time.sleep(20)")
    cmd, _ = fake_strata_cmd(tmp_path, plan_cmd=hang)
    eng = strata_engine(free_port(), strata_cmd=str(cmd))
    monkeypatch.setattr(strata_mod, "PLAN_TIMEOUT_S", 2)
    t0 = time.monotonic()
    with pytest.raises(EngineRefused):
        eng.start(BASE, {}, tmp_path / "l.log")
    assert time.monotonic() - t0 < 10
    assert running("hanging_plan.py") == []


# I5. the report's "best settings" are the ones in best.txt
def best_section(body):
    return body.split(text.H_BEST)[1].split("\n## ")[0]


def test_best_section_keeps_the_baseline_unless_faster(tmp_path):
    chosen, _, other = best_section(report(tmp_path, records_no_difference())).partition(text.H_NOT_ADOPTED)
    assert '"speed": 20' in chosen and '"speed": 40' not in chosen
    assert "search-1" in other and '"speed": 40' in other


def faster_records():
    recs = records_no_difference()
    for r, tps in zip(recs[5:], (50.0, 60.0, 62.0, 51.0)):
        r["tps"] = tps
    return recs


def test_best_section_shows_the_winner_and_the_gain(tmp_path):
    recs = faster_records()
    assert summary_from_records(recs)["verdict"] == "faster"
    chosen = best_section(report(tmp_path, recs))
    assert '"speed": 40' in chosen and text.H_NOT_ADOPTED not in chosen
    assert "+10.8" in chosen and "+21.4%" in chosen  # mean 61.0 against 50.25, the four baseline runs of the verdict


def test_report_says_how_far_the_candidate_was_from_the_baseline(tmp_path):
    body = best_section(report(tmp_path, records_no_difference()))
    assert "+2.8" in body and "+5.4%" in body  # mean 53.5 against 50.75


# I6. "faster" needs a gap larger than the run-to-run spread of every baseline run
def abba(*tps):
    return [{"status": "ok", "correct": 4, "tps": t} for t in tps]


@pytest.mark.parametrize("first_two, final, verdict", [
    ((100, 100), (100, 110, 110, 100), "faster"),
    ((100, 100), (92, 100.1, 100.2, 100), "no_difference"),   # gap about 2, spread 8
    ((109, 100), (100, 107, 108, 100), "no_difference"),      # an earlier baseline run was faster
    ((100, 100), (100, 80, 81, 100), "slower"),
    ((None, 100), (100, 110, 110, 100), "inconclusive"),
])
def test_faster_must_beat_every_baseline_run(first_two, final, verdict):
    assert judge_rows(abba(*final), abba(*first_two)) == verdict


# I8. what exactly was measured
def test_strata_info_names_the_installed_versions(tmp_path):
    (tmp_path / "t" / "bin").mkdir(parents=True)
    (tmp_path / "t" / "VERSION").write_text("0.1.72\n", encoding="utf-8")
    for d in ("engine/0.1.73-win", "shapes/q4_lite/engine/0.1.77-win"):
        (tmp_path / "c" / d).mkdir(parents=True)
    eng = strata_engine(free_port(), strata_cmd=str(tmp_path / "t" / "bin" / "strata.cmd"),
                        components_dir=str(tmp_path / "c"))
    info = eng.info()
    assert info["strata_version"] == "0.1.72"
    assert info["installed_engines"] == ["engine/0.1.73-win", "shapes/q4_lite/engine/0.1.77-win"]


def test_strata_run_info_has_the_engine_version(tmp_path):
    cmd, _ = fake_strata_cmd(tmp_path, launch="echo     Engine for Qwen Qwen4-35B-A3B 0.1.77 (cuda) is installed.")
    eng = strata_engine(free_port(), strata_cmd=str(cmd))
    eng.start(BASE, {}, tmp_path / "l.log")
    eng._proc.wait(20)
    assert eng.run_info()["engine_version"] == "0.1.77 (cuda)"
    eng.stop()


def test_gpu_driver_is_recorded(monkeypatch):
    monkeypatch.setattr(probe.subprocess, "run",
                        lambda *a, **k: type("R", (), {"stdout": "1528, 34, 591.44\n"})())
    s = probe.snapshot([])
    assert (s["gpu_used_mib"], s["gpu_temp_c"], s["gpu_driver"]) == (1528, 34, "591.44")


def test_report_lists_every_version_that_was_measured(tmp_path):
    recs = records_no_difference()
    recs[0]["engine_info"] = {"engine_version": "0.1.76 (cuda)"}
    recs[1]["engine_info"] = {"engine_version": "0.1.77 (cuda)"}
    recs[0]["state"]["gpu_driver"] = "591.44"
    body = report(tmp_path, recs)
    assert text.REPORT_VERSIONS.format(engine="0.1.76 (cuda), 0.1.77 (cuda)", driver="591.44") in body


# I9. RAM and temperature are watched while the model loads
def test_low_ram_while_loading_aborts_the_trial(tmp_path, monkeypatch):
    monkeypatch.setattr(probe, "Watchdog", functools.partial(probe.Watchdog, interval_s=0.01))
    sim = Sim(monkeypatch)
    stopped = []
    sim.stop = lambda: stopped.append(1) or True

    def wait_ready(timeout_s):
        end = time.monotonic() + 5
        while not stopped and time.monotonic() < end:
            time.sleep(0.01)
        return None

    sim.wait_ready = wait_ready
    sim.go(write_cfg(tmp_path), tmp_path / "run",
           snap=lambda apps: {**FINE, "ram_free_gib": -1.0} if sim.logs else dict(FINE))
    first = Ledger(tmp_path / "run" / "results.jsonl").records()[0]
    assert first["status"] == "aborted" and "RAM" in first["error"]


def test_loading_time_does_not_count_toward_the_trial_limit():
    calls = []
    from test_probe import M, state
    w = probe.Watchdog(lambda: calls.append(1), M, deadline_s=0.2, snap=lambda apps: state(), interval_s=0.01)
    w.start(count_time=False)
    time.sleep(0.5)
    assert w.tripped is None
    w.count_time()
    time.sleep(0.5)
    w.stop()
    assert w.tripped and calls == [1]
