"""The PC itself can become faster or slower during the night: trials are judged against the baseline of their own time."""
import pytest

from yonabe_tune.confirm import pick_best
from yonabe_tune.ledger import tried_keys
from yonabe_tune.pace import candidates_since_check, percents, shifts, unnoticed, unsure
from yonabe_tune.space import key


def r(phase, tps, speed=1, status="ok", correct=4, **more):
    return {"phase": phase, "status": status, "tps": tps, "correct": correct, "total": 4,
            "settings": {"speed": speed}, "key": key({"speed": speed}), **more}


def test_a_trial_is_compared_with_the_baseline_before_and_after_it():
    rows = [r("baseline", 99), r("baseline", 101), r("search", 104, 2), r("check", 108), r("search", 108, 3)]
    assert percents(rows) == pytest.approx([99, 101, 100, 100, 100])


def test_without_any_baseline_there_is_no_percentage():
    assert percents([r("search", 104, 2)]) == [None]
    assert percents([r("baseline", None, status="failed"), r("search", 104, 2)]) == [None, None]


def test_trials_between_two_very_different_baselines_are_unsure():
    rows = [r("baseline", 123), r("search", 130, 2), r("search", 158, 3), r("check", 173), r("search", 170, 4)]
    assert unsure(rows) == [False, True, True, False, False]
    assert percents(rows)[1:3] == [None, None]
    assert percents(rows)[4] == pytest.approx(100 * 170 / 173)


def test_a_change_between_two_baseline_runs_in_a_row_leaves_no_trial_unsure():
    rows = [r("baseline", 100), r("search", 100, 2), r("check", 100), r("check", 150), r("search", 150, 3), r("check", 150)]
    assert unsure(rows) == [False] * 6
    assert percents(rows)[1] == percents(rows)[4] == 100


def test_ten_percent_is_still_the_same_pace():
    assert unsure([r("baseline", 100), r("search", 100, 2), r("check", 110)]) == [False] * 3
    assert unsure([r("baseline", 100), r("search", 100, 2), r("check", 90)]) == [False, True, False]


def test_a_failed_check_is_not_a_baseline():
    rows = [r("baseline", 100), r("search", 100, 2), r("check", 30, status="aborted"), r("search", 100, 3)]
    assert unsure(rows) == [False] * 4 and percents(rows)[3] == 100


def test_unsure_trials_may_be_tried_again():
    rows = [r("baseline", 100), r("search", 100, 2), r("check", 150), r("search", 150, 3)]
    assert key({"speed": 2}) not in tried_keys(rows) and key({"speed": 3}) in tried_keys(rows)
    rows.append(r("search", 150, 2))
    assert key({"speed": 2}) in tried_keys(rows)


def test_rejected_trials_are_never_unsure():
    rejected = {"phase": "search", "status": "rejected", "settings": {"speed": -1}, "key": key({"speed": -1})}
    assert unsure([r("baseline", 100), rejected, r("check", 150)]) == [False] * 3


def test_the_best_trial_is_the_fastest_against_its_own_baseline():
    slow_time, fast_time = r("search", 140, 2), r("search", 170, 3)
    rows = [r("baseline", 120), slow_time, r("check", 120), r("check", 175), fast_time, r("check", 175)]
    assert pick_best(rows, 4) is slow_time


def test_an_unsure_trial_is_never_the_best():
    rows = [r("baseline", 120), r("search", 200, 2), r("check", 180), r("search", 181, 3), r("check", 180)]
    assert pick_best(rows, 4)["settings"] == {"speed": 3}


def test_shifts_names_every_change_of_the_pace():
    rows = [r("baseline", 120, name="baseline-1"), r("baseline", 122, name="baseline-2"), r("search", 1, 2, name="search-1"),
            r("check", 175, name="check-1"), r("confirm", 174, name="confirm-1-base", role="base"),
            r("confirm", 90, 2, name="confirm-2-cand", role="cand"), r("confirm", 120, name="confirm-4-base", role="base")]
    assert [(a["name"], b["name"]) for a, b in shifts(rows)] == [("baseline-2", "check-1"), ("confirm-1-base", "confirm-4-base")]


def test_trials_since_the_last_baseline_run_are_counted():
    rows = [r("baseline", 100), r("competitor", 100, 5), r("search", 100, 2), r("search", None, 3, status="start_failed")]
    assert candidates_since_check(rows) == 2
    assert candidates_since_check(rows + [r("check", None, status="failed")]) == 0, "a failed check is not repeated at once"


def test_a_change_no_check_run_saw_is_reported():
    """Tables from before the check runs: the change shows only in the final check, somewhere in the search."""
    old = [r("baseline", 123), r("search", 130, 2), r("search", 160, 3), r("confirm", 174, role="base")]
    assert unnoticed(old) == 2
    seen = [r("baseline", 123), r("search", 130, 2), r("check", 123), r("confirm", 174, role="base")]
    assert unnoticed(seen) == 0
    assert unnoticed(old[:3] + [r("confirm", 124, role="base")]) == 0


def test_with_only_unsure_trials_there_is_no_best():
    assert pick_best([r("baseline", 120), r("search", 200, 2), r("check", 180)], 4) is None
