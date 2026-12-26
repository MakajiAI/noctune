"""End-to-end runs of the overnight flow against the fake engine (no GPU needed)."""
import subprocess
import sys
from pathlib import Path

import psutil
import pytest

from yonabe_tune import client
from yonabe_tune.config import load_config
from yonabe_tune.engines import make_engine
from yonabe_tune.heads import RandomHead
from yonabe_tune.ledger import Ledger
from yonabe_tune.runner import run

from conftest import FIXTURE_QUESTIONS, ROOT, free_port, wait_port

FINE = {"gpu_used_mib": 0, "gpu_temp_c": 40, "ram_free_gib": 64.0, "apps_running": [], "time": "t"}


def snap(apps):
    return dict(FINE)


def write_cfg(tmp_path, *, speeds=(50, 100, 150, 200), broken=False, max_trials=3,
              competitors="", baseline_speed=50, ready_min=0.5, port=None):
    lo, hi = speeds[0], speeds[-1]
    step = speeds[1] - speeds[0] if len(speeds) > 1 else 1
    broken_space = '\n[space.broken]\nkind = "bool"\n' if broken else ""
    broken_base = "broken = false\n" if broken else ""
    text = f"""
seed = 3
[machine]
gpu_reserve_mib = 1000000
ram_min_free_gib = 0.0
gpu_temp_max_c = 200
watch_apps = []
wait_for_quiet_min = 0
[engine]
kind = "fake"
port = {port or free_port()}
[space.speed]
kind = "int"
low = {lo}
high = {hi}
step = {step}
{broken_space}
[floors]
[baseline]
speed = {baseline_speed}
{broken_base}
[budget]
max_trials = {max_trials}
max_hours = 1
trial_timeout_min = 2
ready_timeout_min = {ready_min}
[quality]
questions = "{FIXTURE_QUESTIONS.as_posix()}"
{competitors}
"""
    p = tmp_path / "cfg.toml"
    p.write_text(text, encoding="utf-8")
    return load_config(p)


def go(cfg, out, engine=None):
    return run(cfg, out, RandomHead(cfg.seed), engine or make_engine(cfg), snap=snap,
               say=lambda s: None, sleep=lambda s: None)


def fake_servers_alive() -> int:
    n = 0
    for p in psutil.process_iter(["cmdline"]):
        cmd = " ".join(p.info.get("cmdline") or [])
        if "yonabe_tune.fake_server" in cmd and str(FIXTURE_QUESTIONS) in cmd:
            n += 1
    return n


def test_full_run_finds_faster_setting(tmp_path):
    cfg = write_cfg(tmp_path)
    out = go(cfg, tmp_path / "run")
    assert out["exit_code"] == 0
    assert out["best"]["settings"]["speed"] > 50
    assert out["verdict"] == "faster"
    assert len(Ledger(tmp_path / "run" / "results.jsonl").find("confirm")) == 4


def test_broken_setting_never_wins(tmp_path):
    cfg = write_cfg(tmp_path, speeds=(50, 100), broken=True, max_trials=3)
    out = go(cfg, tmp_path / "run")
    assert out["best"]["settings"]["broken"] is False
    rows = Ledger(tmp_path / "run" / "results.jsonl").find("search")
    assert any(r["settings"]["broken"] for r in rows), "the broken setting should have been tried"


def test_refuses_when_engine_already_running(tmp_path):
    port = free_port()
    cfg = write_cfg(tmp_path, port=port)
    other = subprocess.Popen([sys.executable, "-m", "yonabe_tune.fake_server", "--port", str(port),
                              "--questions", str(FIXTURE_QUESTIONS)],
                             env={**__import__("os").environ, "PYTHONPATH": str(ROOT / "src")})
    try:
        assert wait_port(port)
        out = go(cfg, tmp_path / "run")
        assert out["exit_code"] == 2
        assert Ledger(tmp_path / "run" / "results.jsonl").records() == []
        assert other.poll() is None, "a process this tool did not start must keep running"
    finally:
        other.kill()
        other.wait(5)


def test_resume_skips_done_trials(tmp_path):
    out_dir = tmp_path / "run"
    go(write_cfg(tmp_path, max_trials=1), out_dir)
    first = Ledger(out_dir / "results.jsonl").records()
    go(write_cfg(tmp_path, max_trials=3), out_dir)
    led = Ledger(out_dir / "results.jsonl")
    assert len(led.find("baseline")) == 2
    keys = [r["key"] for r in led.find("search")]
    assert len(keys) == len(set(keys)) == 3
    assert led.records()[: len(first)] == first


def test_crash_mid_trial_continues(tmp_path):
    comp = '[[competitors]]\nname = "dies"\noverrides = { die_after = "1" }\n'
    cfg = write_cfg(tmp_path, competitors=comp, max_trials=1)
    out = go(cfg, tmp_path / "run")
    led = Ledger(tmp_path / "run" / "results.jsonl")
    row = next(r for r in led.find("competitor") if r["name"] == "dies")
    assert row["status"] == "failed"
    assert len(led.find("search")) == 1
    assert out["exit_code"] == 0
    assert fake_servers_alive() == 0


def test_start_failure_recorded(tmp_path):
    comp = '[[competitors]]\nname = "no-port"\noverrides = { break_port = "1" }\n'
    cfg = write_cfg(tmp_path, competitors=comp, max_trials=1, ready_min=0.05)
    go(cfg, tmp_path / "run")
    led = Ledger(tmp_path / "run" / "results.jsonl")
    row = next(r for r in led.find("competitor") if r["name"] == "no-port")
    assert row["status"] == "start_failed"
    assert len(led.find("search")) == 1
    assert fake_servers_alive() == 0


def test_space_exhausted_goes_to_confirm(tmp_path):
    cfg = write_cfg(tmp_path, speeds=(50, 100, 150), max_trials=10)
    out = go(cfg, tmp_path / "run")
    led = Ledger(tmp_path / "run" / "results.jsonl")
    assert len(led.find("search")) == 2  # 3 points minus the baseline
    assert len(led.find("confirm")) == 4
    assert out["verdict"] in ("faster", "no_difference")


class CountingEngine:
    def __init__(self, inner):
        self.inner = inner
        self.stops = 0

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def stop(self):
        self.stops += 1
        return self.inner.stop()


def test_keyboard_interrupt_stops_engine(tmp_path, monkeypatch):
    cfg = write_cfg(tmp_path)
    eng = CountingEngine(make_engine(cfg))

    def boom(*a, **k):
        raise KeyboardInterrupt

    monkeypatch.setattr(client, "run_quality", boom)
    with pytest.raises(KeyboardInterrupt):
        go(cfg, tmp_path / "run", engine=eng)
    assert eng.stops >= 1
    assert fake_servers_alive() == 0
