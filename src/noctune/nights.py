"""A series of nights: each one starts from what the earlier ones confirmed. Optionally only when nobody uses the GPU."""
from __future__ import annotations

import dataclasses
import json
import time
from pathlib import Path
from statistics import mean
from typing import Callable

from . import carry, probe, text
from .carry import META, Start
from .compare import run_result
from .config import Config
from .engines.base import Engine
from .heads import make_head as default_head
from .ledger import Ledger
from .report import STOP_VERDICTS, WAITS_FILE, summary_from_records, write_best, write_report
from .room import default_budget
from .runner import EXIT_ENGINE_RUNNING, EXIT_SETUP_CHANGED, SETUP_FILE, run, setup_fingerprint
from .space import build_space

IDLE_POLL_S = 15
IDLE_UTIL_MAX = 10  # percent; a desktop with a browser stays below it most of the time
OVERVIEW_FILE = "nights.md"


# ---------- the end of a run ----------
def write_meta(out: Path, cfg: Config, stopped: str | None) -> None:
    """What the report needs that the table cannot show: the engine, and why the run stopped early."""
    out.mkdir(parents=True, exist_ok=True)
    (out / META).write_text(json.dumps({"engine": cfg.engine.kind, "stopped": stopped,
                                        "budget": dataclasses.asdict(cfg.budget)},
                                       ensure_ascii=False), encoding="utf-8")


def make_report(out: Path) -> Path:
    meta = json.loads((out / META).read_text(encoding="utf-8")) if (out / META).exists() else {}
    led = Ledger(out / "results.jsonl")
    records = led.records()
    start = carry.load(out)
    # run.json is written when a run ends; without it the run was killed or is still going
    summary = summary_from_records(records, meta.get("stopped") if meta else "interrupted", start and start.standard)
    about = []
    if start:
        about.append(text.REPORT_FROM.format(source=start.taken_from) if start.taken_from else text.REPORT_FIRST)
        if start.standard is not None:
            about.append(text.REPORT_STANDARD.format(standard=start.standard))
    return write_report(out, summary, records, meta.get("engine", "?"), led.skipped_lines(), about)


def finish(out: Path, cfg: Config, engine: Engine, summary: dict, say: Callable[[str], None] = print) -> None:
    """run.json, the report and best.txt of a run that has ended."""
    stopped = summary["verdict"] if summary["verdict"] in STOP_VERDICTS else None
    write_meta(out, cfg, stopped)
    say(str(make_report(out)))
    if summary["verdict"] != "baseline_failed":
        records = Ledger(out / "results.jsonl").records()
        say(str(write_best(out, summary_from_records(records, stopped, carry.standard_of(out)), engine, cfg)))
        say(text.BEST_FILE_NOTE)


# ---------- waiting for a GPU nobody uses ----------
def wait_idle(cfg: Config, engine: Engine, budget: int | None, minutes: float, clock, snap, say, sleep) -> None:
    """Return once the GPU had room and was hardly used for this many minutes in a row."""
    limits = dataclasses.replace(cfg.machine, gpu_util_max=None)  # judged by its average below
    say(text.IDLE_WAITING.format(minutes=minutes, util=cfg.machine.gpu_util_max))
    quiet: list[tuple[float, int]] = []
    since = clock()
    while True:
        now, state = clock(), snap(cfg.machine.watch_apps)
        if engine.already_running() or probe.off_conditions(state, limits, budget):
            quiet, since = [], now
        else:
            quiet = [(t, u) for t, u in quiet if t > now - minutes * 60] + [(now, state.get("gpu_util") or 0)]
            if now - since >= minutes * 60 and mean(u for _, u in quiet) <= cfg.machine.gpu_util_max:
                say(text.IDLE_NOW)
                return
        sleep(IDLE_POLL_S)


# ---------- one night of a series ----------
def _begin(cfg: Config, home: Path, engine: Engine, budget: int | None, say) -> tuple[Path, Config, Start, dict]:
    """The folder and the baseline of the night to run now: a new one, or the one that was cut off."""
    def with_start(start: Start) -> Config:
        rivals = [c for c in cfg.competitors if c.overrides or c.settings != start.baseline]
        return dataclasses.replace(cfg, baseline=start.baseline, competitors=rivals)

    out, again = carry.folder(home)
    if again:
        start = carry.load(out)
        if start and start.origin == cfg.baseline:
            c = with_start(start)
            setup = setup_fingerprint(c, engine.info())
            seen = out / SETUP_FILE
            if not seen.exists() or json.loads(seen.read_text(encoding="utf-8")) == setup:
                say(text.NIGHT_RESUMED.format(name=out.name))
                return out, c, start, setup
        say(text.NIGHT_LEFT.format(name=out.name))
        write_meta(out, cfg, carry.LEFT)
        out, _ = carry.folder(home)
    start = carry.next_start(home, setup_fingerprint(cfg, engine.info()), cfg.baseline, budget)
    carry.save(out, start)
    say(text.NIGHT_FROM.format(name=out.name, source=start.taken_from) if start.taken_from
        else text.NIGHT_FIRST.format(name=out.name))
    c = with_start(start)
    return out, c, start, setup_fingerprint(c, engine.info())


def _told_to_quit(out: Path) -> bool:
    waits = Ledger(out / WAITS_FILE).records()
    return bool(waits) and waits[-1].get("answer") == "quit"


def night(cfg: Config, home: Path, engine: Engine, make_head=default_head, idle_min: float | None = None,
          clock: Callable[[], float] = time.monotonic, snap=probe.snapshot, say: Callable[[str], None] = print,
          sleep=time.sleep) -> tuple[Path, dict]:
    """Run the next night of the series, or go on with the one that was cut off. Returns its folder and summary."""
    home = Path(home)
    if idle_min is not None:
        m = cfg.machine
        # somebody who comes back to the PC is not asked anything: the trials simply pause
        cfg = dataclasses.replace(cfg, machine=dataclasses.replace(m, when_short="wait",
                                                                   gpu_util_max=m.gpu_util_max or IDLE_UTIL_MAX))
    budget = default_budget(snap(cfg.machine.watch_apps), cfg.machine)
    out, night_cfg, start, setup = _begin(cfg, home, engine, budget, say)
    past = carry.earlier(home, setup, start.origin, budget, before=out)
    old_notes = next((t for n in reversed(past) if (t := carry.notes(home / n.name))), "")
    head = make_head(night_cfg, out, past, old_notes)
    while True:
        if idle_min is not None:
            wait_idle(night_cfg, engine, budget, idle_min, clock, snap, say, sleep)
        try:
            summary = run(night_cfg, out, head, engine, clock=clock, snap=snap, say=say, sleep=sleep, standard=start.standard)
        except KeyboardInterrupt:
            write_meta(out, night_cfg, "interrupted")
            raise
        waiting = summary["exit_code"] == EXIT_ENGINE_RUNNING or summary["verdict"] == "no_room"
        if idle_min is None or not waiting or _told_to_quit(out):
            break
    if summary["exit_code"] in (EXIT_ENGINE_RUNNING, EXIT_SETUP_CHANGED):
        return out, summary  # nothing was measured
    if summary["verdict"] not in STOP_VERDICTS:
        used = summary["best"]["gpu_budget_mib"] if summary["best"] else budget
        done = carry.earlier(home, setup, start.origin, used)
        tonight = next((n for n in done if n.name == out.name), None)
        fresh = tonight and head.write_notes(dataclasses.replace(tonight, verdict=summary["verdict"]), build_space(night_cfg.space, night_cfg.floors))
        if fresh:  # otherwise the next night finds the older ones
            (out / carry.NOTES_FILE).write_text(fresh, encoding="utf-8")
    finish(out, night_cfg, engine, summary, say)
    say(str(write_overview(home)))
    return out, summary


# ---------- the overview ----------
def write_overview(home: Path) -> Path:
    """One line per night: where it began, its best candidate, and what the final check said."""
    lines = [text.NIGHTS_TITLE, "", text.NIGHTS_COLUMNS]
    for out in carry.nights(home):
        start, records = carry.load(out), Ledger(out / "results.jsonl").records()
        if not start or not records:
            continue
        summary, checked, _, _ = run_result(out, records)
        best = summary["best"]
        changed = lambda s, base: ", ".join(f"{k}={json.dumps(v, ensure_ascii=False)}" for k, v in s.items()  # noqa: E731
                                            if base.get(k) != v) or text.NIGHTS_SAME
        lines.append(f"| {out.name} | {changed(start.baseline, start.origin)} | "
                     f"{changed(best['settings'], start.baseline) if best else '-'} | "
                     f"{'-' if checked is None else text.PERCENT.format(percent=checked)} | "
                     f"{text.NIGHTS_VERDICT.get(summary['verdict'], summary['verdict'])} |")
    path = Path(home) / OVERVIEW_FILE
    path.write_text("\n".join([*lines, "", text.NIGHTS_NOTE, ""]), encoding="utf-8")
    return path
