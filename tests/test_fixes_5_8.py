"""Tests for the checkpoint review of tasks 5-8 (safety guarantees)."""
import dataclasses
import threading
import time
import urllib.request
from pathlib import Path

import pytest

import yonabe_tune.engines.strata as strata_mod
from yonabe_tune import client
from yonabe_tune.config import MachineCfg, load_config
from yonabe_tune.engines import make_engine
from yonabe_tune.engines.base import EngineBusy
from yonabe_tune.engines.strata import StrataEngine
from yonabe_tune.probe import Watchdog

from conftest import NO_SUCH_PROCESS, fake_strata_cmd, free_port

ROOT = Path(__file__).resolve().parents[1]
M = MachineCfg(gpu_reserve_mib=4608, ram_min_free_gib=4.0, gpu_temp_max_c=87,
               watch_apps=[], wait_for_quiet_min=0)


def strata_engine(port, **opts):
    cfg = load_config(ROOT / "configs" / "example-strata.toml")
    return StrataEngine(dataclasses.replace(cfg.engine, port=port, options={
        **cfg.engine.options, "process_names": NO_SUCH_PROCESS, **opts}))


def recording_cmd(tmp_path):
    return fake_strata_cmd(tmp_path)


# 1. watchdog / stop race
def test_watchdog_stop_waits_for_a_slow_engine_stop():
    finished = []

    def slow_stop():
        time.sleep(6)
        finished.append(1)

    w = Watchdog(slow_stop, M, deadline_s=0.01, snap=lambda apps: {}, interval_s=0.01)
    w.start()
    time.sleep(0.1)  # let it trip and enter slow_stop
    w.stop()
    assert finished == [1], "Watchdog.stop() returned while the engine was still being stopped"


def test_concurrent_fake_stops_are_safe(tmp_path):
    cfg = load_config(ROOT / "configs" / "example-fake.toml")
    cfg = dataclasses.replace(cfg, engine=dataclasses.replace(cfg.engine, port=free_port()))
    for _ in range(2):
        eng = make_engine(cfg)
        eng.start({"speed": 50, "broken": False}, {}, tmp_path / "f.log")
        assert eng.wait_ready(10) == "fake"
        errors = []

        def stop():
            try:
                eng.stop()
            except Exception as e:  # noqa: BLE001
                errors.append(e)

        ts = [threading.Thread(target=stop) for _ in range(2)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        assert errors == []


# 2. proxies are never used for 127.0.0.1
def test_proxy_env_is_ignored(fake_engine, monkeypatch):
    url = fake_engine({"speed": 50, "broken": False})
    monkeypatch.setenv("HTTP_PROXY", f"http://127.0.0.1:{free_port()}")
    monkeypatch.setenv("http_proxy", f"http://127.0.0.1:{free_port()}")
    monkeypatch.setattr(urllib.request, "_opener", None)
    assert client.list_model(url, 2) == "fake"


# 3. a Strata the tool did not start is detected even without process_names
class _P:
    def __init__(self, name):
        self.info = {"name": name}


def test_strata_detected_by_name_without_process_names(monkeypatch):
    monkeypatch.setattr(strata_mod.psutil, "process_iter", lambda attrs=None: [_P("python.exe"), _P("Strata-Engine.exe")])
    assert strata_engine(free_port(), process_names=[]).already_running() is True


def test_no_strata_process_means_not_running(monkeypatch):
    monkeypatch.setattr(strata_mod.psutil, "process_iter", lambda attrs=None: [_P("python.exe")])
    assert strata_engine(free_port(), process_names=[]).already_running() is False


# 4. never start into a port that is already answering; stop reports whether the port closed
def test_start_refuses_busy_port(fake_engine, tmp_path):
    url = fake_engine({"speed": 50, "broken": False})
    port = int(url.rsplit(":", 1)[1])
    cmd, marker = recording_cmd(tmp_path)
    eng = strata_engine(port, strata_cmd=str(cmd))
    with pytest.raises(EngineBusy):
        eng.start({"mtp": True, "context": "64k", "ja_head": False}, {}, tmp_path / "l.log")
    eng.stop()
    assert not marker.exists(), "nothing may be launched or stopped when the port is busy"


def test_stop_reports_port_closed(tmp_path):
    cmd, _ = recording_cmd(tmp_path)
    eng = strata_engine(free_port(), strata_cmd=str(cmd))
    eng.start({"mtp": True, "context": "64k", "ja_head": False}, {}, tmp_path / "l.log")
    assert eng.stop() is True


# 5. ask has an overall deadline, not only an idle timeout
def test_ask_overall_deadline(fake_engine):
    url = fake_engine({"speed": 7, "broken": False})  # ~1.4 s between chunks, ~2.9 s per answer
    msgs = [{"role": "user", "content": "x"}]
    a = client.ask(url, "fake", msgs, timeout_s=30, extra=None, deadline_s=1.0)
    assert a["error"] and "deadline" in a["error"]
    assert a["total_s"] < 2.5
