"""What the PC is doing: GPU, RAM, temperature, watched apps; and a watchdog for trials."""
from __future__ import annotations

import subprocess
import threading
import time
from datetime import datetime
from typing import Callable

import psutil

from . import text
from .config import MachineCfg


_GPU_FIELDS = {"gpu_used_mib": "memory.used", "gpu_temp_c": "temperature.gpu", "gpu_driver": "driver_version",
               "gpu_free_mib": "memory.free", "gpu_util": "utilization.gpu"}


def _gpu() -> dict:
    """What nvidia-smi says about the first NVIDIA GPU; None for everything it does not say."""
    try:
        out = subprocess.run(
            ["nvidia-smi", f"--query-gpu={','.join(_GPU_FIELDS.values())}", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10).stdout
        values = [x.strip() for x in out.strip().splitlines()[0].split(",")]
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        values = []
    read = dict.fromkeys(_GPU_FIELDS)
    for name, value in zip(_GPU_FIELDS, values):
        try:
            read[name] = value if name == "gpu_driver" else int(float(value))
        except ValueError:
            pass  # "[N/A]"
    return read


def gpu_free_mib() -> int | None:
    return _gpu()["gpu_free_mib"]


def snapshot(watch_apps: list[str]) -> dict:
    wanted = {a.lower(): a for a in watch_apps}
    running = set()
    for p in psutil.process_iter(["name"]):
        name = (p.info.get("name") or "").lower()
        if name in wanted:
            running.add(wanted[name])
    return {**_gpu(), "ram_free_gib": psutil.virtual_memory().available / 2**30,
            "apps_running": sorted(running), "time": datetime.now().isoformat(timespec="seconds")}


def short_of_gpu(state: dict, budget_mib: int | None) -> bool:
    free = state.get("gpu_free_mib")
    return budget_mib is not None and free is not None and free < budget_mib


def used_by_others(state: dict, m: MachineCfg) -> bool:
    """Only meaningful while the tuner's own engine is not running."""
    util = state.get("gpu_util")
    return m.gpu_util_max is not None and util is not None and util > m.gpu_util_max


def off_conditions(state: dict, m: MachineCfg, budget_mib: int | None = None) -> list[str]:
    """Reasons the PC is not in the agreed state to measure. Running apps are only reported."""
    reasons = []
    room, free, temp = state.get("gpu_free_mib"), state.get("ram_free_gib"), state.get("gpu_temp_c")
    if short_of_gpu(state, budget_mib):
        reasons.append(text.GPU_SHORT.format(free=room / 1024, budget=budget_mib / 1024))
    if used_by_others(state, m):
        reasons.append(text.GPU_USED.format(util=state["gpu_util"], limit=m.gpu_util_max))
    if free is not None and free < m.ram_min_free_gib:
        reasons.append(text.RAM_LOW.format(free=free, limit=m.ram_min_free_gib))
    if temp is not None and temp > m.gpu_temp_max_c:
        reasons.append(text.GPU_HOT.format(temp=temp, limit=m.gpu_temp_max_c))
    return reasons


class Watchdog:
    """Stops the engine once if RAM runs low, the GPU runs hot, or the trial runs too long."""

    def __init__(self, engine_stop: Callable[[], None], m: MachineCfg, deadline_s: float,
                 snap=snapshot, interval_s: float = 5.0):
        self._engine_stop = engine_stop
        self._m = m
        self._deadline_s = deadline_s
        self._snap = snap
        self._interval_s = interval_s
        self._t0: float | None = None
        self._halt = threading.Event()
        self._thread: threading.Thread | None = None
        self.tripped: str | None = None

    def count_time(self) -> None:
        """Start the trial's clock (the engine is ready; loading has its own time limit)."""
        self._t0 = time.monotonic()

    def start(self, count_time: bool = True) -> None:
        if count_time:
            self.count_time()
        self._thread = threading.Thread(target=self._loop, name="yonabe-tune-watchdog", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._halt.set()
        if self._thread is not None:
            # No timeout: if the watchdog is stopping the engine, the runner must not
            # start the next trial until that stop has finished.
            self._thread.join()
            self._thread = None

    def _check(self) -> str | None:
        if self._t0 is not None and time.monotonic() - self._t0 >= self._deadline_s:
            d = self._deadline_s
            limit = text.MINUTES.format(n=d / 60) if d >= 60 else text.SECONDS.format(n=d)
            return text.TRIP_TIME.format(limit=limit)
        try:
            s = self._snap(self._m.watch_apps)
        except Exception:
            return None  # a failed reading is not a reason to kill a trial
        free, temp = s.get("ram_free_gib"), s.get("gpu_temp_c")
        if free is not None and free < self._m.ram_min_free_gib:
            return text.TRIP_RAM.format(free=free)
        if temp is not None and temp > self._m.gpu_temp_max_c:
            return text.TRIP_HOT.format(temp=temp)
        return None

    def _loop(self) -> None:
        while not self._halt.wait(self._interval_s):
            reason = self._check()
            if reason:
                self.tripped = reason
                try:
                    self._engine_stop()
                except Exception:
                    pass  # the runner calls stop() again in its finally block
                return
