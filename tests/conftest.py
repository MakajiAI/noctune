import json
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_QUESTIONS = ROOT / "tests" / "fixtures" / "questions4.json"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_port(port: int, timeout: float = 10.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        with socket.socket() as s:
            s.settimeout(0.2)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.05)
    return False


@pytest.fixture
def fake_engine():
    """Start the fake engine with given settings; yields a starter, kills leftovers after."""
    procs = []

    def start(settings: dict) -> str:
        port = free_port()
        p = subprocess.Popen([sys.executable, "-m", "yonabe_tune.fake_server", "--port", str(port),
                              "--settings", json.dumps(settings), "--questions", str(FIXTURE_QUESTIONS)],
                             env={**__import__("os").environ, "PYTHONPATH": str(ROOT / "src")})
        procs.append(p)
        assert wait_port(port), "fake engine did not open its port"
        return f"http://127.0.0.1:{port}"

    yield start
    for p in procs:
        if p.poll() is None:
            p.kill()
            p.wait(5)


NOTHING_TO_DOWNLOAD = '{"plan": {"download": {"gb": 0, "engine_missing": false, "engine_usable": true}}}'
# The owner may be using the real Strata while the tests run: look for a name nobody has.
NO_SUCH_PROCESS = ["yonabe-tune-test-engine.exe"]


def fake_strata_cmd(folder, plan_line: str = NOTHING_TO_DOWNLOAD, launch: str = "exit /b 0",
                    plan_cmd: str | None = None):
    """A stand-in for strata.cmd: records its arguments, answers --plan, else runs `launch`."""
    marker = folder / "calls.txt"
    cmd = folder / "fake-strata.cmd"
    cmd.write_text("@echo off\r\n"
                   f'echo %* >> "{marker}"\r\n'
                   'echo %* | findstr /C:"--plan" >nul && goto plan\r\n'
                   f"{launch}\r\n"
                   ":plan\r\n"
                   f"{plan_cmd or 'echo ' + plan_line}\r\n", encoding="utf-8")
    return cmd, marker


@pytest.fixture(autouse=True)
def toasts(monkeypatch):
    """The notifications a test caused, instead of showing them on the owner's screen."""
    from yonabe_tune import notify
    shown = []
    monkeypatch.setattr(notify, "toast", lambda title, body: shown.append((title, body)))
    return shown


@pytest.fixture(autouse=True)
def no_settling(monkeypatch):
    """No real pause before a budget miss is believed."""
    monkeypatch.setattr("yonabe_tune.engines.strata.SETTLE_S", 0)
