"""Adapter for the built-in fake engine (tests and dry runs)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import yonabe_tune

from ..client import list_model
from ..config import EngineCfg
from .base import ensure_port_free, poll_ready


class FakeEngine:
    gpu_budget_mib: int | None = None  # nothing to limit

    def __init__(self, cfg: EngineCfg, questions: Path):
        self.cfg = cfg
        self.questions = Path(questions)
        self.base_url = f"http://127.0.0.1:{cfg.port}"
        self._proc: subprocess.Popen | None = None
        self._log = None
        self._lock = threading.Lock()

    def already_running(self) -> bool:
        return list_model(self.base_url, timeout=1.0) is not None

    def start(self, settings: dict, overrides: dict[str, str], log_path: Path) -> None:
        ensure_port_free(self.base_url)
        # Overrides are extra knobs of the fake server (die_after, break_port) that are not
        # part of the search space, so competitors can simulate crashes and failed starts.
        overrides = dict(overrides)
        broken_port = overrides.pop("break_port", None) or self.cfg.options.get("break_port")
        port = self.cfg.port + 1 if broken_port else self.cfg.port
        settings = {**settings, **overrides}
        env = {**os.environ, "PYTHONPATH": str(Path(yonabe_tune.__file__).resolve().parents[1])}
        log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log = open(log_path, "ab")
        self._proc = subprocess.Popen(
            [sys.executable, "-m", "yonabe_tune.fake_server", "--port", str(port),
             "--settings", json.dumps(settings), "--questions", str(self.questions)],
            stdout=self._log, stderr=subprocess.STDOUT, env=env)

    def _alive(self) -> bool:
        proc = self._proc  # the watchdog may stop the engine (and clear _proc) meanwhile
        return proc is not None and proc.poll() is None

    def wait_ready(self, timeout_s: float) -> str | None:
        return poll_ready(self.base_url, timeout_s, alive=self._alive, interval_s=0.1)

    def stop(self) -> bool:
        """Stop the fake engine this adapter started. Safe to call from two threads."""
        with self._lock:
            proc, self._proc = self._proc, None
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(10)
            if self._log is not None:
                self._log.close()
                self._log = None
            return list_model(self.base_url, timeout=1.0) is None

    def not_applied(self, settings: dict, overrides: dict[str, str]) -> list[str] | None:
        return []

    def placed(self) -> tuple[int, int] | None:
        return None

    def info(self) -> dict:
        return {"kind": "fake", "port": self.cfg.port}

    def run_info(self) -> dict:
        return {}

    def request_extra(self) -> dict:
        return {}

    def best_command(self, settings: dict, overrides: dict | None = None) -> str:
        return json.dumps({"settings": settings, "overrides": dict(overrides or {})},
                          ensure_ascii=False, sort_keys=True)
