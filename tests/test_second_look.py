"""Settings measured a second time on the same night, and numbers that must agree everywhere."""
import pytest

from yonabe_tune import text
from yonabe_tune.carry import Night
from yonabe_tune.compare import progress, run_result
from yonabe_tune.confirm import pick_best, verdict_without_confirm
from yonabe_tune.heads.prompt import build_notes_prompt, build_prompt, past_text
from yonabe_tune.ledger import closed_keys, tried_keys
from yonabe_tune.report import summary_from_records, write_report
from yonabe_tune.space import build_space, key

SPACE = build_space({"speed": {"kind": "int", "low": 1, "high": 9}}, {})


def row(name, phase, speed, tps, correct=32, status="ok", **more):
    return {"name": name, "phase": phase, "status": status, "tps": tps, "correct": correct, "total": 32,
            "settings": {"speed": speed}, "overrides": {}, "key": key({"speed": speed}), **more}


def base(*tps, correct=32):
    return [row(f"baseline-{i}", "baseline", 1, t, correct) for i, t in enumerate(tps, 1)]


def search(*runs):
    return [row(f"search-{i}", "search", *r) for i, r in enumerate(runs, 1)]


def final(speed, b1, c1, c2, b2, correct=(32, 32, 32, 32)):
    roles = zip(("base", "cand", "cand", "base"), (b1, c1, c2, b2), correct)
    return [row(f"confirm-{i}-{role}", "confirm", 1 if role == "base" else speed, tps, right, role=role,
                confirm_for=key({"speed": speed})) for i, (role, tps, right) in enumerate(roles, 1)]


# ---------- which settings may be proposed ----------
def test_settings_measured_once_may_be_measured_once_more():
    rows = base(100, 100) + search((2, 110))
    assert key({"speed": 2}) not in closed_keys(rows)
    assert key({"speed": 2}) in tried_keys(rows), "the random head still takes new ones"
    assert key({"speed": 2}) in closed_keys(rows + search((2, 111)))


def test_the_baseline_and_failed_settings_are_closed():
    rows = base(100, 100) + search((2, None, None, "start_failed"), (3, 90, 20, "failed"))
    assert closed_keys(rows) == {key({"speed": s}) for s in (1, 2, 3)}


def test_a_failure_after_a_good_run_closes_the_settings():
    assert key({"speed": 2}) in closed_keys(base(100, 100) + search((2, 110), (2, None, None, "aborted")))


def test_a_rejected_proposal_is_no_measurement():
    rows = base(100, 100) + search((2, 110), (2, None, None, "rejected"))
    assert key({"speed": 2}) not in closed_keys(rows)


def test_a_trial_during_a_change_of_pace_does_not_count():
    rows = base(100, 100) + search((2, 110)) + [row("check-1", "check", 1, 150)] + search((2, 160))
    assert key({"speed": 2}) not in closed_keys(rows)


# ---------- two runs count by their average ----------
def test_the_average_of_both_runs_decides():
    rows = base(100, 100) + search((2, 130), (3, 120), (2, 104))
    assert pick_best(rows, 31)["settings"] == {"speed": 3}, "130 was luck: 117 on average"


def test_the_answers_of_both_runs_count():
    rows = base(100, 100) + search((2, 130, 31), (3, 110), (2, 130, 30))
    assert pick_best(rows, 31)["settings"] == {"speed": 3}
    rows[-1]["correct"] = 31
    assert pick_best(rows, 31)["settings"] == {"speed": 2}


def test_the_average_also_decides_whether_the_final_check_is_worth_it():
    rows = base(100, 102) + search((2, 103), (2, 93))
    assert verdict_without_confirm(pick_best(rows, 31), rows) == "baseline_best"
    rows[-1]["tps"] = 110
    assert verdict_without_confirm(pick_best(rows, 31), rows) is None


def test_the_comparison_of_two_runs_uses_the_average_too():
    assert progress(base(100, 100) + search((2, 130), (3, 110), (2, 100))) == [130, 130, 115]


def test_the_report_names_both_runs(tmp_path):
    rows = base(100, 100) + search((2, 130), (2, 120)) + final(2, 100, 125, 125, 100)
    out = write_report(tmp_path, summary_from_records(rows, None), rows, "fake").read_text(encoding="utf-8")
    assert text.SEARCH_RUNS.format(n=2, speeds="130.0・120.0", correct="32・32") in out


def test_the_ai_is_told_that_it_may_measure_again():
    p = build_prompt([], SPACE, {}, {"trials": 5, "seconds": 3600})
    assert "once more" in p and "average" in p and "Never repeat" not in p


# ---------- the notes are written from every answer ----------
def test_every_run_of_the_baseline_and_of_the_final_check_is_told():
    rows = [*base(100, 100), *search((2, 110)), row("check-1", "check", 1, 100, 31),
            row("check-2", "check", 1, None, 7, "aborted"), *final(2, 100, 110, 110, 100, (30, 29, 28, 32))]
    n = Night("night-001", {"speed": 1}, rows, "quality_failed", rows[2])
    for p in (past_text([n]), build_notes_prompt(SPACE, n, [], "")):
        assert "Baseline: correct 32, 32, 31, 30, 32 of 32" in p
        assert "in the final check: correct 29, 28 of 32" in p


def test_without_a_final_check_nothing_is_said_about_it():
    n = Night("night-001", {"speed": 1}, base(100, 100), "no_candidate", None)
    assert "in the final check" not in past_text([n])


# ---------- one number for the final check ----------
def test_the_report_and_the_overview_show_the_same_difference(tmp_path):
    """Both use the baseline runs the verdict is made with: the last two before the final check, and its own two."""
    rows = base(98, 102) + search((2, 120)) + [row("check-1", "check", 1, 106)] + final(2, 100, 120, 120, 100)
    (tmp_path / "run.json").write_text('{"stopped": null}', encoding="utf-8")
    summary, checked, _, _ = run_result(tmp_path, rows)
    assert checked == pytest.approx(100 * 120 / 102)
    out = write_report(tmp_path, summary, rows, "fake").read_text(encoding="utf-8")
    line = next(x for x in out.splitlines() if x.startswith("- 基準との差"))
    assert f"{checked - 100:+.1f}%" in line
