"""Rules the core enforces on every proposal, whoever (or whatever) made it."""
from __future__ import annotations

from .config import BudgetCfg
from .space import Param, key, validate

# The next trial, the baseline run after the search, and the four confirmation runs (base, cand, cand, base).
RESERVED_TRIALS = 6


def check_proposal(settings: dict, space: dict[str, Param], floors: dict, done: set[str]) -> list[str]:
    errors = validate(settings, space, floors)
    if not errors and key(settings) in done:
        errors.append("duplicate: these settings were already tried and may not be measured again tonight")
    return errors


def search_may_continue(trials_used: int, elapsed_s: float, avg_trial_s: float | None,
                        budget: BudgetCfg) -> bool:
    if trials_used >= budget.max_trials:
        return False
    per_trial = avg_trial_s if avg_trial_s is not None else budget.trial_timeout_min * 60
    return elapsed_s + per_trial * RESERVED_TRIALS <= budget.max_hours * 3600
