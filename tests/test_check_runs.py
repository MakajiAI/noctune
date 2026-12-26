"""The baseline is measured again during the night, so a PC that changes its pace is noticed."""
import dataclasses

import pytest

from yonabe_tune.heads import RandomHead
from yonabe_tune.ledger import Ledger
from yonabe_tune.report import summary_from_records, write_report
from yonabe_tune.runner import _night, run

from test_minors_9_11 import Sim, table
from test_runner import FINE, write_cfg


@pytest.fixture
def night(tmp_path, monkeypatch):
    """pace(call) -> how fast the PC is during that run (1.0 = as at the start)."""
    def go(pace=lambda call: 1.0, max_trials=8, interrupt_at=None, gain=lambda s: s["speed"], correct=lambda call, s: 4,
           status=lambda call: None, speeds=tuple(range(50, 60)), hours=9):
        cfg = write_cfg(tmp_path, speeds=speeds, max_trials=max_trials)
        cfg = dataclasses.replace(cfg, budget=dataclasses.replace(cfg.budget, max_hours=hours))
        sim = Sim(monkeypatch, trial_s=300, interrupt_at=interrupt_at,
                  answer=lambda call, s: (gain(s) * pace(call), correct(call, s), status(call)))
        said, asked = [], []

        class Head(RandomHead):
            def propose(self, history, space, remaining):
                asked.append(remaining["trials"])
                return super().propose(history, space, remaining)

        try:
            go.summary = run(cfg, tmp_path / "run", Head(cfg.seed), sim, clock=lambda: sim.now, snap=lambda a: dict(FINE),
                             say=said.append, sleep=lambda s: None)
        finally:
            go.sim, go.said, go.asked = sim, "\n".join(map(str, said)), asked
            go.rows = table(tmp_path / "run").records()
            go.names = [r["name"] for r in go.rows]
        return go
    return go


def order(names):
    return " ".join(n.split("-")[0][0] for n in names)


def test_the_baseline_is_measured_every_four_trials_and_after_the_search(night):
    n = night(max_trials=6)
    assert order(n.names) == "b b s s s s c s s c c c c c"
    assert [x for x in n.names if x.startswith("check")] == ["check-1", "check-2"]
    checks = [r for r in n.rows if r["phase"] == "check"]
    assert all(r["settings"] == {"speed": 50} for r in checks)


def test_no_second_check_when_the_search_ends_on_one(night):
    assert order(night(max_trials=4).names) == "b b s s s s c c c c c"


def test_a_steady_night_says_nothing_about_the_pace(night, tmp_path):
    n = night(max_trials=4)
    assert "check-1" in n.names and "速さが変わり" not in n.said
    assert n.summary["verdict"] == summary_from_records(n.rows)["verdict"] == "faster"


def test_trials_during_a_change_cost_nothing_and_can_be_repeated(night):
    """The pace rises during the third trial (run 4): the four trials around it are not counted."""
    n = night(pace=lambda call: 1.0 if call < 4 else 1.4, max_trials=5)
    search = [r for r in n.rows if r["phase"] == "search"]
    assert len(search) == 9 and "速さが変わり" in n.said
    assert n.asked[4] == 5, "the head hears that all five trials are still there"
    assert len({r["name"] for r in search}) == 9


def test_a_faster_pc_is_not_mistaken_for_faster_settings(night):
    """2026-12-23: the pace rose by 40 percent; every setting here is as fast as the baseline or slower."""
    n = night(pace=lambda call: 1.0 if call < 5 else 1.4, gain=lambda s: 50 if s["speed"] == 50 else 48, max_trials=8)
    assert n.summary["verdict"] == "baseline_best"


def test_a_real_gain_is_still_found_after_a_change(night):
    n = night(pace=lambda call: 1.0 if call < 4 else 1.4, gain=lambda s: 60 if s["speed"] > 52 else 50)
    assert n.summary["verdict"] == "faster"
    assert summary_from_records(n.rows)["verdict"] == "faster"


def test_a_pc_that_never_settles_ends_when_the_time_is_up(night):
    n = night(pace=lambda call: 1.0 + 0.5 * (call // 3 % 2), hours=3)
    assert n.sim.now <= 3 * 3600 + 300


def test_a_failed_check_does_not_stop_the_night(night):
    n = night(max_trials=6, status=lambda call: "boom" if call == 6 else None)
    assert n.names[6] == "check-1" and n.rows[6]["status"] == "failed"
    assert order(n.names) == "b b s s s s c s s c c c c c"


def test_a_resumed_search_measures_the_baseline_first(night):
    with pytest.raises(KeyboardInterrupt):
        night(max_trials=4, interrupt_at=4)
    assert order(night.names) == "b b s s"
    n = night(max_trials=4, pace=lambda call: 1.5)
    assert order(n.names)[8:] == "c s s s s c c c c c", "the first two were measured before a change: tried again"


def test_the_check_after_the_search_can_send_it_back(night):
    """The change shows only in the last check, so there are trials left again."""
    n = night(pace=lambda call: 1.0 if call < 4 else 1.4, max_trials=3)
    assert order(n.names) == "b b s s s c s s s c c c c c"


def test_the_report_shows_the_changes_and_the_checks(night, tmp_path):
    n = night(pace=lambda call: 1.0 if call < 4 else 1.4, max_trials=5)
    body = write_report(tmp_path, n.summary, n.rows, "sim").read_text(encoding="utf-8")
    assert "| check-1 |" in body
    note = next(x for x in body.splitlines() if "速さが変わり" in x)
    assert "baseline-2" in note and "check-1" in note and "4 回" in body
    row = next(x for x in body.splitlines() if x.startswith("| search-1 |"))
    assert "比べられない" in row
    assert "%" in next(x for x in body.splitlines() if x.startswith("| search-5 |"))


def test_the_report_of_an_old_table_warns_about_a_change_nobody_saw(night, tmp_path):
    n = night(max_trials=3, pace=lambda call: 1.0 if call < 6 else 1.5)
    old = [r for r in n.rows if r["phase"] != "check"]
    body = write_report(tmp_path, summary_from_records(old), old, "sim").read_text(encoding="utf-8")
    assert "3 回の速さは当てになりません" in body


def test_another_budget_begins_without_a_known_pace():
    """The pace measured with one GPU budget says nothing about older results of another one."""
    class Night:
        knows_pace, engine_stuck = True, True
        def baseline(self): return []
        def say(self, line): pass
    n = Night()
    assert _night(n)["verdict"] == "engine_stuck" and n.knows_pace is False
