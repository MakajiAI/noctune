"""The shape every engine adapter has. The runner talks only to this."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Protocol

from ..client import list_model


class EngineRefused(RuntimeError):
    """The adapter will not start the engine; nothing was started."""


class EngineBusy(EngineRefused):
    """An engine this tool did not start is running, so it will not start or stop anything."""


class Engine(Protocol):
    base_url: str
    # GPU memory the engine may use, set by the runner before start(); None: no limit.
    # An adapter that cannot hold its engine to it leaves it: the report shows what was really used.
    gpu_budget_mib: int | None

    def already_running(self) -> bool: ...
    def start(self, settings: dict, overrides: dict[str, str], log_path: Path) -> None: ...
    def wait_ready(self, timeout_s: float) -> str | None: ...
    def stop(self) -> bool: ...

    def not_applied(self, settings: dict, overrides: dict[str, str]) -> list[str] | None:
        """Which settings the engine that is now serving was not started with ("--kv: int8 -> q4_0").

        Asked once it is ready, before anything is measured. [] if all are in place, None if
        the adapter cannot tell.
        """
        ...

    def placed(self) -> tuple[int, int] | None:
        """How many parts of the model this launch planned to put on the GPU, and how many it did.

        Asked once it is ready. None if the adapter cannot tell.
        """
        ...

    def info(self) -> dict: ...

    def run_info(self) -> dict:
        """What the engine chose for this launch and the settings do not say, read after measuring.

        "gpu_slots" is how many parts of the model fit on the GPU: it follows the free
        GPU memory at launch, so it moves the speed of identical settings. {} if unknown.
        """
        ...

    def request_extra(self) -> dict: ...
    def best_command(self, settings: dict, overrides: dict | None = None) -> str: ...


def poll_ready(base_url: str, timeout_s: float, alive=lambda: True, interval_s: float = 0.5) -> str | None:
    """Wait until the engine lists a model; give up at the deadline or if it died."""
    end = time.monotonic() + timeout_s
    while True:
        model = list_model(base_url, timeout=min(2.0, max(timeout_s, 0.1)))
        if model is not None:
            return model
        if not alive() or time.monotonic() >= end:
            return None
        time.sleep(interval_s)


def ensure_port_free(base_url: str) -> None:
    if list_model(base_url, timeout=1.0) is not None:
        raise EngineBusy(f"an engine already answers on {base_url}; stop it first")


def wait_port_closed(base_url: str, timeout_s: float, interval_s: float = 1.0) -> bool:
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        if list_model(base_url, timeout=1.0) is None:
            return True
        time.sleep(interval_s)
    return list_model(base_url, timeout=1.0) is None
