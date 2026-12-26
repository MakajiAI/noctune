import pytest

from yonabe_tune.confirm import ABBA_ORDER, final_baseline, judge, judge_rows, passes, pick_best, quality_floor, right_enough


def rec(trial, tps, correct, phase="search", status="ok"):
    return {"trial": trial, "phase": phase, "status": status, "tps": tps, "correct": correct,
            "settings": {"speed": trial}, "key": str(trial)}


def runs(*tps, correct=32, phase="baseline"):
    return [{"status": "ok", "correct": correct, "tps": t, "phase": phase} for t in tps]


def final(*tps, correct=(32, 32, 32, 32)):
    return [{"status": "ok", "correct": c, "tps": t, "phase": "confirm", "role": role}
            for t, c, role in zip(tps, correct, ABBA_ORDER)]


# one question of one run is noise: the search lets it pass, the final check adds all runs up
def test_the_search_allows_one_question_less_than_the_worse_baseline():
    assert quality_floor([32, 32]) == 31
    assert quality_floor([32, 31]) == 30


def test_passes():
    assert passes(31, 31) is True
    assert passes(30, 31) is False
    assert passes(None, 31) is False


@pytest.mark.parametrize("candidate, baseline, ok", [
    ([32, 32, 31], [32, 32, 32, 32], True),          # 2026-12-23 without AI: one miss in 96 answers
    ([32, 30, 32], [32, 32, 31, 32], True),          # 2026-12-23 with AI
    ([32, 31, 31], [32, 32, 32, 32], False),
    ([31, 31, 31], [31, 31, 31, 31], True),          # as right as the baseline
    ([31, 32], [32, 32], True),                      # exactly half a question
    ([], [32, 32], False),
])
def test_all_runs_of_the_candidate_are_compared_with_all_runs_of_the_baseline(candidate, baseline, ok):
    assert right_enough(candidate, baseline) is ok


def test_pick_best_skips_failed_quality():
    rows = [rec(1, 150.0, 25), rec(2, 120.0, 31), rec(3, 110.0, 32)]
    assert pick_best(rows, 31)["trial"] == 2


def test_pick_best_only_ok_search_or_competitor_with_tps():
    rows = [
        rec(1, 999.0, 32, phase="baseline"),
        rec(2, 500.0, 32, status="error"),
        rec(3, None, 32),
        rec(4, 300.0, 32, phase="confirm"),
        rec(5, 140.0, 32, phase="competitor"),
        rec(6, 130.0, 32),
    ]
    assert pick_best(rows, 31)["trial"] == 5


def test_pick_best_none_when_nothing_passes():
    assert pick_best([rec(1, 150.0, 20)], 31) is None
    assert pick_best([], 31) is None


def test_abba_order():
    assert ABBA_ORDER == ["base", "cand", "cand", "base"]


def test_judge_speed():
    assert judge([100, 104, 102], [110, 112]) == "faster"
    assert judge([100, 104, 102], [90, 95]) == "slower"
    assert judge([100, 109], [105, 120]) == "no_difference"


def test_judge_missing_speed_is_inconclusive():
    assert judge([100, None], [110, 112]) == "inconclusive"
    assert judge([100, 104], []) == "inconclusive"


# the final check uses the baseline of its own time
def test_only_the_last_two_baseline_runs_of_the_same_pace_count():
    speeds = lambda anchors, *f: [r["tps"] for r in final_baseline(anchors, final(*f))]  # noqa: E731
    assert speeds(runs(120, 121, 122), 123, 140, 141, 124) == [121, 122, 123, 124]
    assert speeds(runs(122, 124), 174, 153, 160, 172) == [174, 172]
    assert speeds(runs(122, 124, 173), 174, 153, 160, 172) == [173, 174, 172]


def test_a_pace_that_changed_before_the_final_check_does_not_hide_the_result():
    assert judge_rows(final(174, 153, 160, 172), runs(122, 124)) == "slower"
    assert judge_rows(final(174, 200, 201, 172), runs(122, 124, 173)) == "faster"


def test_two_baseline_runs_are_too_few_to_call_something_faster():
    assert judge_rows(final(174, 200, 201, 172), runs(122, 124)) == "moved"


def test_a_pace_that_changed_during_the_final_check_cannot_be_judged():
    assert judge_rows(final(120, 150, 200, 172), runs(120, 121)) == "moved"


def test_too_many_misses_win_over_speed():
    fast = final(100, 200, 201, 100, correct=(32, 31, 31, 32))
    assert judge_rows(fast, runs(100, 100), runs(200, phase="search")) == "quality_failed"
    assert judge_rows(final(100, 200, 201, 100, correct=(32, 32, 31, 32)), runs(100, 100), runs(200)) == "faster"


def test_every_baseline_run_of_the_night_counts_for_the_misses():
    """Misses do not depend on the pace of the PC, so baseline runs of another pace count too."""
    base = runs(100, 100, 100, correct=31) + runs(150)
    rows = final(150, 200, 201, 150, correct=(32, 31, 31, 32))
    assert judge_rows(rows, base, runs(200, correct=31)) == "faster"
    assert judge_rows(rows, runs(150, 150), runs(200, correct=31)) == "quality_failed"


def test_the_misses_of_the_search_count_in_the_final_check():
    rows = final(100, 200, 201, 100, correct=(32, 32, 31, 32))
    assert judge_rows(rows, runs(100, 100), runs(200, correct=31)) == "quality_failed"


# over many nights the answers may not get worse little by little
def test_the_first_baseline_of_the_series_is_a_second_limit():
    rows = final(100, 200, 201, 100, correct=(31, 31, 31, 31))
    night = (rows, runs(100, 100, correct=31), runs(200, correct=31))
    assert judge_rows(*night) == "faster"
    assert judge_rows(*night, standard=31.5) == "faster"
    assert judge_rows(*night, standard=31.9) == "quality_failed"


def test_the_search_does_not_fall_below_the_first_baseline_either():
    assert quality_floor([31, 31]) == 30
    assert quality_floor([31, 31], standard=31.9) == 30
    assert quality_floor([31, 31], standard=32) == 31
    assert quality_floor([32, 32], standard=30) == 31
