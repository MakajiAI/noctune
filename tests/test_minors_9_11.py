"""Minor points of the tasks 9-11 review, on a simulated engine and clock (no waiting)."""
import ast
import dataclasses
import json
from pathlib import Path

import pytest

from yonabe_tune import cli, client, text
from yonabe_tune.config import load_config
from yonabe_tune.confirm import candidate_id
from yonabe_tune.engines.strata import StrataEngine
from yonabe_tune.heads import RandomHead
from yonabe_tune.ledger import Ledger
from yonabe_tune.quality import QuestionResult
from yonabe_tune.report import STOP_VERDICTS, summary_from_records
from yonabe_tune.runner import run

from test_runner import FINE, write_cfg

ROOT = Path(__file__).resolve().parents[1]


class Sim:
    """An engine, a clock and an answerer in one. answer(call, settings) -> (tps, correct, error)."""
    base_url = "http://127.0.0.1:1"

    def __init__(self, monkeypatch, answer=None, trial_s=1.0, stuck_at=None, interrupt_at=None):
        self.answer = answer or (lambda call, s: (float(s["speed"]), 4, None))
        self.trial_s, self.stuck_at, self.interrupt_at = trial_s, stuck_at, interrupt_at
        self.now, self.calls, self.stuck, self.logs = 0.0, 0, False, []
        monkeypatch.setattr(client, "run_quality", self.run_quality)

    def already_running(self): return False
    def wait_ready(self, timeout_s): return "sim"
    def not_applied(self, settings, overrides): return []
    def placed(self): return None
    def info(self): return {}
    def run_info(self): return {}
    def request_extra(self): return {}
    def stop(self): return not self.stuck
    def best_command(self, settings, overrides=None): return json.dumps(settings)

    def start(self, settings, overrides, log_path):
        self.settings = settings
        self.logs.append(log_path)

    def run_quality(self, base_url, model, items, *a, **k):
        call, self.calls = self.calls, self.calls + 1
        self.now += self.trial_s
        if call == self.interrupt_at:
            raise KeyboardInterrupt
        self.stuck = call == self.stuck_at
        tps, correct, error = self.answer(call, self.settings)
        return [QuestionResult(item_id=it["item_id"], label=it["label"],
                               verdict=it["label"] if i < correct else not it["label"], ok=i < correct,
                               tokens=20, gen_s=20 / tps, total_s=20 / tps, error=error)
                for i, it in enumerate(items)]

    def go(self, cfg, out, snap=lambda apps: dict(FINE)):
        def sleep(s):
            self.now += s
        return run(cfg, out, RandomHead(cfg.seed), self, clock=lambda: self.now, snap=snap,
                   say=lambda s: None, sleep=sleep)


def table(out):
    return Ledger(out / "results.jsonl")


# the runner and the report must reach the same verdict
def cand(tps=None, correct=4, error=None, calls=None):
    """Baseline runs at its speed; the candidate is changed on the given calls (None = all)."""
    def answer(call, s):
        if s["speed"] == 50 or (calls is not None and call not in calls):
            return float(s["speed"]), 4, None
        return tps or float(s["speed"]), correct, error
    return answer


CONFIRM = (4, 5, 6, 7)  # calls 0-1 baseline, 2 search, 3 baseline again, 4-7 confirmation


@pytest.mark.parametrize("verdict, kw", [
    ("faster", {}),
    ("slower", {"answer": cand(tps=10, calls=CONFIRM)}),
    ("no_difference", {"answer": cand(tps=50, calls=CONFIRM)}),
    ("quality_failed", {"answer": cand(correct=2, calls=CONFIRM)}),
    ("inconclusive", {"answer": cand(error="boom", calls=CONFIRM)}),
    ("baseline_best", {"answer": cand(tps=10)}),
    ("no_candidate", {"answer": cand(correct=2)}),
    ("baseline_failed", {"answer": lambda call, s: (50.0, 4, "boom")}),
    ("engine_stuck", {"stuck_at": 0}),
    ("engine_stuck", {"stuck_at": 2}),
    ("engine_stuck", {"stuck_at": 4}),
])
def test_report_agrees_with_runner(tmp_path, monkeypatch, verdict, kw):
    out = Sim(monkeypatch, **kw).go(write_cfg(tmp_path, max_trials=1), tmp_path / "run")
    assert out["verdict"] == verdict
    stopped = verdict if verdict in STOP_VERDICTS else None
    assert summary_from_records(table(tmp_path / "run").records(), stopped)["verdict"] == verdict


def test_confirm_rows_are_separate_per_overrides():
    a = {"settings": {"speed": 1}, "key": '{"speed": 1}', "overrides": {"--tune": "quick"}}
    b = {**a, "overrides": {"--tune": "thorough"}}
    assert len({candidate_id(a), candidate_id(b), candidate_id({**a, "overrides": {}})}) == 3


def test_failed_baseline_is_measured_again_on_resume(tmp_path, monkeypatch):
    cfg, out = write_cfg(tmp_path, max_trials=1), tmp_path / "run"
    assert Sim(monkeypatch, answer=lambda c, s: (50.0, 4, "boom")).go(cfg, out)["verdict"] == "baseline_failed"
    assert Sim(monkeypatch).go(cfg, out)["verdict"] == "faster"
    assert "--out" in text.BASELINE_FAILED


def test_log_name_is_safe_for_windows(tmp_path, monkeypatch):
    comp = '[[competitors]]\nname = "tune: quick/1"\noverrides = { x = "1" }\n'
    sim = Sim(monkeypatch)
    sim.go(write_cfg(tmp_path, competitors=comp, max_trials=1), tmp_path / "run")
    log = next(p for p in sim.logs if "quick" in p.name)
    assert log.parent == tmp_path / "run" / "logs"
    assert not set(log.name) & set('<>:"/\\|?*')


def test_screen_text_lives_in_text_py():
    for name in ("cli.py", "report.py", "runner.py"):
        tree = ast.parse((ROOT / "src" / "yonabe_tune" / name).read_text(encoding="utf-8"))
        strings = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        assert [s for s in strings if any(ord(c) > 0x2E7F for c in s)] == [], name


def test_missing_table_and_config_errors_are_japanese(tmp_path, capsys):
    assert cli.main(["report", "--out", str(tmp_path)]) == 1
    assert text.NO_RESULTS.format(out=tmp_path) in capsys.readouterr().err
    bad = tmp_path / "bad.toml"
    bad.write_text("seed = 1\n", encoding="utf-8")
    assert cli.main(["run", "--config", str(bad), "--out", str(tmp_path / "o")]) == 1
    assert text.CONFIG_ERROR.split("{")[0] in capsys.readouterr().err


def test_strata_best_command_is_for_daily_use():
    cfg = load_config(ROOT / "configs" / "example-strata.toml")
    opts = {**cfg.engine.options, "data_dir": "D:/strata data"}
    eng = StrataEngine(dataclasses.replace(cfg.engine, options=opts))
    cmd = eng.best_command({"mtp": True, "context": "64k", "ja_head": False})
    for run_only in ("--feed", "--no-tui", "--yes"):
        assert run_only not in cmd
    # these shape the measured speed (or stop Strata from re-tuning over it), so they stay
    for kept in ("--mtp on", "--context 64k", "--vision off", "--parallel 1", "--tune skip"):
        assert kept in cmd
    assert "STRATA_DATA_DIR=D:/strata data" in cmd


def test_refused_resume_leaves_report_and_best_alone(tmp_path, monkeypatch):
    sim = Sim(monkeypatch, answer=cand(tps=10))  # the baseline stays best, so best.txt holds it
    monkeypatch.setattr(cli, "make_engine", lambda cfg: sim)
    out = tmp_path / "run"
    write_cfg(tmp_path, max_trials=1)
    assert cli.main(["run", "--config", str(tmp_path / "cfg.toml"), "--out", str(out)]) == 0
    before = {p.name: p.read_bytes() for p in out.iterdir() if p.is_file()}
    write_cfg(tmp_path, max_trials=1, baseline_speed=100)
    assert cli.main(["run", "--config", str(tmp_path / "cfg.toml"), "--out", str(out)]) == 3
    assert {p.name: p.read_bytes() for p in out.iterdir() if p.is_file()} == before


# test gaps named by the reviewer
def test_budget_leaves_time_for_the_confirmation(tmp_path, monkeypatch):
    sim = Sim(monkeypatch, trial_s=300)
    cfg = write_cfg(tmp_path, speeds=tuple(range(10, 201, 10)), max_trials=99)  # 1 hour
    sim.go(cfg, tmp_path / "run")
    assert len(table(tmp_path / "run").find("search")) == 4
    assert len(table(tmp_path / "run").find("confirm")) == 4
    assert sim.now <= 3600


def test_resume_in_the_middle_of_the_confirmation(tmp_path, monkeypatch):
    cfg, out = write_cfg(tmp_path, max_trials=1), tmp_path / "run"
    with pytest.raises(KeyboardInterrupt):
        Sim(monkeypatch, interrupt_at=5).go(cfg, out)
    assert [r["name"] for r in table(out).find("confirm")] == ["confirm-1-base"]
    sim = Sim(monkeypatch)
    assert sim.go(cfg, out)["verdict"] == "faster"
    assert sim.calls == 3
    assert len(table(out).find("confirm")) == 4
