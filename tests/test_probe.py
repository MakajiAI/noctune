import dataclasses
import threading
import time

from yonabe_tune.config import MachineCfg
from yonabe_tune.probe import Watchdog, off_conditions, snapshot

M = MachineCfg(gpu_reserve_mib=4608, ram_min_free_gib=4.0, gpu_temp_max_c=87,
               watch_apps=["chrome.exe"], wait_for_quiet_min=0)


def state(**kw):
    base = {"gpu_used_mib": 3000, "gpu_temp_c": 50, "ram_free_gib": 20.0, "apps_running": [], "time": "t"}
    return {**base, **kw}


def test_off_conditions_gpu_busy():
    reasons = off_conditions(state(gpu_free_mib=6000), M, 7000)
    assert len(reasons) == 1
    assert "GPU" in reasons[0]


def test_off_conditions_ram_and_temp():
    assert len(off_conditions(state(ram_free_gib=1.0, gpu_temp_c=95), M)) == 2


def test_none_values_are_not_checked():
    assert off_conditions(state(gpu_used_mib=None, gpu_temp_c=None, ram_free_gib=None), M) == []


def test_apps_do_not_block():
    assert off_conditions(state(apps_running=["chrome.exe"]), M) == []


def test_snapshot_has_all_keys():
    s = snapshot(["definitely-not-running.exe"])
    assert set(s) >= {"gpu_used_mib", "gpu_temp_c", "ram_free_gib", "apps_running", "time"}
    assert s["apps_running"] == []
    assert s["ram_free_gib"] > 0


def _counting_stop():
    calls = []
    return calls, lambda: calls.append(1)


def test_watchdog_trips_on_low_ram():
    seq = iter([state(), state(ram_free_gib=1.0)])
    snap = lambda apps: next(seq, state(ram_free_gib=1.0))
    calls, stop = _counting_stop()
    w = Watchdog(stop, M, deadline_s=60, snap=snap, interval_s=0.01)
    w.start()
    time.sleep(0.3)
    w.stop()
    assert w.tripped and "RAM" in w.tripped
    assert len(calls) == 1


def test_watchdog_deadline():
    calls, stop = _counting_stop()
    w = Watchdog(stop, M, deadline_s=0.05, snap=lambda apps: state(), interval_s=0.01)
    w.start()
    time.sleep(0.3)
    w.stop()
    assert w.tripped and "時間" in w.tripped
    assert len(calls) == 1


def test_watchdog_quiet_when_fine():
    calls, stop = _counting_stop()
    w = Watchdog(stop, M, deadline_s=60, snap=lambda apps: state(), interval_s=0.01)
    w.start()
    time.sleep(0.1)
    w.stop()
    assert w.tripped is None
    assert calls == []
    assert not any(t.name == "yonabe-tune-watchdog" for t in threading.enumerate())


def test_a_busy_gpu_is_a_reason_only_when_a_limit_is_set():
    m = MachineCfg(gpu_reserve_mib=0, ram_min_free_gib=0.0, gpu_temp_max_c=99, watch_apps=[], wait_for_quiet_min=0)
    state = {"gpu_util": 40, "gpu_free_mib": 9000, "ram_free_gib": 9.0, "gpu_temp_c": 40}
    assert off_conditions(state, m) == []
    limited = dataclasses.replace(m, gpu_util_max=10)
    assert len(off_conditions(state, limited)) == 1 and off_conditions({**state, "gpu_util": 10}, limited) == []
    assert off_conditions({**state, "gpu_util": None}, limited) == []
