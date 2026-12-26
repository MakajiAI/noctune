"""Adapter for Strata (github.com/Niko1221/Strata).

Strata's own stop command (`strata launch --stop`) stops any running Strata, so
this adapter only ever calls it after starting Strata itself, and the runner
refuses to begin when a Strata is already running.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path

import psutil

from .. import probe, text
from ..client import list_model
from ..config import ConfigError, EngineCfg, check_names, str_list
from ..proc import DETACH, kill_tree, run_captured
from .base import EngineBusy, EngineRefused, ensure_port_free, poll_ready, wait_port_closed

STOP_TIMEOUT_S = 60
PLAN_TIMEOUT_S = 120
BUDGET_SLACK_MIB = 256  # other programs' use moves this much between two readings anyway
BUDGET_LAUNCHES = 3
SETTLE_LOOKS = 2  # looks again before a miss is believed: other programs take memory for a moment
SETTLE_S = 5.0
LAUNCHER_EXIT_S = 2  # how long the launcher may take to end by itself after --stop
_SLOTS = re.compile(rb"expert cache (\d+) slots")
_PLANNED = re.compile(rb"expert cache auto: [^\r\n]*-> (\d+) slots")
_SHRUNK = b"shrinking the expert cache"  # with nothing left to place, no line with the number follows
_STARTED = re.compile(rb"\] \S+ \S+ engine started: ([^\r\n]+)")  # Strata logs the engine's whole command line
# For these families Strata 0.1.78 ignores --kv when the context and MTP equal those of the installed
# setup. The same value as an extra setting (--set kv=...) always reaches the engine.
KV_BY_SET_TOO = ("qwen4-35b-a3b",)
# Extra-setting words that mean "present" and "absent" (Strata's settings.as_argv_changes)
_PRESENT, _ABSENT = ("on", "true", "yes"), ("off", "false", "no", "none")
_ENGINE_VERSION = re.compile(r"Engine for .* (\d\S* \(\S+\)) is installed")
# feed: without it a launch may update (download) the engine, and --plan does not say so.
REQUIRED_OPTIONS = ("strata_cmd", "family", "model", "feed")
OPTIONS = (*REQUIRED_OPTIONS, "data_dir", "components_dir", "ja_head_path", "model_path", "process_names", "vram_reserve_mib")
RESERVE = "set.vram-reserve-mib"  # GPU memory Strata leaves free; it fills all the rest
DEFAULT_RESERVE_MIB = 960  # what Strata 0.1.78 writes by itself on Windows with a 12 GB card
# A .cmd/.bat is run through cmd.exe, which would read these characters in an
# argument as shell syntax (Python does not escape them), so they are refused.
CMD_UNSAFE = set('&|<>^%"!\r\n')


def _tokens(context: str) -> str:
    """"64k" -> "65536", as the engine is told."""
    m = re.fullmatch(r"(\d+)([km]?)", str(context).strip().lower())
    return str(int(m[1]) * {"": 1, "k": 1024, "m": 1024 ** 2}[m[2]]) if m else str(context)


def _set_value(key: str, value) -> str:
    if isinstance(value, bool):
        if key.upper().startswith("STRATA_"):
            return "1" if value else "0"  # environment-style switch
        return "on" if value else "off"   # engine setting, like --set draft=on
    return str(value)


class StrataEngine:
    gpu_budget_mib: int | None = None

    def __init__(self, cfg: EngineCfg):
        check_names(cfg.options, "[engine.options] for strata", OPTIONS)
        missing = [k for k in REQUIRED_OPTIONS if not cfg.options.get(k)]
        if missing:
            raise ConfigError(f"[engine.options] for strata needs: {', '.join(missing)}")
        str_list(cfg.options.get("process_names", []), "engine.options", "process_names")
        self.cfg = cfg
        self.opt = cfg.options
        self.base_url = f"http://127.0.0.1:{cfg.port}"
        self._started = False
        self._proc: subprocess.Popen | None = None
        self._log = None
        self._log_path: Path | None = None
        self._lock = threading.Lock()
        self._reserve: dict[str, int] = {}  # the reserve this launch was given to keep to the budget
        self._learned: dict[int, int] = {}  # budget -> how much more must be kept free to hold it
        self._free_before: int | None = None
        self._asked: tuple | None = None    # what start() was given; None once stopped
        self._planned: set[tuple[str, ...]] = set()
        self._engine_logs: dict[Path, int] | None = None  # sizes just before our launch

    def build_argv(self, settings: dict, overrides: dict[str, str], daily: bool = False) -> list[str]:
        """The launch command. daily=True leaves out what only an unattended run needs."""
        fixed = {"--family": self.opt["family"], "--model": self.opt["model"], "--parallel": "1",
                 "--vision": "off", "--tune": "skip", "--access": "local", "--port": str(self.cfg.port)}
        if not daily:
            fixed["--feed"] = self.opt["feed"]
        tuned: dict[str, str] = {}
        sets: list[str] = []
        for name, value in settings.items():
            if name == "mtp":
                tuned["--mtp"] = "on" if value else "off"
            elif name in ("kv", "context"):
                tuned[f"--{name}"] = str(value)
            elif name == "pool_cores":
                tuned["--pool-cores"] = str(value)
            elif name == "ja_head":
                if value:
                    if not self.opt.get("ja_head_path"):
                        raise ConfigError("ja_head needs [engine.options] ja_head_path")
                    sets.append(f"native-head-gguf={self.opt['ja_head_path']}")
            elif name.startswith("set."):
                sets.append(f"{name[4:]}={_set_value(name[4:], value)}")
            else:
                raise ConfigError(f"strata does not know the setting '{name}'")
        flags = {**fixed, **tuned, **overrides}
        if "--kv" in flags and self.opt["family"] in KV_BY_SET_TOO:
            sets.append(f"kv={flags['--kv']}")
        argv = [str(self.opt["strata_cmd"]), "launch"]
        for flag, value in flags.items():
            argv += [flag, str(value)]
        for s in sets:
            argv += ["--set", s]
        argv += ["--no-api-key"] if daily else ["--no-api-key", "--yes", "--no-tui"]
        if str(self.opt["strata_cmd"]).lower().endswith((".cmd", ".bat")):
            for arg in argv[1:]:
                bad = sorted(CMD_UNSAFE.intersection(arg))
                if bad:
                    raise ConfigError(f"argument {arg!r} has a character cmd.exe would misread: {bad}")
        return argv

    def _env(self) -> dict:
        env = dict(os.environ)
        if self.opt.get("data_dir"):
            env["STRATA_DATA_DIR"] = str(self.opt["data_dir"])
        if self.opt.get("components_dir"):
            env["STRATA_COMPONENTS_DIR"] = str(self.opt["components_dir"])
        return env

    def already_running(self) -> bool:
        if list_model(self.base_url, timeout=1.0) is not None:
            return True
        # `strata launch --stop` stops every Strata, so any Strata process counts,
        # even one serving another port. Without configured names, match "strata".
        names = {n.lower() for n in self.opt.get("process_names", [])}
        for p in psutil.process_iter(["name"]):
            name = (p.info.get("name") or "").lower()
            if (name in names) if names else ("strata" in name):
                return True
        return False

    def _refuse_download(self, argv: list[str]) -> None:
        """Ask Strata what this launch would do; refuse if it would fetch a model or an engine.

        With --yes Strata downloads whatever is missing (tens of GB) without asking,
        and nobody is watching an overnight run. An unreadable answer also refuses.
        """
        if tuple(argv) in self._planned:
            return
        out, err = self._plan(argv)
        try:
            download = json.loads(out)["plan"]["download"]
            gb = float(download["gb"])
            # unusable: installed, but Strata's own check rejects it and it would fetch a working one
            engine_missing = bool(download["engine_missing"]) or not download["engine_usable"]
        except (ValueError, KeyError, TypeError) as e:
            raise EngineRefused(text.PLAN_UNREADABLE.format(detail=(out or err)[:300])) from e
        what = ([text.DOWNLOAD_MODEL.format(gb=f"{gb:.1f}")] if gb > 0 else []) + \
               ([text.DOWNLOAD_ENGINE] if engine_missing else [])
        if what:
            raise EngineRefused(text.WOULD_DOWNLOAD.format(what=text.REASON_SEP.join(what)))
        self._planned.add(tuple(argv))

    def _plan(self, argv: list[str]) -> tuple[str, str]:
        """What `--plan` printed."""
        try:
            _, out, err = run_captured(argv + ["--plan", "--output", "json"], env=self._env(),
                                       timeout_s=PLAN_TIMEOUT_S)
        except subprocess.TimeoutExpired as e:
            raise EngineRefused(text.PLAN_UNREADABLE.format(detail=f"timeout {PLAN_TIMEOUT_S} s")) from e
        return out, err

    def _own_reserve(self, settings: dict) -> int:
        """What these settings keep free by themselves."""
        return int(settings.get(RESERVE, self.opt.get("vram_reserve_mib", DEFAULT_RESERVE_MIB)))

    def _hold_to_budget(self, settings: dict) -> dict[str, int]:
        """The reserve that should leave Strata the budget: what is free above it is added.

        Strata goes by what CUDA calls free. On Windows that leaves out other programs' memory
        until the card is nearly full, so wait_ready() measures the result and may correct it.
        """
        free = self._free_before = probe.gpu_free_mib() if self.gpu_budget_mib is not None else None
        if free is None:
            return {}
        above = max(0, free - self.gpu_budget_mib)
        return {RESERVE: self._own_reserve(settings) + above + self._learned.get(self.gpu_budget_mib, 0)}

    def _over_budget(self, settings: dict) -> int | None:
        free = probe.gpu_free_mib() if self._free_before is not None else None
        return None if free is None else self._free_before - free - (self.gpu_budget_mib - self._own_reserve(settings))

    def _budget_missed_by(self, settings: dict) -> int:
        """How much more (or, after a correction, less) must be kept free. 0: the launch is fine."""
        over = self._over_budget(settings)
        for _ in range(SETTLE_LOOKS):
            if over is None or over <= BUDGET_SLACK_MIB:
                break
            time.sleep(SETTLE_S)
            again = self._over_budget(settings)
            over = over if again is None else min(over, again)
        if over is None:
            return 0
        learned = self._learned.get(self.gpu_budget_mib, 0)
        # using less is a miss only if a correction caused it: a small model needs less anyway
        return over if over > BUDGET_SLACK_MIB else max(over, -learned) if over < -BUDGET_SLACK_MIB else 0

    def start(self, settings: dict, overrides: dict[str, str], log_path: Path) -> None:
        plain = self.build_argv(settings, overrides)
        if self.already_running():  # any port: our --stop would stop that one too
            raise EngineBusy(text.ENGINE_ALREADY_RUNNING)
        ensure_port_free(self.base_url)  # never measure (or later stop) an engine we did not start
        self._refuse_download(plain)  # the reserve below differs each time and downloads nothing
        free = probe.gpu_free_mib() if self.gpu_budget_mib is not None else None
        if free is not None and free < self.gpu_budget_mib:
            raise EngineBusy(text.GPU_SHORT.format(free=free / 1024, budget=self.gpu_budget_mib / 1024))
        self._asked = (settings, overrides, log_path)
        self._launch(settings, overrides, log_path)

    def _launch(self, settings: dict, overrides: dict[str, str], log_path: Path) -> None:
        self._reserve = self._hold_to_budget(settings)
        argv = self.build_argv({**settings, **self._reserve}, overrides)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log_path = log_path
        self._log = open(log_path, "ab")
        self._engine_logs = self._engine_log_sizes()
        self._started = True  # set before Popen: if launch half-starts, stop() must still run
        self._proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=self._log,
                                      stderr=subprocess.STDOUT, env=self._env(), **DETACH)

    def _launcher_ok(self) -> bool:
        """False once the launcher has exited with an error (no point waiting further)."""
        proc = self._proc  # the watchdog may stop the engine (and clear _proc) meanwhile
        if proc is None:
            return False
        code = proc.poll()
        return code is None or code == 0

    def wait_ready(self, timeout_s: float) -> str | None:
        """The served model once it answers and keeps to the GPU memory budget."""
        end = time.monotonic() + timeout_s
        for launches_left in reversed(range(BUDGET_LAUNCHES)):
            model = poll_ready(self.base_url, end - time.monotonic(), alive=self._launcher_ok, interval_s=2.0)
            asked = self._asked
            if model is None or asked is None:
                return None
            missed_by = self._budget_missed_by(asked[0])
            if not missed_by or not launches_left:
                return model  # still off after the last launch: the table shows what was really used
            with self._lock:
                if self._asked is None:  # stopped by the watchdog meanwhile
                    return None
                self._learned[self.gpu_budget_mib] = self._learned.get(self.gpu_budget_mib, 0) + missed_by
                if not self._stop_locked():
                    return None
                self._launch(*asked)
        return None

    def stop(self) -> bool:
        """Stop Strata only if this adapter started it. Returns True once the port is closed.

        Safe to call from two threads (the watchdog and the runner): the second
        caller waits for the first to finish.
        """
        self._asked = None  # no further launch, even while wait_ready() is about to repeat one
        with self._lock:
            return self._stop_locked()

    def _stop_locked(self) -> bool:
        if not self._started:
            return list_model(self.base_url, timeout=1.0) is None
        # _started is cleared only at the end: if this stop is interrupted (a second
        # Ctrl+C), the next stop() call still knows this tool started Strata.
        self._stop_command()
        if self._proc is not None:
            try:
                self._proc.wait(LAUNCHER_EXIT_S)
            except subprocess.TimeoutExpired:
                # Still preparing: it would bring the engine up after this stop. End our own
                # launcher and its children, then stop whatever it had started by then.
                kill_tree(self._proc)
                self._stop_command()
        closed = wait_port_closed(self.base_url, STOP_TIMEOUT_S) and self._wait_engine_gone()
        self._proc = None
        if self._log is not None:
            self._log.close()
            self._log = None
        self._started = False
        return closed

    def _stop_command(self) -> None:
        try:
            subprocess.run([str(self.opt["strata_cmd"]), "launch", "--stop"], env=self._env(),
                           stdin=subprocess.DEVNULL, stdout=self._log or subprocess.DEVNULL,
                           stderr=subprocess.STDOUT, timeout=STOP_TIMEOUT_S, **DETACH)
        except (OSError, subprocess.TimeoutExpired):
            pass

    def _wait_engine_gone(self) -> bool:
        """The engine may hold GPU memory for a moment after its port has closed."""
        end = time.monotonic() + STOP_TIMEOUT_S
        while self.already_running():
            if time.monotonic() >= end:
                return False
            time.sleep(0.5)
        return True

    def info(self) -> dict:
        out = {"kind": "strata", "family": self.opt["family"], "model": self.opt["model"]}
        version = Path(self.opt["strata_cmd"]).parent.parent / "VERSION"
        if version.is_file():
            out["strata_version"] = version.read_text(encoding="utf-8", errors="replace").strip()
        components = Path(self.opt.get("components_dir") or self._state_dir() / "components")
        out["installed_engines"] = sorted(d.relative_to(components).as_posix() for pattern in
                                          ("engine/*", "shapes/*/engine/*") for d in components.glob(pattern))
        model_path = self.opt.get("model_path")
        if model_path and Path(model_path).exists():
            p = Path(model_path)
            files = [p] if p.is_file() else sorted(x for x in p.rglob("*") if x.is_file())
            out["model_files"] = [{"name": f.name, "bytes": f.stat().st_size} for f in files]
        return out

    @staticmethod
    def _state_dir() -> Path:
        """Strata's per-user state folder (its strata_control/paths.py)."""
        if os.name == "nt":
            return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Strata"
        return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "strata"

    def _engine_log_sizes(self) -> dict[Path, int]:
        sizes = {}
        for log in (self._state_dir() / "launch").glob("*.engine.log"):
            try:
                sizes[log] = log.stat().st_size
            except OSError:
                continue
        return sizes

    def _new_log_text(self) -> list[bytes]:
        """What the engine logs gained since start()."""
        new = []
        for log, size in self._engine_log_sizes().items():
            before = self._engine_logs.get(log, 0)
            if size == before:
                continue
            try:
                with open(log, "rb") as f:
                    f.seek(before if size > before else 0)  # smaller: the engine began a new log
                    new.append(f.read())
            except OSError:
                continue
        return new

    def _expected(self, settings: dict) -> dict[str, str]:
        """The engine flags these settings must lead to: a value, or a word for present/absent."""
        want = {}
        for name, value in settings.items():
            if name == "mtp":
                want["--mtp"] = "on" if value else "off"
            elif name == "ja_head":
                want["--native-head-gguf"] = "on" if value else "off"
            elif name == "kv":
                want["--kv"] = str(value)
            elif name == "context":
                want["--max-context"] = _tokens(value)
            elif name == "pool_cores":
                want["--pool-cores"] = str(value)
            elif name.startswith("set.") and not name[4:].upper().startswith("STRATA_"):  # those are environment
                want[f"--{name[4:].removeprefix('--')}"] = _set_value(name[4:], value)
        return want

    def not_applied(self, settings: dict, overrides: dict[str, str]) -> list[str] | None:
        """Compare the settings with the command line Strata logged for the engine it started."""
        if self._engine_logs is None:
            return None
        found = [line for new in self._new_log_text() for line in _STARTED.findall(new)]
        if not found:
            return None
        if overrides:  # e.g. --tune quick: there the engine is meant to choose for itself
            return []
        args = found[-1].decode("utf-8", "replace").split()  # the last start is the one that serves
        wrong = []
        for flag, want in self._expected({**settings, **self._reserve}).items():
            got = args[args.index(flag) + 1] if flag in args[:-1] else ("on" if flag in args else None)
            word = want.lower()
            if word in _PRESENT + _ABSENT:
                if (got is not None) != (word in _PRESENT):
                    wrong.append(f"{flag}: {want} -> {'off' if got is None else 'on'}")
            elif got != want:
                wrong.append(f"{flag}: {want} -> {got}")
        return wrong

    def _slots(self) -> int | None:
        """The model parts this launch put on the GPU, from the engine log."""
        logs = self._new_log_text() if self._engine_logs is not None else []
        found = [n for new in logs for n in _SLOTS.findall(new)]
        if found:
            return int(found[-1])  # the last start is the one that serves
        return 0 if any(_SHRUNK in new for new in logs) else None

    def placed(self) -> tuple[int, int] | None:
        slots = self._slots()
        planned = [n for new in self._new_log_text() for n in _PLANNED.findall(new)] if slots is not None else []
        return (int(planned[-1]), slots) if planned else None

    def run_info(self) -> dict:
        """The engine version (from our launch log) and this launch's expert-cache slots
        (from what the engine log gained since start())."""
        if self._engine_logs is None or self._log_path is None:
            return {}
        info = {}
        version = _ENGINE_VERSION.search(self._log_path.read_text(encoding="utf-8", errors="replace"))
        if version:
            info["engine_version"] = version.group(1)
        slots = self._slots()
        if slots is not None:
            info["gpu_slots"] = slots
        return info

    def request_extra(self) -> dict:
        return {}

    def best_command(self, settings: dict, overrides: dict | None = None) -> str:
        """Lines for a .cmd file: the folders Strata needs, then the launch command.

        --vision, --parallel and --tune stay: they are part of what was measured.
        """
        folders = [f'set "{var}={self.opt[name]}"' for var, name in
                   (("STRATA_DATA_DIR", "data_dir"), ("STRATA_COMPONENTS_DIR", "components_dir"))
                   if self.opt.get(name)]
        argv = self.build_argv(settings, dict(overrides or {}), daily=True)
        return "\n".join(folders + [subprocess.list2cmdline(argv)])
