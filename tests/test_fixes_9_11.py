"""Tests for the checkpoint review of tasks 9-11."""
import dataclasses
import json
import subprocess
import sys
from pathlib import Path

import pytest

import yonabe_tune.engines.strata as strata_mod
from yonabe_tune.config import load_config
from yonabe_tune.confirm import judge_rows
from yonabe_tune.engines.strata import StrataEngine
from yonabe_tune.heads import RandomHead
from yonabe_tune.ledger import Ledger
from yonabe_tune.report import summary_from_records
from yonabe_tune.runner import EXIT_SETUP_CHANGED, avg_trial_s, reusable_confirm
from yonabe_tune.space import build_space, key

from conftest import NO_SUCH_PROCESS, fake_strata_cmd, free_port
from test_runner import go, write_cfg

ROOT = Path(__file__).resolve().parents[1]


def row(name, phase, status="ok", tps=50.0, correct=4, speed=20, **kw):
    s = {"speed": speed}
    return {"name": name, "phase": phase, "status": status, "tps": tps, "correct": correct, "total": 4,
            "settings": s, "overrides": {}, "key": key(s), **kw}


# 1. the first search trial is not starved by the timeout-based estimate
def test_avg_uses_baseline_and_competitors_before_any_search():
    recs = [row("baseline-1", "baseline", elapsed_s=100), row("baseline-2", "baseline", elapsed_s=120),
            row("c", "competitor", status="start_failed", elapsed_s=5)]
    assert avg_trial_s(recs) == 110
    recs.append(row("search-1", "search", elapsed_s=300))
    assert avg_trial_s(recs) == 300


# 2. a confirm run that never answered is not a quality failure
def test_unanswered_confirm_is_inconclusive():
    rows = [row("confirm-1-base", "confirm"), row("confirm-2-cand", "confirm", status="off_conditions",
            tps=None, correct=None), row("confirm-3-cand", "confirm", tps=60), row("confirm-4-base", "confirm")]
    assert judge_rows(rows) == "inconclusive"
    rows[1] = row("confirm-2-cand", "confirm", tps=61, correct=2)
    assert judge_rows(rows) == "quality_failed"


# 3. settings skipped because the PC was busy are not "tried"
def test_off_conditions_is_not_tried(tmp_path):
    led = Ledger(tmp_path / "r.jsonl")
    led.append(row("search-1", "search", status="off_conditions", speed=50))
    led.append(row("search-2", "search", status="failed", speed=30))
    assert led.done_keys() == {key({"speed": 30})}
    space = build_space({"speed": {"kind": "int", "low": 30, "high": 50, "step": 20}}, {})
    assert RandomHead(1).propose(led.records(), space, {}).settings == {"speed": 50}


def test_only_ok_confirm_rows_are_reused():
    k = key({"speed": 40})
    recs = [row("confirm-1-base", "confirm", confirm_for=k),
            row("confirm-2-cand", "confirm", status="off_conditions", confirm_for=k),
            row("confirm-3-cand", "confirm", confirm_for="other")]
    assert set(reusable_confirm(recs, k)) == {"confirm-1-base"}


# 4. a best that is slower than the baseline is not confirmed
def test_slower_best_is_baseline_best():
    recs = [row("baseline-1", "baseline", tps=50), row("baseline-2", "baseline", tps=52),
            row("search-1", "search", tps=45, speed=40)]
    assert summary_from_records(recs)["verdict"] == "baseline_best"


# 5. a resume with a different setup is refused
def test_resume_refuses_changed_setup(tmp_path):
    out = tmp_path / "run"
    go(write_cfg(tmp_path, max_trials=1), out)
    before = Ledger(out / "results.jsonl").records()
    res = go(write_cfg(tmp_path, max_trials=1, baseline_speed=100), out)
    assert res["exit_code"] == EXIT_SETUP_CHANGED
    assert Ledger(out / "results.jsonl").records() == before


# 6. Ctrl+C during Strata's stop does not lose track of the running Strata
def _strata(tmp_path):
    cmd, marker = fake_strata_cmd(tmp_path)
    cfg = load_config(ROOT / "configs" / "example-strata.toml")
    opts = {**cfg.engine.options, "strata_cmd": str(cmd), "process_names": NO_SUCH_PROCESS}
    return StrataEngine(dataclasses.replace(cfg.engine, port=free_port(), options=opts)), marker


def test_interrupted_stop_can_be_retried(tmp_path, monkeypatch):
    eng, marker = _strata(tmp_path)
    eng.start({"mtp": True, "context": "64k", "ja_head": False}, {}, tmp_path / "l.log")
    real_run = subprocess.run
    calls = {"n": 0}

    def flaky(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise KeyboardInterrupt
        return real_run(*a, **k)

    monkeypatch.setattr(strata_mod.subprocess, "run", flaky)
    with pytest.raises(KeyboardInterrupt):
        eng.stop()
    assert eng.stop() is True
    assert sum("--stop" in c for c in marker.read_text(encoding="utf-8").splitlines()) == 1


@pytest.mark.skipif(sys.platform != "win32", reason="Windows process groups")
def test_launcher_gets_its_own_process_group(tmp_path, monkeypatch):
    eng, _ = _strata(tmp_path)
    seen = {}
    real_popen = subprocess.Popen

    def spy(*a, **k):
        seen.update(k)
        return real_popen(*a, **k)

    monkeypatch.setattr(strata_mod.subprocess, "Popen", spy)
    eng.start({"mtp": True, "context": "64k", "ja_head": False}, {}, tmp_path / "l.log")
    eng.stop()
    assert seen.get("creationflags", 0) & subprocess.CREATE_NEW_PROCESS_GROUP
    assert seen.get("stdin") == subprocess.DEVNULL
