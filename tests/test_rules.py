from yonabe_tune.config import BudgetCfg
from yonabe_tune.rules import check_proposal, search_may_continue
from yonabe_tune.space import build_space, key

SP = build_space({"speed": {"kind": "int", "low": 10, "high": 50, "step": 10}}, {})
BUDGET = BudgetCfg(max_trials=8, max_hours=1, trial_timeout_min=2, ready_timeout_min=0.5)


def test_duplicate_rejected():
    done = {key({"speed": 20})}
    errs = check_proposal({"speed": 20}, SP, {}, done)
    assert any("duplicate" in e for e in errs)
    assert check_proposal({"speed": 30}, SP, {}, done) == []


def test_out_of_range_rejected():
    errs = check_proposal({"speed": 70}, SP, {}, set())
    assert errs and any("speed" in e for e in errs)


def test_budget_reserves_confirm_time():
    assert search_may_continue(0, 0, 500, BUDGET) is True      # 500*6 = 3000 <= 3600
    assert search_may_continue(0, 700, 500, BUDGET) is False   # 700 + 3000 > 3600


def test_budget_uses_timeout_when_no_average():
    # no finished trial yet: assume trial_timeout (2 min = 120 s) per trial
    assert search_may_continue(0, 2880, None, BUDGET) is True   # 2880 + 720 = 3600
    assert search_may_continue(0, 2881, None, BUDGET) is False


def test_trial_cap():
    assert search_may_continue(7, 0, 1, BUDGET) is True
    assert search_may_continue(8, 0, 1, BUDGET) is False
