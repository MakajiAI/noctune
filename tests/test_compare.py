"""Two runs side by side: how soon each head found something faster than its own baseline."""
import json

import pytest

from yonabe_tune import cli, text
from yonabe_tune.compare import compare_text, progress
from yonabe_tune.ledger import Ledger


def base(tps, n, correct=4):
    return {"phase": "baseline", "name": f"baseline-{n}", "status": "ok", "tps": tps, "correct": correct, "total": 4,
            "settings": {"speed": 1}, "key": '{"speed": 1}'}


def trial(tps, n, correct=4, status="ok", **more):
    return {"phase": "search", "name": f"search-{n}", "status": status, "tps": tps, "correct": correct, "total": 4,
            "settings": {"speed": n}, "key": json.dumps({"speed": n}), **more}


def rejected(n):
    return {"phase": "search", "name": f"search-{n}", "status": "rejected", "settings": {"speed": -1}, "errors_text": ["x"]}


TWO = [base(100, 1), base(100, 2)]


def test_progress_is_relative_to_its_own_baseline():
    assert progress(TWO + [trial(90, 1), trial(120, 2), trial(110, 3)]) == [90.0, 120.0, 120.0]
    assert progress([base(96, 1), base(104, 2), trial(120, 1)]) == [120.0]
    assert progress([base(195, 1), base(205, 2), trial(240, 1)]) == [120.0], "percent, not tokens per second"


def test_fast_but_wrong_trials_do_not_count():
    assert progress(TWO + [trial(200, 1, correct=2), trial(90, 2)]) == [None, 90.0]


def test_rejected_proposals_use_up_a_turn():
    assert progress(TWO + [trial(110, 1), rejected(2), trial(None, 3, None, "start_failed"), trial(130, 4)]) == \
        [110.0, 110.0, 110.0, 130.0]


@pytest.mark.parametrize("rows", [[], [trial(110, 1)], [base(100, 1), trial(110, 1)]])
def test_without_two_baselines_there_is_nothing_to_compare_with(rows):
    assert progress(rows) == [None] * sum(r["phase"] == "search" for r in rows)


SETUP = {"engine": {"kind": "fake"}, "space": {"speed": {}}, "baseline": {"speed": 1}, "floors": {},
         "questions_sha256": "q", "seed": 1, "competitors": [], "engine_info": {"v": 1}}


@pytest.fixture
def folder(tmp_path):
    def make(name, rows, setup=None, budget=None):
        out = tmp_path / name
        out.mkdir()
        led = Ledger(out / "results.jsonl")
        for r in rows:
            led.append(r)
        (out / "setup.json").write_text(json.dumps({**SETUP, **(setup or {})}), encoding="utf-8")
        (out / "run.json").write_text(json.dumps({"engine": "fake", "stopped": None, "budget": budget or {"max_trials": 3}}),
                                      encoding="utf-8")
        return out
    return make


def test_table_says_it_is_one_comparison(folder):
    a = folder("random", TWO + [trial(90, 1), trial(120, 2)])
    b = folder("ai", TWO + [trial(130, 1, head={"source": "ai"}), trial(1, 2, head={"source": "fallback"}), trial(140, 3)],
               {"head": {"kind": "command", "argv": ["x"]}})
    out = compare_text(a, b)
    assert "1回の比べ" in out
    assert "| 1 | 90.0% | 130.0% |" in out and "| 2 | 120.0% | 130.0% |" in out and "| 3 | - | 140.0% |" in out
    assert "random" in out and "ai" in out and "AI が決めた 1 回" in out
    assert "条件が違います" not in out, "another head is what is compared, not a flaw"


@pytest.mark.parametrize("change, label", [
    ({"space": {"speed": {"high": 9}}}, "幅"), ({"questions_sha256": "other"}, "問題"),
    ({"baseline": {"speed": 2}}, "基準"), ({"floors": {"speed": "2"}}, "下限"), ({"engine_info": {"v": 2}}, "エンジン")])
def test_different_setups_are_flagged(folder, change, label):
    out = compare_text(folder("a", TWO), folder("b", TWO, change))
    line = next(x for x in out.splitlines() if "条件が違います" in x)
    assert label in line


def test_different_budget_is_flagged(folder):
    out = compare_text(folder("a", TWO), folder("b", TWO, budget={"max_trials": 9}))
    assert "予算" in next(x for x in out.splitlines() if "条件が違います" in x)


def test_command_prints_the_table(folder, tmp_path, capsys):
    a, b = folder("a", TWO + [trial(110, 1)]), folder("b", TWO + [trial(120, 1)])
    assert cli.main(["compare", "--out", str(a), "--out", str(b)]) == 0
    assert "| 1 | 110.0% | 120.0% |" in capsys.readouterr().out
    assert cli.main(["compare", "--out", str(a), "--out", str(tmp_path / "none")]) == 1
    assert "none" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        cli.main(["compare", "--out", str(a)])


def test_a_run_records_its_budget(tmp_path):
    from test_runner import write_cfg
    write_cfg(tmp_path, max_trials=1)
    out = tmp_path / "run"
    assert cli.main(["run", "--config", str(tmp_path / "cfg.toml"), "--out", str(out)]) == 0
    assert json.loads((out / "run.json").read_text(encoding="utf-8"))["budget"]["max_trials"] == 1


# ---------- what the final check measured, and whether the gap is more than noise ----------
def checked(best, b1, c1, c2, b2):
    """The four confirmation rows for the trial `best`."""
    speeds = zip(("base", "cand", "cand", "base"), (b1, c1, c2, b2))
    return [{**(trial(tps, 0) if role == "cand" else base(tps, 0)), "phase": "confirm", "name": f"confirm-{i}-{role}",
             "role": role, "confirm_for": best["key"]} for i, (role, tps) in enumerate(speeds, 1)]


def night(best_tps, b1=100, c1=100, c2=100, b2=100):
    best = trial(best_tps, 2)  # speed 1 is the baseline itself
    return TWO + [best] + checked(best, b1, c1, c2, b2)


def test_the_final_check_is_shown_next_to_the_search(folder):
    out = compare_text(folder("a", night(130, 98, 119, 121, 102)), folder("b", night(125, 100, 110, 110, 100)))
    a, b = (next(x for x in out.splitlines() if x.startswith(f"- {letter}：")) for letter in "AB")
    assert "120.0%" in a and "110.0%" in b


def test_a_gap_inside_the_noise_is_not_a_difference(folder):
    """The search says 130 against 110, but measured again both are the same."""
    out = compare_text(folder("a", night(130, 96, 104, 104, 104)), folder("b", night(110, 100, 101, 101, 100)))
    assert text.COMPARE_SAME.format(gap=3.0, noise=8.0) in out


@pytest.mark.parametrize("swap", [False, True])
def test_a_gap_above_the_noise_names_the_faster_run(folder, swap):
    nights = [night(130, 99, 120, 120, 101), night(110, 100, 105, 105, 100)]
    out = compare_text(*(folder(n, rows) for n, rows in zip("ab", reversed(nights) if swap else nights)))
    assert text.COMPARE_GAP.format(letter="B" if swap else "A", gap=15.0, noise=2.0) in out and "1回の比べ" in out


def test_without_the_final_check_the_best_so_far_is_used_and_said_so(folder):
    out = compare_text(folder("a", night(130, 99, 120, 120, 101)), folder("b", [base(98, 1), base(102, 2), trial(101, 1)]))
    assert text.COMPARE_GAP.format(letter="A", gap=29.0, noise=4.0) in out and text.COMPARE_SEARCH_ONLY in out


def test_nothing_is_concluded_without_a_speed(folder):
    out = compare_text(folder("a", night(130)), folder("b", TWO))
    assert text.COMPARE_UNKNOWN in out


def test_a_candidate_that_failed_the_final_check_is_not_compared_by_speed(folder):
    rows = night(130, 100, 130, 130, 100)
    rows[-2] = {**rows[-2], "correct": 1}
    out = compare_text(folder("a", rows), folder("b", night(110, 100, 105, 105, 100)))
    assert text.COMPARE_UNKNOWN in out


def test_runs_under_different_conditions_get_no_conclusion(folder):
    out = compare_text(folder("a", night(130, 99, 120, 120, 101)), folder("b", night(110), {"questions_sha256": "other"}))
    assert "条件が違います" in out and "比べの結論" not in out


def test_the_ai_is_named(folder):
    head = {"source": "ai", "name": "agy（gemini-4-hydrogen-medium）"}
    out = compare_text(folder("a", TWO + [trial(110, 1, head=head)]), folder("b", TWO + [trial(110, 1)]))
    assert "agy（gemini-4-hydrogen-medium）" in next(x for x in out.splitlines() if x.startswith("- A："))


def test_a_night_whose_pace_changed_unseen_gets_no_conclusion(folder):
    """2026-12-23: the PC became 40 percent faster in the middle of the search, before there were check runs."""
    changed = folder("b", night(130, 140, 126, 127, 141))
    out = compare_text(folder("a", night(130, 99, 120, 120, 101)), changed)
    assert text.COMPARE_UNSEEN.format(letters="B") in out and "ポイント速く" not in out
