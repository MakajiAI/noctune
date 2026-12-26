"""The overnight run: baseline, competitors, search, and the final base/cand/cand/base check.

The runner enforces every rule itself; the head only proposes. Each trial starts the
engine, answers the questions, and stops the engine in a finally block, so a crash,
a failed start or Ctrl+C never leaves an engine this tool started running.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import time
from pathlib import Path
from typing import Callable

from . import client, notify, probe, text
from .config import Config, ConfigError
from .confirm import (ABBA_ORDER, baseline_runs, candidate_id, candidate_runs, judge_rows, pick_best, quality_floor,
                      verdict_without_confirm)
from .engines.base import Engine, EngineBusy, EngineRefused
from .heads import head_name
from .heads.base import Head
from .ledger import NOT_TRIED, Ledger, closed_keys, of_budget
from .pace import BASE_PHASES, CHECK_EVERY, candidates_since_check, shifts, unsure
from .quality import load_questions, summarize
from .report import WAITS_FILE
from .room import Question, crowded_out, default_budget, smaller_budget
from .rules import check_proposal, search_may_continue
from .space import build_space, key

ROOM_POLL_S = 5
UTIL_LOOKS = 3
STARTS = 3  # tries to start the engine without another program in the way
CROWDED_PAUSE_S = 30
MORE_ROOM_MIB = 1024  # this much more than what was offered is worth asking again
NOTIFY_AFTER_S = 60  # a short spike is not worth a notification
IDLE_TIMEOUT_CAP_S = 300  # one silent read longer than this counts as a hung answer

EXIT_OK = 0
EXIT_STOPPED = 1          # baseline failed or the engine would not stop
EXIT_ENGINE_RUNNING = 2   # an engine was already running; nothing was started
EXIT_SETUP_CHANGED = 3    # the out dir holds results of a different setup; nothing was started

SETUP_FILE = "setup.json"
TIMED_STATUSES = ("ok", "failed", "aborted")

_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001


def _keep_awake(on: bool) -> None:
    """Stop Windows from sleeping during the run (no-op elsewhere)."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        flags = _ES_CONTINUOUS | (_ES_SYSTEM_REQUIRED if on else 0)
        ctypes.windll.kernel32.SetThreadExecutionState(flags)
    except (AttributeError, OSError):
        pass


def avg_trial_s(records: list[dict]) -> float | None:
    """Average length of a measured trial, for the budget check.

    Search trials are the best guide; before the first one, the baseline and
    competitor trials (same engine, same questions) are used instead of the
    worst-case trial timeout, which would leave no time for the search at all.
    """
    for phases in (("search",), ("baseline", "competitor")):
        timed = [r["elapsed_s"] for r in records
                 if r.get("phase") in phases and r.get("status") in TIMED_STATUSES and "elapsed_s" in r]
        if timed:
            return sum(timed) / len(timed)
    return None


def reusable_confirm(records: list[dict], cand_id: str) -> dict[str, dict]:
    """Confirmation runs for this candidate that can be reused on resume (measured ones only)."""
    return {r["name"]: r for r in records if r.get("phase") == "confirm"
            and r.get("confirm_for") == cand_id and r.get("status") == "ok"}


def setup_fingerprint(cfg: Config, engine_info: dict) -> dict:
    """What must not change between a run and its resume (the budget may change)."""
    questions = Path(cfg.quality.questions).read_bytes()
    setup = {"engine": {"kind": cfg.engine.kind, "options": cfg.engine.options},
             "space": cfg.space, "floors": cfg.floors, "baseline": cfg.baseline,
             "competitors": [[c.name, c.settings, c.overrides] for c in cfg.competitors],
             "seed": cfg.seed, "questions_sha256": hashlib.sha256(questions).hexdigest(),
             # the port only says where the engine listens; it does not change results
             "engine_info": {k: v for k, v in engine_info.items() if k != "port"}}
    if cfg.machine.gpu_budget_mib is not None:  # left out when unset: older output folders do not have it
        setup["gpu_budget_mib"] = cfg.machine.gpu_budget_mib
    if cfg.head.kind != "random":  # left out for "random": older output folders do not have it
        setup["head"] = {"kind": cfg.head.kind, "argv": cfg.head.argv}
    return json.loads(json.dumps(setup, sort_keys=True, default=str))


def _safe_key(settings) -> str | None:
    try:
        return key(settings)
    except (TypeError, ValueError):
        return None


def _log_name(n: int, name: str) -> str:
    """A file name Windows accepts, whatever the competitor is called."""
    return f"{n:03d}-{re.sub(r'[^A-Za-z0-9_.-]+', '_', name)}.log"


def _q(r) -> dict:
    return {"item_id": r.item_id, "label": r.label, "verdict": r.verdict, "ok": r.ok,
            "tokens": r.tokens, "gen_s": r.gen_s, "total_s": r.total_s, "error": r.error,
            "prompt_tokens": r.prompt_tokens, "prompt_s": r.prompt_s}


class _BudgetChanged(Exception):
    """The night goes on with another GPU memory budget: start over from its baseline."""


class _NoRoom(Exception):
    """The PC did not become free in time, or the owner said to stop."""


def _gb(mib: int | None) -> str:
    return "-" if mib is None else f"{mib / 1024:.1f}"


class _Run:
    def __init__(self, cfg: Config, out_dir: Path, head: Head, engine: Engine, clock, snap, say, sleep,
                 standard: float | None = None):
        self.cfg, self.head, self.engine = cfg, head, engine
        self.clock, self.snap, self.say, self.sleep = clock, snap, say, sleep
        self.out_dir, self.standard = Path(out_dir), standard
        self.ledger = Ledger(self.out_dir / "results.jsonl")
        self.space = build_space(cfg.space, cfg.floors)
        self.items = load_questions(cfg.quality.questions)
        self.t0 = clock()
        self.engine_stuck = False
        self.knows_pace = False  # the baseline was measured since this process began
        self.question = Question(self.out_dir)
        self.waits = Ledger(self.out_dir / WAITS_FILE)
        self.deadline = self.t0 + cfg.budget.max_hours * 3600
        self.question.close()  # left behind by a run that was cut off
        done = self.ledger.records()
        # a resume goes on with the budget it stopped with
        self.budget = done[-1].get("gpu_budget_mib") if done else default_budget(snap(cfg.machine.watch_apps), cfg.machine)

    def rows(self) -> list[dict]:
        """Everything measured with the budget in use; trials of another budget are another night."""
        return of_budget(self.ledger.records(), self.budget)

    # ---------- room on the PC ----------
    def _wait_room(self, go: Callable[[], None] | None = None) -> tuple[dict, float]:
        """Wait until the PC has room (and `go`, which starts the engine, was not refused because another one runs).

        Meanwhile the owner is told and may answer. Returns the PC's state and the time at which there was room.
        """
        m = self.cfg.machine
        since: float | None = None
        offered: tuple[str, ...] = ()
        shown: int | None = None  # the smaller budget the owner was offered
        told = False
        reasons: list[str] = []
        try:
            while True:
                state, now = self._look(), self.clock()
                others = probe.off_conditions(state, m, self.budget)
                busy = [text.ENGINE_ALREADY_RUNNING] if self.engine.already_running() else []
                if not busy and not others:
                    try:
                        if go is not None:
                            go()
                        if since is not None:
                            self._record_wait(since, now, reasons, "room")
                            self.say(text.ROOM_BACK.format(minutes=(now - since) / 60))
                        return state, now
                    except EngineBusy as e:  # says nothing about the settings: not a trial
                        busy = [str(e)]
                reasons = busy + others
                since = now if since is None else since
                # less GPU memory is the one thing a smaller budget helps against
                short_only = not busy and len(others) == 1 and probe.short_of_gpu(state, self.budget)
                smaller = smaller_budget(state) if short_only else None
                message = self._room_message(state, reasons, smaller)
                offer = ("wait", "continue", "quit") if smaller else ("wait", "quit")
                answer = self.question.poll()  # before a new question, which would throw it away
                if answer == "continue" and smaller and shown:
                    smaller = min(smaller, shown)  # what was agreed to, if it still fits
                elif offer != offered or (smaller and not 0 <= smaller - shown < MORE_ROOM_MIB):
                    offered, shown = offer, smaller
                    self.question.ask(message, offer)
                    self.say(f"{message}\n{text.ASK_HOW.format(out=self.out_dir)}")
                undecided = m.when_short == "ask" or (m.when_short == "continue" and not smaller)
                if undecided and not told and now - since >= NOTIFY_AFTER_S:
                    told = True
                    notify.toast(text.ASK_TITLE, message)
                waited_enough = now - since >= m.wait_for_quiet_min * 60
                if m.when_short == "continue" and (waited_enough or not self.rows()):
                    answer = answer or "continue"  # decided beforehand
                if answer == "continue" and smaller:
                    self._record_wait(since, now, reasons, "continue")
                    self.budget = smaller
                    raise _BudgetChanged
                if answer == "wait":
                    self.say(text.WAIT_CHOSEN)
                if answer == "quit" or (now >= self.deadline and waited_enough):
                    self._record_wait(since, now, reasons, answer or "time is up")
                    raise _NoRoom
                self.sleep(ROOM_POLL_S)
        finally:
            self.question.close()

    def _look(self) -> dict:
        """The PC's state. A short spike of the GPU load (our own engine may just have stopped) is looked at again."""
        m = self.cfg.machine
        state = self.snap(m.watch_apps)
        for _ in range(UTIL_LOOKS):
            if not probe.used_by_others(state, m):
                break
            self.sleep(ROOM_POLL_S)
            state = self.snap(m.watch_apps)
        return state

    def _room_message(self, state: dict, reasons: list[str], smaller: int | None) -> str:
        util = state.get("gpu_util")
        lines = [*reasons, text.ROOM_STATE.format(
            free=_gb(state.get("gpu_free_mib")), used=_gb(state.get("gpu_used_mib")),
            util="-" if util is None else util, budget=_gb(self.budget)), text.OPTION_WAIT]
        if smaller:
            lines.append(text.OPTION_CONTINUE.format(budget=smaller / 1024))
        return "\n".join([*lines, text.OPTION_QUIT])

    def _record_wait(self, since: float, now: float, reasons: list[str], answer: str) -> None:
        self.waits.append({"minutes": round((now - since) / 60, 1), "reasons": reasons, "answer": answer,
                           "budget_mib": self.budget})

    # ---------- one trial ----------
    def run_trial(self, phase: str, name: str, settings: dict, overrides: dict | None = None,
                  reason: str = "", extra: dict | None = None) -> dict:
        overrides = dict(overrides or {})
        n = len(self.ledger.records()) + 1
        self.say(text.TRIAL_START.format(n=n, phase=phase, name=name, settings=settings))
        rec = {"trial": n, "phase": phase, "name": name, "settings": settings, "overrides": overrides,
               "key": _safe_key(settings), "reason": reason, **(extra or {})}
        log_path = self.out_dir / "logs" / _log_name(n, name)
        budget = self.cfg.budget
        deadline_s = budget.trial_timeout_min * 60
        watchdog = None
        results = None
        self.engine.gpu_budget_mib = self.budget
        started = self.clock()
        crowded: list[int] = []  # model parts on the GPU at the starts another program got in the way of
        try:
            while True:
                try:
                    rec["state"], started = self._wait_room(lambda: self.engine.start(settings, overrides, log_path))
                except (OSError, ConfigError, EngineRefused) as e:
                    rec.update(status="start_failed", error=str(e))
                    return self._save(rec, started)
                # Loading is when RAM runs out, so the watchdog starts before it.
                watchdog = probe.Watchdog(self.engine.stop, self.cfg.machine, deadline_s, snap=self.snap)
                watchdog.start(count_time=False)
                model = self.engine.wait_ready(budget.ready_timeout_min * 60)
                if model is None:
                    watchdog.stop()
                    if watchdog.tripped:
                        rec.update(status="aborted", error=watchdog.tripped)
                    else:
                        rec.update(status="start_failed", error="engine did not become ready in time")
                    return self._save(rec, started)
                parts = self.engine.placed()
                if not crowded_out(parts, crowded):
                    break
                watchdog.stop()
                crowded.append(parts[1])
                rec["crowded_starts"] = crowded
                why = text.CROWDED_OUT.format(planned=parts[0], placed=parts[1])
                stopped = self.engine.stop()  # a stop that failed is noted below
                if not stopped or len(crowded) == STARTS:
                    rec.update(status="off_conditions", error=why)
                    return self._save(rec, started)
                self.say(text.CROWDED_AGAIN.format(why=why))
                self.sleep(CROWDED_PAUSE_S)
            wrong = self.engine.not_applied(settings, overrides)
            if wrong:  # a speed measured now would be written down under settings that did not run
                watchdog.stop()
                rec.update(status="start_failed", error=text.NOT_APPLIED.format(wrong=text.REASON_SEP.join(wrong)))
                return self._save(rec, started)
            rec["settings_checked"] = wrong is not None
            watchdog.count_time()
            before, after = (x.get("gpu_free_mib") for x in (rec["state"], self.snap(self.cfg.machine.watch_apps)))
            rec["gpu_taken_mib"] = None if before is None or after is None else before - after
            results = client.run_quality(self.engine.base_url, model, self.items,
                                         min(deadline_s, IDLE_TIMEOUT_CAP_S),
                                         self.engine.request_extra() or None, deadline_s)
            rec["engine_info"] = self.engine.run_info()
        finally:
            if watchdog is not None:
                watchdog.stop()
            if not self.engine.stop():
                self.engine_stuck = True

        rec.update(summarize(results))
        rec["questions"] = [_q(r) for r in results]
        if watchdog.tripped:
            rec.update(status="aborted", error=watchdog.tripped)
        elif rec["errors"]:
            rec.update(status="failed")
        else:
            rec.update(status="ok")
        return self._save(rec, started)

    def _save(self, rec: dict, started: float) -> dict:
        rec["gpu_budget_mib"] = self.budget
        rec["elapsed_s"] = round(self.clock() - started, 3)
        self.knows_pace = self.knows_pace or rec["phase"] in BASE_PHASES
        self.ledger.append(rec)
        tps = rec.get("tps")
        if rec.get("error"):
            self.say(text.TRIAL_ERROR.format(error=rec["error"]))
        self.say(text.TRIAL_DONE.format(status=rec["status"], correct=rec.get("correct", "-"),
                                        total=rec.get("total", "-"),
                                        tps="-" if tps is None else f"{tps:.1f}"))
        return rec

    # ---------- the phases ----------
    def _named(self, phase: str) -> dict[str, dict]:
        return {r["name"]: r for r in self.rows() if r.get("phase") == phase}

    def baseline(self) -> list[dict]:
        # a baseline that was not measured (busy PC, failed start) is measured again on resume
        done = {name: r for name, r in self._named("baseline").items() if r.get("status") == "ok"}
        rows = []
        for name in ("baseline-1", "baseline-2"):
            rows.append(done.get(name) or self.run_trial("baseline", name, self.cfg.baseline))
            if self.engine_stuck:
                break
        return rows

    def competitors(self) -> None:
        # not measured (busy PC, failed start): tried again on resume
        done = {name for name, r in self._named("competitor").items() if r.get("status") in TIMED_STATUSES}
        for c in self.cfg.competitors:
            if c.name not in done and not self.engine_stuck:
                self.run_trial("competitor", c.name, c.settings, c.overrides)

    def _search_rows(self) -> list[dict]:
        return [r for r in self.rows() if r.get("phase") == "search"]

    def trials_used(self) -> int:
        """Search trials that count. Not those the PC spoiled: its pace changed, or the engine never started undisturbed."""
        rows = self.rows()
        return sum(r.get("phase") == "search" and not lost and r.get("status") not in NOT_TRIED
                   for r, lost in zip(rows, unsure(rows)))

    def check(self) -> None:
        """Measure the baseline again, to see whether the PC still has the same pace."""
        before = self.rows()
        self.run_trial("check", f"check-{len(self._named('check')) + 1}", self.cfg.baseline)
        after = self.rows()
        if len(shifts(after)) > len(shifts(before)):
            old, new = shifts(after)[-1]
            self.say(text.PACE_MOVED.format(before=old["tps"], after=new["tps"], n=sum(unsure(after)) - sum(unsure(before))))

    def _may_search(self) -> bool:
        if sum(r.get("status") in NOT_TRIED for r in self._search_rows()) >= self.cfg.budget.max_trials:
            return False  # the PC is too busy tonight: do not go on asking and starting for hours
        return search_may_continue(self.trials_used(), self.clock() - self.t0, avg_trial_s(self.rows()),
                                   self.cfg.budget)

    def search(self) -> None:
        """Try settings until the budget is used up, with a run of the baseline in between and at the end."""
        while not self.engine_stuck:
            waiting = candidates_since_check(self.rows())
            if waiting >= CHECK_EVERY or (not self.knows_pace and self._may_search()):
                self.check()
            elif not self._search_once():
                if not waiting or self.engine_stuck:
                    break
                self.check()  # it may show that trials must be repeated
        self.say(text.SEARCH_DONE.format(trials=len(self._search_rows())))

    def _search_once(self) -> bool:
        """One more trial (or rejected proposal). False when there is nothing left to try or no budget."""
        if not self._may_search():
            return False
        self._wait_room()  # no question to the AI whose answer could not be tried
        if not self._may_search():
            return False
        remaining = {"trials": self.cfg.budget.max_trials - self.trials_used(),
                     "seconds": self.cfg.budget.max_hours * 3600 - (self.clock() - self.t0)}
        with_ai = self.cfg.head.kind != "random"
        if with_ai:
            self.say(text.HEAD_ASKING)
        asked = self.clock()
        proposal = self.head.propose(self.rows(), self.space, remaining)
        if proposal is None:
            return False
        who = {}
        if with_ai:
            who = {"head": {"name": head_name(self.cfg.head.argv), "source": proposal.source, "note": proposal.note,
                            "seconds": round(self.clock() - asked, 3), "tools_off": self.cfg.head.tools_off}}
            if proposal.note:
                self.say(text.HEAD_FELL_BACK.format(note=proposal.note))
        errors = check_proposal(proposal.settings, self.space, self.cfg.floors, closed_keys(self.rows()))
        name = f"search-{len(self._search_rows()) + 1}"
        if errors:
            self.say(text.PROPOSAL_REJECTED.format(errors="; ".join(errors)))
            rec = {"trial": len(self.ledger.records()) + 1, "phase": "search", "name": name,
                   "settings": proposal.settings, "overrides": {}, "key": _safe_key(proposal.settings),
                   "reason": proposal.reason, "status": "rejected", "errors_text": errors, **who}
            self._save(rec, self.clock())
        else:
            self.run_trial("search", name, proposal.settings, reason=proposal.reason, extra=who)
        return True

    def confirm(self, best: dict) -> str:
        self.say(text.CONFIRM_START)
        cand_id = candidate_id(best)
        done = reusable_confirm(self.rows(), cand_id)
        rows = []
        for i, role in enumerate(ABBA_ORDER, 1):
            name = f"confirm-{i}-{role}"
            if name in done:
                rows.append(done[name])
                continue
            if self.engine_stuck:
                return "inconclusive"
            settings, overrides = ((self.cfg.baseline, {}) if role == "base"
                                   else (best["settings"], best.get("overrides", {})))
            rows.append(self.run_trial("confirm", name, settings, overrides,
                                       extra={"role": role, "confirm_for": cand_id}))
        return judge_rows(rows, baseline_runs(self.rows()), candidate_runs(self.rows(), best), self.standard)


def run(cfg: Config, out_dir: Path, head: Head, engine: Engine, clock: Callable[[], float] = time.monotonic,
        snap=probe.snapshot, say: Callable[[str], None] = print, sleep=time.sleep,
        standard: float | None = None) -> dict:
    """Run (or resume) one overnight tuning run. Returns a summary for the report.

    standard: right answers per run with the first baseline of a series of nights (see confirm.judge_rows).
    """
    summary = {"exit_code": EXIT_OK, "verdict": None, "best": None, "floor": None, "trials": 0,
               "out_dir": str(out_dir)}
    load_questions(cfg.quality.questions)  # a wrong path must not leave an output folder behind
    if engine.already_running():
        say(text.ENGINE_ALREADY_RUNNING)
        summary.update(exit_code=EXIT_ENGINE_RUNNING, verdict="engine_already_running")
        return summary

    setup = setup_fingerprint(cfg, engine.info())
    setup_path = Path(out_dir) / SETUP_FILE
    if setup_path.exists() and Ledger(Path(out_dir) / "results.jsonl").records():
        if json.loads(setup_path.read_text(encoding="utf-8")) != setup:
            say(text.SETUP_CHANGED.format(out=out_dir))
            summary.update(exit_code=EXIT_SETUP_CHANGED, verdict="setup_changed")
            return summary
    else:
        setup_path.parent.mkdir(parents=True, exist_ok=True)
        setup_path.write_text(json.dumps(setup, ensure_ascii=False, indent=1), encoding="utf-8")

    if cfg.head.kind != "random" and not cfg.head.tools_off:
        say(text.HEAD_OPEN)
    r = _Run(cfg, out_dir, head, engine, clock, snap, say, sleep, standard)
    _keep_awake(True)
    try:
        while True:
            if r.budget is not None:
                say(text.BUDGET_SET.format(budget=r.budget / 1024))
            try:
                summary.update(_night(r))
                return summary
            except _BudgetChanged:
                say(text.BUDGET_SMALLER.format(budget=r.budget / 1024))
    except _NoRoom:
        say(text.NO_ROOM)
        summary.update(exit_code=EXIT_STOPPED, verdict="no_room")
        return summary
    except KeyboardInterrupt:
        engine.stop()
        raise
    finally:
        summary["trials"] = len(r._search_rows())
        _keep_awake(False)


def _night(r: _Run) -> dict:
    """Baseline, competitors, search and final check with one GPU memory budget."""
    stuck = {"exit_code": EXIT_STOPPED, "verdict": "engine_stuck"}
    r.knows_pace = False  # not with this budget
    base = r.baseline()
    if r.engine_stuck:
        r.say(text.ENGINE_STUCK)
        return stuck
    if not all(b.get("status") == "ok" for b in base):
        r.say(text.BASELINE_FAILED)
        return {"exit_code": EXIT_STOPPED, "verdict": "baseline_failed"}
    floor = quality_floor([b["correct"] for b in base], r.standard)
    r.competitors()
    r.search()
    if r.engine_stuck:
        r.say(text.ENGINE_STUCK)
        return {**stuck, "floor": floor}
    rows = r.rows()
    best = pick_best(rows, floor)
    found = {"floor": floor, "best": best}
    verdict = verdict_without_confirm(best, rows) or r.confirm(best)
    if r.engine_stuck:
        r.say(text.ENGINE_STUCK)
        return {**found, **stuck}
    return {**found, "verdict": verdict}
